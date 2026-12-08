"""The media catalog's agent: runs at home (a container on Archive).

Every SYNC_MINUTES it reads Plex over the LAN and sends Reader one catalog
entry per movie, TV series, album and video, with its cover (see "Media
catalog" in src/index.js and docs/setup.md, Part 10). Audiobookshelf and
Komga come later.

A run: ask Reader which items it already has and when each last changed;
send the new and changed ones in batches, and the covers Reader asks for;
tell Reader which unchanged ones are still there; then say the run is
finished, which hides entries Plex no longer has. A run that hits an error
reading Plex doesn't finish, so nothing is hidden on a bad read.

Nothing at home is opened to the internet: the agent only calls out to Reader.
Settings come from the environment (docs/setup.md, Part 10).
"""

import os
import re
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import requests

READER_URL = os.environ.get("READER_URL", "https://reader.brandonj.ink").rstrip("/")
AGENT_TOKEN = os.environ.get("CATALOG_AGENT_TOKEN", "").strip()
PLEX_URL = os.environ.get("PLEX_URL", "http://192.168.1.137:32400").rstrip("/")
PLEX_TOKEN = os.environ.get("PLEX_TOKEN", "").strip()
# Plex's Preferences.xml, mounted read-only, for its token when PLEX_TOKEN isn't set.
PLEX_PREFS = os.environ.get("PLEX_PREFS", "/plex/Preferences.xml")
SYNC_MINUTES = float(os.environ.get("SYNC_MINUTES", "30"))
# Library names to leave out, comma separated (e.g. "Home Videos").
SKIP = {s.strip().lower() for s in os.environ.get("PLEX_SKIP_LIBRARIES", "").split(",") if s.strip()}
ONCE = os.environ.get("ONCE", "") == "1"
BATCH = 50
PAGE = 200
WORKERS = 6
UA = "Reader-catalog-agent/1.0"

log_t = lambda: time.strftime("%Y-%m-%d %H:%M:%S")


def log(*a):
    print(log_t(), *a, flush=True)


def plex_token():
    if PLEX_TOKEN:
        return PLEX_TOKEN
    try:
        with open(PLEX_PREFS, encoding="utf-8") as f:
            m = re.search(r'PlexOnlineToken="([^"]+)"', f.read())
            if m:
                return m.group(1)
    except OSError:
        pass
    sys.exit("No Plex token: set PLEX_TOKEN, or mount Plex's Preferences.xml at " + PLEX_PREFS)


class Plex:
    def __init__(self, token):
        self.s = requests.Session()
        self.s.headers.update({"X-Plex-Token": token, "Accept": "application/json", "User-Agent": UA,
                               "X-Plex-Client-Identifier": "reader-catalog-agent", "X-Plex-Product": "Reader catalog agent"})

    def get(self, path, **params):
        r = self.s.get(PLEX_URL + path, params=params, timeout=60)
        r.raise_for_status()
        return r.json().get("MediaContainer", {})

    def all(self, section, plex_type):
        start = 0
        while True:
            r = self.s.get(f"{PLEX_URL}/library/sections/{section}/all", params={"type": plex_type},
                           headers={"X-Plex-Container-Start": str(start), "X-Plex-Container-Size": str(PAGE)}, timeout=120)
            r.raise_for_status()
            mc = r.json().get("MediaContainer", {})
            items = mc.get("Metadata", []) or []
            yield from items
            start += len(items)
            if not items or start >= int(mc.get("totalSize", start)):
                break

    def cover(self, thumb, square):
        w, h = (500, 500) if square else (400, 600)
        r = self.s.get(f"{PLEX_URL}/photo/:/transcode",
                       params={"width": w, "height": h, "minSize": 1, "upscale": 0, "url": thumb}, timeout=60)
        r.raise_for_status()
        return r.content, (r.headers.get("Content-Type") or "image/jpeg").split(";")[0]


class Reader:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"Authorization": "Bearer " + AGENT_TOKEN, "User-Agent": UA})

    def call(self, method, path, **kw):
        for attempt in range(3):
            try:
                r = self.s.request(method, READER_URL + "/api/catalog-agent" + path, timeout=120, **kw)
                if r.status_code < 500:
                    if not r.ok:
                        raise RuntimeError(f"Reader answered {r.status_code}: {r.text[:200]}")
                    return r.json()
            except requests.RequestException as e:
                if attempt == 2:
                    raise
                log("Reader unreachable, retrying:", e)
            time.sleep(5 * (attempt + 1))
        raise RuntimeError("Reader kept failing")


def tags(m, key, n=20):
    return [t.get("tag") for t in (m.get(key) or []) if t.get("tag")][:n]


def hm(ms):
    if not ms:
        return None
    mins = round(int(ms) / 60000)
    return f"{mins // 60} h {mins % 60} min" if mins >= 60 else f"{mins} min"


def ms_clock(ms):
    if not ms:
        return ""
    s = round(int(ms) / 1000)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def link(machine, rk):
    return f"https://app.plex.tv/desktop/#!/server/{machine}/details?key=" + urllib.parse.quote(f"/library/metadata/{rk}", safe="")


