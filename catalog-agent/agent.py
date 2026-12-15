"""The media catalog's agent: runs at home (a container on Archive).

Every SYNC_MINUTES it reads Plex, Audiobookshelf and Komga over the LAN and
sends Reader one catalog entry per movie, TV series, album, video,
audiobook and comic series, with its cover (see "Media catalog" in
src/index.js and docs/setup.md, Part 10). Audiobookshelf and Komga are read
only when their keys (ABS_TOKEN, KOMGA_TOKEN) are set.

A run: ask Reader which items it already has and when each last changed;
send the new and changed ones in batches, and the covers Reader asks for;
tell Reader which unchanged ones are still there; then say the run is
finished, which hides entries the app no longer has. Each app is its own
run; one that hits an error reading its app doesn't finish, so nothing is
hidden on a bad read.

Between runs, every EDIT_POLL_SECONDS it asks Reader for edits made in the
catalog and writes them back to Plex (title, sort title, year, genres,
summary, cover), locking those fields so Plex's own refreshes keep them,
then tells Reader which went through.

A downloaded playlist that Plex took for an album (Various Artists, no online
match, one folder) is named after its folder and gets the genre "Playlist";
see playlist_name(). `python agent.py --playlists` lists what that would
change and writes nothing.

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
SYNC_MINUTES = float(os.environ.get("SYNC_MINUTES", "120"))
EDIT_POLL_SECONDS = float(os.environ.get("EDIT_POLL_SECONDS", "60"))
# Library names to leave out, comma separated (e.g. "Home Videos").
SKIP = {s.strip().lower() for s in os.environ.get("PLEX_SKIP_LIBRARIES", "").split(",") if s.strip()}
# Audiobookshelf and Komga: read over the LAN with an API key each; the public
# addresses are for the catalog's Open buttons.
ABS_URL = os.environ.get("ABS_URL", "http://192.168.1.137:13378").rstrip("/")
ABS_TOKEN = os.environ.get("ABS_TOKEN", "").strip()
ABS_PUBLIC_URL = os.environ.get("ABS_PUBLIC_URL", "https://abs.brandonj.ink").rstrip("/")
# Audiobookshelf libraries to leave out: comics come from Komga, one entry per series.
ABS_SKIP = {s.strip().lower() for s in os.environ.get("ABS_SKIP_LIBRARIES", "Comics").split(",") if s.strip()}
KOMGA_URL = os.environ.get("KOMGA_URL", "http://192.168.1.137:25600").rstrip("/")
KOMGA_TOKEN = os.environ.get("KOMGA_TOKEN", "").strip()
KOMGA_PUBLIC_URL = os.environ.get("KOMGA_PUBLIC_URL", "https://comics.brandonj.ink").rstrip("/")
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


PLAYLIST_GENRE = "Playlist"
# Plex may still be matching an album online, or its songs still downloading, when it's newer than this.
PLAYLIST_MIN_HOURS = 6
# The library folders downloaded playlists land in (MeTube's). Elsewhere an unmatched Various Artists album
# is as likely a real soundtrack or compilation, whose folder name is worse than its title.
PLAYLIST_FOLDERS = {x.strip() for x in os.environ.get("PLAYLIST_FOLDERS", "YouTube Music,Vocaloid").split(",") if x.strip()}


def locked(full, name):
    """Whether a field is locked in Plex: edited by hand there, or written from the catalog."""
    return any(f.get("name") == name and f.get("locked") for f in full.get("Field") or [])


def maybe_playlist(m, now=None):
    """Whether an album could be a downloaded playlist, by what Plex's album list says: Various Artists,
    not matched online, and not brand new."""
    return (m.get("parentTitle") == "Various Artists" and str(m.get("guid") or "").startswith("local://")
            and int(m.get("addedAt") or 0) <= (now or time.time()) - PLAYLIST_MIN_HOURS * 3600)


def playlist_name(section, full, tracks):
    """The name for an album that's really a playlist: its songs' folder. None to leave the album alone:
    its title is locked, its songs aren't all in one folder of their own inside PLAYLIST_FOLDERS, or the
    folder says the same as the title (a real compilation) or only which disc it is."""
    if locked(full, "title") or not tracks:
        return None
    files = [first_file(t) for t in tracks]
    if not all(files):
        return None
    folders = {f.rsplit("/", 1)[0] for f in files}
    if len(folders) != 1:
        return None
    folder = folders.pop()
    if origin(section, files[0]) not in PLAYLIST_FOLDERS or folder in {(loc.get("path") or "").rstrip("/") for loc in section.get("Location") or []}:
        return None
    name = folder.rsplit("/", 1)[-1].strip()
    letters = lambda v: "".join(c for c in str(v or "").casefold() if c.isalnum())
    if not letters(name) or letters(name) == letters(full.get("title")) or re.fullmatch(r"(?i)(cd|dis[ck])\W*\d+", name):
        return None
    return name


def find_playlist(plex, section, m):
    """-> (the album's full metadata, its new name), or None when it isn't a playlist to rename."""
    if not maybe_playlist(m):
        return None
    rk = m["ratingKey"]
    full = (plex.get(f"/library/metadata/{rk}").get("Metadata") or [None])[0]
    # The list can be behind: what decides is the album as it is now.
    if not full or not maybe_playlist(full) or locked(full, "title"):
        return None
    name = playlist_name(section, full, plex.get(f"/library/metadata/{rk}/children").get("Metadata") or [])
    return (full, name) if name else None


def fix_playlist(plex, section, m):
    """Names a playlist album after its folder and adds the genre, as a catalog edit would (written to Plex
    and locked). -> whether it did. The title goes last: once it's locked the album is left alone, so a run
    that fails before it tries again."""
    rk = str(m["ratingKey"])
    try:
        found = find_playlist(plex, section, m)
        if not found:
            return False
        full, name = found
        edit = {"source_id": rk, "type": "music"}
        have = tags(full, "Genre", 100)
        if PLAYLIST_GENRE not in have and not locked(full, "genre"):
            apply_edit(plex, None, {**edit, "field": "genres", "value": have + [PLAYLIST_GENRE]})
        why = apply_edit(plex, None, {**edit, "field": "title", "value": name})
        log(f"playlist {rk}: {full.get('title')!r} -> {name!r}" + (f" failed: {why}" if why else ""))
        return not why
    except Exception as err:  # one album shouldn't stop the run
        log(f"playlist {rk} not renamed:", err)
        return False


def list_playlists(plex):
    """--playlists: what fix_playlist would change, without changing it."""
    for section, kind, ptype in sections(plex):
        if kind != "music":
            continue
        albums = maybe = hits = 0
        for m in plex.all(section["key"], ptype):
            albums += 1
            if not maybe_playlist(m):
                continue
            maybe += 1
            found = find_playlist(plex, section, m)
            hits += bool(found)
            print(f"{m['ratingKey']}: {m.get('title')!r} -> " + (repr(found[1]) if found else "left alone"), flush=True)
        print(f"{section['title']}: {albums} albums, {maybe} Various Artists without a match, {hits} to rename", flush=True)


class PlexSource:
    """Plex as a catalog source: list() -> [(id, version, has cover, item)]; entry(item); cover(entry)."""
    name, label = "plex", "Plex"

    def __init__(self, plex):
        self.plex = plex

    def list(self):
        self.machine = self.plex.get("/identity").get("machineIdentifier")
        for section, kind, ptype in sections(self.plex):
            items = list(self.plex.all(section["key"], ptype))
            log(f"{section['title']}: {len(items)} items")
            for m in items:
                ver = version(m)
                if kind == "music" and fix_playlist(self.plex, section, m):
                    ver = -1  # Plex keeps updatedAt when a title is edited: no known version matches this, so it's resent
                yield str(m["ratingKey"]), ver, bool(m.get("thumb")), (section, kind, m)

    def entry(self, item):
        return entry(self.plex, self.machine, *item)

    def cover(self, e):
        return self.plex.cover(e["cover"], e["type"] == "music")


def run_once(src, reader):
    """One run for one app: send what's new or changed, mark the rest seen, then finish."""
    run = time.strftime("%Y%m%d%H%M%S")
    known = reader.call("GET", "/known", params={"source": src.name})["items"]
    todo, unchanged, everything, total = [], [], [], 0
    for sid, ver, has_cover, item in src.list():
        total += 1
        everything.append(sid)
        k = known.get(sid)
        # Resent when new, changed, back after being hidden, still missing a cover it has,
        # or sent before Reader kept the origin folder.
        if k and k[0] == ver and (k[1] or not has_cover) and (len(k) < 3 or k[2]):
            unchanged.append(sid)
        else:
            todo.append(item)
    log(f"{total} in {src.label}, {len(todo)} new or changed")
    sent = covers = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for i in range(0, len(todo), BATCH):
            entries = list(pool.map(src.entry, todo[i:i + BATCH]))
            res = reader.call("POST", "/entries", json={"source": src.name, "run": run, "entries": entries})
            sent += res["saved"]
            by_id = {e["source_id"]: e for e in entries}
            for sid in res["covers"]:
                e = by_id.get(sid)
                try:
                    img, ctype = src.cover(e)
                    reader.call("PUT", "/cover", params={"source": src.name, "id": sid, "src": e["cover"]}, data=img, headers={"Content-Type": ctype})
                    covers += 1
                except Exception as err:  # one bad cover shouldn't stop the run
                    log("cover failed for", e["title"], err)
            log(f"{src.label}: sent {min(i + BATCH, len(todo))} of {len(todo)}")
    # Every id the app has: Reader hides what isn't among them (cheaper than marking each unchanged one).
    done = reader.call("POST", "/finish", json={"source": src.name, "run": run, "total": total, "ids": everything})
    log(f"{src.label} run {run} done: {sent} sent, {covers} covers, {done.get('hidden', 0)} hidden" + (f" ({done['note']})" if done.get("note") else ""))


def iso_ms(v):
    """An ISO time ("2024-05-01T12:00:00Z") -> milliseconds, for a version number."""
    if not v:
        return 0
    try:
        from datetime import datetime
        return int(datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return 0


def komga_version(se):
    """A series' version: when Komga last changed it, in seconds, and its book count (a new book doesn't
    always change lastModified). Seconds, not milliseconds: Reader is JavaScript, which can't hold a whole
    number past 2**53 exactly, and a rounded version never matches, so the series is resent every run."""
    return iso_ms(se.get("lastModified")) // 1000 * 10000 + int(se.get("booksCount") or 0) % 10000


def year_of(v):
    m = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", str(v or ""))
    return int(m.group(1)) if m else None


def plain(text):
    """A description that may be HTML (Audiobookshelf keeps the publisher's) -> plain paragraphs."""
    if not text:
        return None
    import html
    t = re.sub(r"(?i)<br\s*/?>|</?p\b[^>]*>|</div>|</li>", "\n", str(text))
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    t = "\n\n".join(p.strip() for p in t.split("\n") if p.strip())
    return t or None


def names(people, n=4):
    return [p.get("name") for p in (people or []) if isinstance(p, dict) and p.get("name")][:n]


class AbsSource:
    """Audiobookshelf: one entry per book (an audiobook, or an ebook when it has no audio)."""
    name, label = "abs", "Audiobookshelf"

    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"Authorization": "Bearer " + ABS_TOKEN, "User-Agent": UA})

    def get(self, path, **params):
        r = self.s.get(ABS_URL + path, params=params, timeout=120)
        r.raise_for_status()
        return r.json()

    def list(self):
        for lib in self.get("/api/libraries").get("libraries") or []:
            if lib.get("mediaType") != "book" or (lib.get("name") or "").lower() in ABS_SKIP:
                continue  # podcasts aren't cataloged, nor the libraries left out
            page, n = 0, 0
            while True:
                d = self.get(f"/api/libraries/{lib['id']}/items", limit=PAGE, page=page)
                items = d.get("results") or []
                for it in items:
                    if it.get("isMissing") or it.get("isInvalid"):
                        continue
                    n += 1
                    yield it["id"], int(it.get("updatedAt") or 0), bool((it.get("media") or {}).get("coverPath")), (lib, it["id"])
                page += 1
                if not items or page * PAGE >= int(d.get("total") or 0):
                    break
            log(f"{lib.get('name')}: {n} items")

    def entry(self, item):
        lib, iid = item
        it = self.get(f"/api/items/{iid}", expanded=1)
        media = it.get("media") or {}
        md = media.get("metadata") or {}
        audio = bool(media.get("audioFiles") or media.get("numAudioFiles") or media.get("duration"))
        cr = [{"role": "Author", "name": n} for n in names(md.get("authors"))]
        if not cr and md.get("authorName"):
            cr = [{"role": "Author", "name": md["authorName"]}]
        if audio:
            cr += [{"role": "Narrator", "name": n} for n in (md.get("narrators") or [])[:3] if n]
        series = (md.get("series") or [{}])[0] if md.get("series") else {}
        dur = media.get("duration")
        d = {"Length": hm(dur * 1000) if dur else None, "Publisher": md.get("publisher"), "Language": md.get("language"),
             "Chapters": len(media.get("chapters") or []) or None}
        children = [[str(i + 1), c.get("title") or f"Chapter {i + 1}", ms_clock((c.get("end", 0) - c.get("start", 0)) * 1000)]
                    for i, c in enumerate(media.get("chapters") or [])] if audio else []
        return {
            "source_id": iid, "library": lib.get("name"), "type": "audiobook" if audio else "book",
            "title": md.get("title") or it.get("relPath") or "Untitled", "sort_title": md.get("titleIgnorePrefix"),
            "year": year_of(md.get("publishedYear") or md.get("publishedDate")), "blurb": plain(md.get("description")),
            "genres": [g for g in (md.get("genres") or []) if g][:20], "creators": cr,
            "series": series.get("name"), "series_no": series.get("sequence"),
            "link": f"{ABS_PUBLIC_URL}/item/{iid}", "cover": f"abs:{iid}:{it.get('updatedAt')}" if media.get("coverPath") else None,
            "updated": int(it.get("updatedAt") or 0),
            "added": int(it["addedAt"]) if it.get("addedAt") else None,
            "details": {k: v for k, v in d.items() if v not in (None, "", 0)}, "children": children, "origin": lib.get("name"),
        }

    def cover(self, e):
        r = self.s.get(f"{ABS_URL}/api/items/{e['source_id']}/cover", params={"width": 400, "format": "jpeg"}, timeout=60)
        r.raise_for_status()
        return r.content, (r.headers.get("Content-Type") or "image/jpeg").split(";")[0]


