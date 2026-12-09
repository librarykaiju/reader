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

Between runs, every EDIT_POLL_SECONDS it asks Reader for edits made in the
catalog and writes them back to Plex (title, sort title, year, genres,
summary, cover), locking those fields so Plex's own refreshes keep them,
then tells Reader which went through.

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
EDIT_POLL_SECONDS = float(os.environ.get("EDIT_POLL_SECONDS", "60"))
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

    def put(self, path, params):
        r = self.s.put(PLEX_URL + path, params=params, timeout=60)
        r.raise_for_status()

    def upload_poster(self, rk, data, ctype):
        r = self.s.post(f"{PLEX_URL}/library/metadata/{rk}/posters", data=data, headers={"Content-Type": ctype}, timeout=120)
        r.raise_for_status()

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

    def fetch(self, path, **kw):
        r = self.s.get(READER_URL + "/api/catalog-agent" + path, timeout=120, **kw)
        r.raise_for_status()
        return r.content, (r.headers.get("Content-Type") or "image/jpeg").split(";")[0]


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


def version(m):
    """What says an item changed: Plex's updatedAt, and for a show its episode count too
    (a new episode doesn't change the show's updatedAt)."""
    u = m.get("updatedAt")
    if m.get("type") == "show" and u:
        return int(u) * 10000 + int(m.get("leafCount") or 0) % 10000
    return u


def first_file(m):
    for media in m.get("Media") or []:
        for part in media.get("Part") or []:
            if part.get("file"):
                return part["file"]
    return None


def origin(section, path):
    """The library folder a file or show is in ("Bandcamp", "YouTube Music"...), by the section's own folders."""
    if not path:
        return None
    best = None
    for loc in section.get("Location") or []:
        root = (loc.get("path") or "").rstrip("/")
        if root and (path == root or path.startswith(root + "/")) and (not best or len(root) > len(best)):
            best = root
    return best.rsplit("/", 1)[-1] if best else None