def entry(plex, machine, section, kind, m):
    """One catalog entry from a Plex item, with its full metadata and children."""
    rk = str(m["ratingKey"])
    full = (plex.get(f"/library/metadata/{rk}").get("Metadata") or [m])[0]
    e = {"source_id": rk, "library": section["title"], "type": kind, "title": full.get("title") or "Untitled",
         "sort_title": full.get("titleSort"), "year": full.get("year"), "blurb": full.get("summary") or None,
         "genres": tags(full, "Genre") + (tags(full, "Style") if kind == "music" else []),
         "link": link(machine, rk), "cover": full.get("thumb"), "updated": full.get("updatedAt"),
         "added": int(full["addedAt"]) * 1000 if full.get("addedAt") else None, "details": {}, "children": [], "creators": []}
    d, cr = e["details"], e["creators"]
    collections = tags(full, "Collection", 1)
    if collections and kind in ("movie", "video"):
        e["series"] = collections[0]
    if kind in ("movie", "video"):
        cr += [{"role": "Director", "name": n} for n in tags(full, "Director", 3)]
        cr += [{"role": "Starring", "name": n} for n in tags(full, "Role", 4)]
        d["Runtime"] = hm(full.get("duration"))
        d["Rating"] = full.get("contentRating")
        media = (full.get("Media") or [{}])[0]
        res = media.get("videoResolution")
        if res:
            d["Video"] = "4K" if res == "4k" else (res + "p" if res.isdigit() else res.upper())
    elif kind == "tv":
        cr += [{"role": "Created by", "name": n} for n in tags(full, "Writer", 2)]
        cr += [{"role": "Starring", "name": n} for n in tags(full, "Role", 4)]
        d["Seasons"] = full.get("childCount")
        d["Episodes"] = full.get("leafCount")
        d["Rating"] = full.get("contentRating")
        d["Network"] = full.get("studio")
        for s in plex.get(f"/library/metadata/{rk}/children").get("Metadata") or []:
            if s.get("type") == "season":
                n = s.get("leafCount") or 0
                e["children"].append([s.get("title") or f"Season {s.get('index')}", f"{n} episode" + ("" if n == 1 else "s"), str(s.get("year") or s.get("parentYear") or "")])
    elif kind == "music":
        if full.get("parentTitle"):
            cr.append({"role": "Artist", "name": full["parentTitle"]})
        d["Tracks"] = full.get("leafCount")
        d["Label"] = full.get("studio")
        total = 0
        for t in plex.get(f"/library/metadata/{rk}/children").get("Metadata") or []:
            total += int(t.get("duration") or 0)
            e["children"].append([str(t.get("index") or ""), t.get("title") or "", ms_clock(t.get("duration"))])
        d["Length"] = hm(total)
    e["details"] = {k: v for k, v in d.items() if v not in (None, "", 0)}
    return e


def sections(plex):
    """-> [(section, kind, plex type)] for every library worth cataloging."""
    out = []
    for s in plex.get("/library/sections").get("Directory") or []:
        if s.get("title", "").lower() in SKIP:
            continue
        t, agent = s.get("type"), s.get("agent") or ""
        if t == "movie":
            out.append((s, "video" if agent.endswith(".none") else "movie", 1))
        elif t == "show":
            out.append((s, "tv", 2))
        elif t == "artist":
            out.append((s, "music", 9))
    return out


def run_once(plex, reader, machine):
    run = time.strftime("%Y%m%d%H%M%S")
    known = reader.call("GET", "/known", params={"source": "plex"})["items"]
    todo, unchanged, total = [], [], 0
    for section, kind, ptype in sections(plex):
        n = 0
        for m in plex.all(section["key"], ptype):
            n += 1
            rk = str(m["ratingKey"])
            k = known.get(rk)
            # Resent when new, changed, back after being hidden, or still missing a cover it has.
            if k and k[0] == m.get("updatedAt") and (k[1] or not m.get("thumb")):
                unchanged.append(rk)
            else:
                todo.append((section, kind, m))
        log(f"{section['title']}: {n} items")
        total += n
    log(f"{total} in Plex, {len(todo)} new or changed")
    for i in range(0, len(unchanged), 2000):
        reader.call("POST", "/seen", json={"source": "plex", "run": run, "ids": unchanged[i:i + 2000]})
    sent = covers = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for i in range(0, len(todo), BATCH):
            chunk = todo[i:i + BATCH]
            entries = list(pool.map(lambda x: entry(plex, machine, *x), chunk))
            res = reader.call("POST", "/entries", json={"source": "plex", "run": run, "entries": entries})
            sent += res["saved"]
            by_id = {e["source_id"]: e for e in entries}
            for sid in res["covers"]:
                e = by_id.get(sid)
                try:
                    img, ctype = plex.cover(e["cover"], e["type"] == "music")
                    reader.call("PUT", "/cover", params={"source": "plex", "id": sid, "src": e["cover"]}, data=img, headers={"Content-Type": ctype})
                    covers += 1
                except Exception as err:  # one bad cover shouldn't stop the run
                    log("cover failed for", e["title"], err)
            log(f"sent {min(i + BATCH, len(todo))} of {len(todo)}")
    done = reader.call("POST", "/finish", json={"source": "plex", "run": run, "total": total})
    log(f"run {run} done: {sent} sent, {covers} covers, {done.get('hidden', 0)} hidden" + (f" ({done['note']})" if done.get("note") else ""))


def main():
    if not AGENT_TOKEN:
        sys.exit("CATALOG_AGENT_TOKEN isn't set")
    plex = Plex(plex_token())
    reader = Reader()
    while True:
        try:
            machine = plex.get("/identity").get("machineIdentifier")
            run_once(plex, reader, machine)
        except Exception as err:
            log("run stopped, nothing hidden:", err)
        if ONCE:
            break
        time.sleep(SYNC_MINUTES * 60)


if __name__ == "__main__":
    main()