# Komga's creator roles, in the order the catalog lists them.
KOMGA_ROLES = [("writer", "Writer"), ("penciller", "Artist"), ("artist", "Artist"), ("inker", "Inker"),
               ("colorist", "Colorist"), ("cover", "Cover"), ("letterer", "Letterer"), ("editor", "Editor")]


class KomgaSource:
    """Komga: one entry per comic series, its books (issues or volumes) inside."""
    name, label = "komga", "Komga"

    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"X-API-Key": KOMGA_TOKEN, "Accept": "application/json", "User-Agent": UA})

    def get(self, path, **params):
        r = self.s.get(KOMGA_URL + path, params=params, timeout=120)
        r.raise_for_status()
        return r.json()

    def list(self):
        libs = {l["id"]: l.get("name") for l in self.get("/api/v1/libraries")}
        page = 0
        while True:
            # deleted=false: a series whose files are gone stays in Komga (in its trash) until the trash is
            # emptied; leaving it out here hides it from the catalog at once.
            d = self.get("/api/v1/series", page=page, size=PAGE, deleted="false")
            for se in d.get("content") or []:
                # A new book doesn't always change the series' lastModified: the count goes in too.
                ver = komga_version(se)
                yield se["id"], ver, True, (libs.get(se.get("libraryId")), se)
            page += 1
            if d.get("last", True):
                break
        log(f"Komga: {d.get('totalElements', 0)} series")

    def entry(self, item):
        lib, se = item
        md, bm = se.get("metadata") or {}, se.get("booksMetadata") or {}
        books = self.get(f"/api/v1/series/{se['id']}/books", size=2000, sort="metadata.numberSort,asc").get("content") or []
        cr, seen = [], set()
        for role, label in KOMGA_ROLES:
            for a in bm.get("authors") or []:
                if a.get("role") == role and a.get("name") and (label, a["name"]) not in seen and len(cr) < 8:
                    seen.add((label, a["name"]))
                    cr.append({"role": label, "name": a["name"]})
        n = se.get("booksCount") or len(books)
        d = {"Books": n, "Publisher": md.get("publisher"), # Komga calls every series Ongoing until told otherwise: only the other statuses say anything.
             "Status": (md.get("status") or "").title() if (md.get("status") or "ONGOING") != "ONGOING" else None,
             "Age rating": md.get("ageRating"), "Language": md.get("language")}
        children = [[str((b.get("metadata") or {}).get("number") or b.get("number") or ""),
                     (b.get("metadata") or {}).get("title") or b.get("name") or "",
                     str((b.get("metadata") or {}).get("releaseDate") or "")] for b in books]
        dates = sorted(c[2] for c in children if c[2])
        return {
            "source_id": se["id"], "library": lib, "type": "comic", "title": md.get("title") or se.get("name") or "Untitled",
            "sort_title": md.get("titleSort"), "year": year_of(bm.get("releaseDate") or (dates[0] if dates else None)),
            "blurb": plain(md.get("summary") or bm.get("summary")),
            "genres": [g.title() if g.islower() else g for g in (md.get("genres") or []) if g][:20], "creators": cr,
            "link": f"{KOMGA_PUBLIC_URL}/series/{se['id']}", "cover": f"komga:{se['id']}:{se.get('lastModified')}",
            "updated": komga_version(se),
            "added": iso_ms(se.get("created")) or None,
            "details": {k: v for k, v in d.items() if v not in (None, "", 0)}, "children": children, "origin": lib,
        }

    def cover(self, e):
        r = self.s.get(f"{KOMGA_URL}/api/v1/series/{e['source_id']}/thumbnail", headers={"Accept": "image/*"}, timeout=60)
        r.raise_for_status()
        return r.content, (r.headers.get("Content-Type") or "image/jpeg").split(";")[0]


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
        params = {f"{key}.value": value or "", f"{key}.locked": 1}
        try:
            plex.put(f"/library/sections/{section}/all", {**base, **params})
        except requests.HTTPError as err:
            # Plex refuses an album's title through the section (400); the item's own address takes it.
            if err.response is None or err.response.status_code != 400:
                raise
            plex.put(f"/library/metadata/{rk}", params)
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
    if "--playlists" in sys.argv[1:]:
        return list_playlists(Plex(plex_token()))
    if not AGENT_TOKEN:
        sys.exit("CATALOG_AGENT_TOKEN isn't set")
    plex = Plex(plex_token())
    reader = Reader()
    sources = [PlexSource(plex)] + ([AbsSource()] if ABS_TOKEN else []) + ([KomgaSource()] if KOMGA_TOKEN else [])
    log("reading " + ", ".join(s.label for s in sources))
    next_run = 0
    while True:
        if time.time() >= next_run:
            for src in sources:
                try:
                    run_once(src, reader)
                except Exception as err:
                    log(f"{src.label} run stopped, nothing hidden:", err)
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