def entry(plex, machine, section, kind, m):
    """One catalog entry from a Plex item, with its full metadata and children."""
    rk = str(m["ratingKey"])
    full = (plex.get(f"/library/metadata/{rk}").get("Metadata") or [m])[0]
    where = first_file(full) or ((full.get("Location") or [{}])[0].get("path"))
    e = {"source_id": rk, "library": section["title"], "type": kind, "title": full.get("title") or "Untitled",
         "sort_title": full.get("titleSort"), "year": full.get("year"), "blurb": full.get("summary") or None,
         "genres": tags(full, "Genre") + (tags(full, "Style") if kind == "music" else []),
         "link": link(machine, rk), "cover": full.get("thumb"), "updated": version(full),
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
        # Each season's row, then its episodes: [number, title, air date, ratingKey, "e"].
        episodes = {}
        for ep in plex.get(f"/library/metadata/{rk}/allLeaves").get("Metadata") or []:
            episodes.setdefault(str(ep.get("parentRatingKey")), []).append(ep)
        for s in plex.get(f"/library/metadata/{rk}/children").get("Metadata") or []:
            if s.get("type") == "season":
                n = s.get("leafCount") or 0
                eps = sorted(episodes.get(str(s.get("ratingKey")), []), key=lambda x: int(x.get("index") or 0))
                # The season's year is when it first aired: its earliest episode's air date
                # (Plex gives most seasons only the show's year).
                aired = sorted(str(ep.get("originallyAvailableAt"))[:4] for ep in eps if ep.get("originallyAvailableAt"))
                year = aired[0] if aired else str(s.get("year") or s.get("parentYear") or "")
                e["children"].append([s.get("title") or f"Season {s.get('index')}", f"{n} episode" + ("" if n == 1 else "s"), year, str(s.get("ratingKey") or ""), "s"])
                for ep in eps:
                    e["children"].append([str(ep.get("index") or ""), ep.get("title") or "", ep.get("originallyAvailableAt") or "", str(ep.get("ratingKey")), "e"])
    elif kind == "music":
        if full.get("parentTitle"):
            cr.append({"role": "Artist", "name": full["parentTitle"]})
        d["Tracks"] = full.get("leafCount")
        d["Label"] = full.get("studio")
        total = 0
        for t in plex.get(f"/library/metadata/{rk}/children").get("Metadata") or []:
            where = where or first_file(t)
            total += int(t.get("duration") or 0)
            e["children"].append([str(t.get("index") or ""), t.get("title") or "", ms_clock(t.get("duration"))])
        d["Length"] = hm(total)
    e["details"] = {k: v for k, v in d.items() if v not in (None, "", 0)}
    e["origin"] = origin(section, where)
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
            # Resent when new, changed, back after being hidden, still missing a cover it has,
            # or sent before Reader kept the origin folder.
            if k and k[0] == version(m) and (k[1] or not m.get("thumb")) and (len(k) < 3 or k[2]):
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


# Plex's metadata types for the edit call.
PLEX_TYPES = {"movie": 1, "video": 1, "tv": 2, "music": 9}


# The lock flags behind each catalog field, for handing a field back to Plex.
PLEX_LOCKS = {
    "title": ["title"], "sort_title": ["titleSort"], "blurb": ["summary"],
    "year": ["year", "originallyAvailableAt"], "genres": ["genre"], "cover": ["thumb"],
}


def apply_edit(plex, reader, ed):
    """Writes one catalog edit to Plex and locks the field. -> None, or why it didn't go through.
    An edit with no value is a field emptied in the catalog: unlocked in Plex, and the item refreshed,
    so Plex's own value comes back (the catalog picks it up on the next run)."""
    rk, field, value = ed["source_id"], ed["field"], ed["value"]
    ptype = PLEX_TYPES.get(ed["type"])
    if not ptype:
        return "Plex doesn't take edits for this kind"
    full = (plex.get(f"/library/metadata/{rk}").get("Metadata") or [None])[0]
    if not full:
        return "Plex no longer has it"
    section = full.get("librarySectionID")
    base = {"type": ptype, "id": rk}
    if value is None or value == "" or value == []:
        locks = PLEX_LOCKS.get(field)
        if not locks:
            return f"Plex doesn't take the {field}"
        plex.put(f"/library/sections/{section}/all", {**base, **{f"{k}.locked": 0 for k in locks}})
        plex.put(f"/library/metadata/{rk}/refresh", {})
        return None
    if field == "cover":
        img, ctype = reader.fetch("/edit-cover", params={"source": "plex", "id": rk})
        plex.upload_poster(rk, img, ctype)
        plex.put(f"/library/sections/{section}/all", {**base, "thumb.locked": 1})
        return None
    if field in ("title", "sort_title", "blurb"):
        key = {"title": "title", "sort_title": "titleSort", "blurb": "summary"}[field]
        plex.put(f"/library/sections/{section}/all", {**base, f"{key}.value": value or "", f"{key}.locked": 1})
        after = (plex.get(f"/library/metadata/{rk}").get("Metadata") or [{}])[0]
        if field == "title" and (after.get("title") or "") != (value or ""):
            return "Plex kept its own title"
        return None
    if field == "year":
        y = int(value) if value else None
        if not y:
            return None
        params = {**base, "year.value": y, "year.locked": 1}
        have = str(full.get("originallyAvailableAt") or "")
        if not have.startswith(str(y)):
            params.update({"originallyAvailableAt.value": f"{y}-01-01", "originallyAvailableAt.locked": 1})
        plex.put(f"/library/sections/{section}/all", params)
        return None
    if field == "genres":
        want = [g for g in (value or []) if g]
        have = tags(full, "Genre", 100)
        drop = [g for g in have if g not in want]
        add = [g for g in want if g not in have]
        if drop:
            plex.put(f"/library/sections/{section}/all", {**base, "genre[].tag.tag-": ",".join(drop), "genre.locked": 1})
        if add:
            plex.put(f"/library/sections/{section}/all", {**base, **{f"genre[{i}].tag.tag": g for i, g in enumerate(add)}, "genre.locked": 1})
        if not drop and not add:
            plex.put(f"/library/sections/{section}/all", {**base, "genre.locked": 1})
        return None
    return f"Plex doesn't take the {field}"


def apply_edits(plex, reader):
    edits = reader.call("GET", "/edits", params={"source": "plex"}).get("edits") or []
    if not edits:
        return
    results = []
    for ed in edits:
        try:
            why = apply_edit(plex, reader, ed)
        except Exception as err:  # one bad edit shouldn't stop the rest
            why = str(err)[:200]
        results.append({"id": ed["id"], "ok": why is None, **({"error": why} if why else {})})
        log(f"edit {ed['field']} of {ed['source_id']}: " + ("written to Plex" if why is None else "failed: " + why))
    reader.call("POST", "/edits", json={"results": results})


def main():
    if not AGENT_TOKEN:
        sys.exit("CATALOG_AGENT_TOKEN isn't set")
    plex = Plex(plex_token())
    reader = Reader()
    next_run = 0
    while True:
        if time.time() >= next_run:
            try:
                machine = plex.get("/identity").get("machineIdentifier")
                run_once(plex, reader, machine)
            except Exception as err:
                log("run stopped, nothing hidden:", err)
            next_run = time.time() + SYNC_MINUTES * 60
        try:
            apply_edits(plex, reader)
        except Exception as err:
            log("edits not written this time:", err)
        if ONCE:
            break
        time.sleep(EDIT_POLL_SECONDS)


if __name__ == "__main__":
    main()
