"""Reader's ad finder: runs at home (a container on Archive).

Two jobs, one Whisper:

* Video transcripts for wr1t3r: a file MeTube saves into TRANSCRIPTS_DIR is
  transcribed and written to wr1t3r as a note in TRANSCRIPTS_FOLDER (with its
  title, channel and a link back, from yt-dlp's .info.json), then deleted.
  This one doesn't go through Reader at all.
* Podcast ads, below.

Over and over: asks Reader for the next podcast episode to look at, downloads
it once, makes the copy that will play (a mono MP3 under 95 MB), transcribes
that copy with Whisper, asks the model on Cerebro (Ollama) which parts are ads,
and sends Reader the copy, the ad breaks and the transcript. Reader plays that
same copy, so the breaks are where they were found.

Nothing leaves home but the copy and what was found, which go to Reader.
Settings come from the environment (see docs/setup.md, "Ad skipping").
"""

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse

import requests

READER_URL = os.environ.get("READER_URL", "https://reader.brandonj.ink").rstrip("/")
ADS_TOKEN = os.environ.get("ADS_TOKEN", "").strip()
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://192.168.1.144:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:8b")
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "base.en")
WHISPER_THREADS = int(os.environ.get("WHISPER_THREADS", "3"))
IDLE_MINUTES = float(os.environ.get("IDLE_MINUTES", "10"))
# Reader takes a copy up to 95 MB (a Worker takes 100 MB at most).
MAX_BYTES = 95 * 1024 * 1024
# A transcript window for the model: about 8 minutes, overlapping by one.
WINDOW_S, OVERLAP_S = 8 * 60, 60
# Breaks closer than this join up; shorter ones than this are dropped.
JOIN_GAP_S, MIN_BREAK_S = 8, 15
# Video transcripts (off until TRANSCRIPTS_DIR, WR1T3R_URL and TRANSCRIPTS_TOKEN are set).
TRANSCRIPTS_DIR = os.environ.get("TRANSCRIPTS_DIR", "").rstrip("/")
WR1T3R_URL = os.environ.get("WR1T3R_URL", "").rstrip("/")
TRANSCRIPTS_TOKEN = os.environ.get("TRANSCRIPTS_TOKEN", "").strip()
TRANSCRIPTS_FOLDER = os.environ.get("TRANSCRIPTS_FOLDER", "content/docs/transcripts").strip("/")
TRANSCRIPT_MODEL = os.environ.get("TRANSCRIPT_MODEL", "small.en")
TIMEZONE = os.environ.get("TZ", "America/Chicago")
MEDIA_EXTS = {".mp3", ".m4a", ".opus", ".ogg", ".webm", ".mp4", ".mkv", ".wav", ".flac", ".aac", ".mov"}
UA = "Reader-adfinder/1.0 (podcast player; +https://reader.brandonj.ink)"


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def reader(method, path, **kw):
    headers = kw.pop("headers", {})
    headers["Authorization"] = "Bearer " + ADS_TOKEN
    return requests.request(method, READER_URL + path, headers=headers, timeout=kw.pop("timeout", 60), **kw)


def ollama_up():
    try:
        r = requests.get(OLLAMA_URL + "/api/tags", timeout=10)
        return r.ok
    except requests.RequestException:
        return False


# ---------------------------------------------------------------- audio

def download(url, path):
    with requests.get(url, headers={"User-Agent": UA}, stream=True, timeout=60, allow_redirects=True) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                if f.tell() > 2 * 1024 * 1024 * 1024:
                    raise RuntimeError("The episode's file is over 2 GB")


def duration_of(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True, check=True).stdout.strip()
    return float(out)


def bitrate_for(seconds):
    """The highest of the usual MP3 bitrates (kbps) that fits under MAX_BYTES, with room for headers."""
    for br in (128, 112, 96, 80, 64, 56, 48, 40, 32):
        if seconds * br * 1000 / 8 * 1.02 < MAX_BYTES:
            return br
    raise RuntimeError("The episode is too long for a copy under 95 MB (over about 5 hours)")


def make_copy(src, dst, seconds):
    br = bitrate_for(seconds)
    rate = "44100" if br >= 64 else "22050"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-vn", "-map_metadata", "-1",
                    "-ac", "1", "-ar", rate, "-b:a", f"{br}k", dst], check=True)
    size = os.path.getsize(dst)
    if size > MAX_BYTES:
        raise RuntimeError(f"The copy came out at {size // (1024 * 1024)} MB, over 95 MB")
    return br


# ---------------------------------------------------------------- transcript

_whisper = {"name": None, "model": None}


CHUNK_SECONDS = 600


def transcribe(path, model_name=None, careful=False):
    """-> [(start, end, text)] in seconds. One Whisper model is kept loaded at
    a time (memory is tight on Archive); asking for the other swaps it."""
    name = model_name or WHISPER_MODEL
    if _whisper["name"] != name:
        from faster_whisper import WhisperModel
        _whisper["model"] = None
        log("loading Whisper", name)
        _whisper["model"] = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=WHISPER_THREADS)
        _whisper["name"] = name
    # Ten minutes at a time, decoded by ffmpeg: handed the whole file, Whisper
    # decodes all of it into memory first, which an hour-long episode takes
    # past the container's limit.
    import numpy as np
    out, start = [], 0.0
    while True:
        pcm = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-t", str(CHUNK_SECONDS), "-i", path,
                              "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True, check=True).stdout
        if len(pcm) < 3200:  # under a tenth of a second: the end
            break
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        del pcm
        segments, _info = _whisper["model"].transcribe(audio, beam_size=5 if careful else 1, condition_on_previous_text=careful, vad_filter=True)
        out += [(round(start + s.start, 2), round(start + s.end, 2), s.text.strip()) for s in segments if s.text.strip()]
        n = len(audio)
        del audio
        if n < CHUNK_SECONDS * 16000 - 16000:
            break
        start += CHUNK_SECONDS
    return out


def vtt_time(t):
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:06.3f}"


def to_vtt(segs):
    lines = ["WEBVTT", ""]
    for a, b, text in segs:
        lines += [f"{vtt_time(a)} --> {vtt_time(b)}", text.replace("-->", "->"), ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- finding ads

PROMPT = """You find the ads in a podcast transcript. Each line is numbered: [n] mm:ss text.

Ads are: sponsor reads (including ones the host reads in their own voice, often starting with "this episode is brought to you by", "support for this show comes from", a promo code or a website to visit), pre-recorded commercials, and promos for other podcasts or shows. The show's own content is NOT an ad, and neither is the host asking for ratings or plugging their own Patreon in passing.

Give every ad as the first and last line numbers of a run of lines that is all ad. Include the lead-in ("we'll be right back after this") and the hand-back ("and now back to the show") in the ad. If there are no ads, give an empty list.

Answer with JSON only: {"ads": [{"first": n, "last": n}]}

Transcript:
"""


def mmss(t):
    return f"{int(t // 60):02d}:{int(t % 60):02d}"


def windows(segs):
    """Index ranges of segs, about WINDOW_S long each, overlapping by OVERLAP_S."""
    out, i = [], 0
    while i < len(segs):
        start = segs[i][0]
        j = i
        while j < len(segs) and segs[j][1] - start <= WINDOW_S:
            j += 1
        j = max(j, i + 1)
        out.append((i, j))
        if j >= len(segs):
            break
        # Step back to OVERLAP_S before the end, so an ad across the cut is seen whole once.
        k = j
        while k > i + 1 and segs[j - 1][1] - segs[k - 1][0] < OVERLAP_S:
            k -= 1
        i = k
    return out


def ask_model(text):
    r = requests.post(OLLAMA_URL + "/api/chat", timeout=600, json={
        "model": OLLAMA_MODEL,
        "messages": [{"role": "user", "content": PROMPT + text}],
        "format": {"type": "object", "properties": {"ads": {"type": "array", "items": {
            "type": "object", "properties": {"first": {"type": "integer"}, "last": {"type": "integer"}},
            "required": ["first", "last"]}}}, "required": ["ads"]},
        "think": False,
        "stream": False,
        "options": {"temperature": 0, "num_ctx": 8192},
    })
    r.raise_for_status()
    content = r.json()["message"]["content"]
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
    return json.loads(content).get("ads", [])


def find_ads(segs, ask=ask_model):
    spans = []
    for i, j in windows(segs):
        text = "\n".join(f"[{n}] {mmss(segs[n][0])} {segs[n][2]}" for n in range(i, j))
        for ad in ask(text):
            try:
                a, b = int(ad["first"]), int(ad["last"])
            except (KeyError, TypeError, ValueError):
                continue
            a, b = max(a, i), min(b, j - 1)
            if a <= b:
                spans.append([segs[a][0], segs[b][1]])
    return merge(spans)


def merge(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + JOIN_GAP_S:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [[round(a, 1), round(b, 1)] for a, b in out if b - a >= MIN_BREAK_S]


# ---------------------------------------------------------------- video transcripts

def transcripts_on():
    return bool(TRANSCRIPTS_DIR and WR1T3R_URL and TRANSCRIPTS_TOKEN and os.path.isdir(TRANSCRIPTS_DIR))


def next_video():
    """A finished download in TRANSCRIPTS_DIR (untouched for 2 minutes, not a
    .part), oldest first, or None."""
    now, found = time.time(), []
    # MeTube saves into <channel>/<title>.<ext> (its OUTPUT_TEMPLATE), so one level down too.
    for root, dirs, files in os.walk(TRANSCRIPTS_DIR):
        dirs[:] = [d for d in dirs if d != "failed" and not d.startswith(".")]
        for name in files:
            path = os.path.join(root, name)
            if os.path.splitext(name)[1].lower() not in MEDIA_EXTS:
                continue
            mtime = os.path.getmtime(path)
            if now - mtime > 120:
                found.append((mtime, path))
    return min(found)[1] if found else None


def find_link(title, channel):
    """The video's address, looked up by its title (and channel) with yt-dlp's
    search, when nothing beside the file says. "" when it can't tell."""
    if not title:
        return ""
    try:
        out = subprocess.run(["yt-dlp", "--flat-playlist", "--dump-json", f"ytsearch5:{channel} {title}"],
                             capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    want = re.sub(r"\W+", "", title).lower()
    for line in out.splitlines():
        try:
            hit = json.loads(line)
        except ValueError:
            continue
        # MeTube's file names swap characters a file can't have, so compare letters and digits only.
        if re.sub(r"\W+", "", hit.get("title") or "").lower() == want and hit.get("id"):
            return "https://www.youtube.com/watch?v=" + hit["id"]
    return ""


def video_info(path):
    """Title, channel, link and date: from yt-dlp's .info.json beside it
    (MeTube with writeinfojson), else from a name like "Channel - Title [id].ext"."""
    stem = os.path.splitext(path)[0]
    info = {}
    for cand in (stem + ".info.json", re.sub(r"\.f\d+$", "", stem) + ".info.json"):
        if os.path.exists(cand):
            try:
                with open(cand, encoding="utf-8") as f:
                    info = json.load(f)
            except (OSError, ValueError):
                info = {}
            break
    base = os.path.basename(stem)
    m = re.search(r"\[([A-Za-z0-9_-]{11})\]$", base)
    vid = info.get("id") or (m.group(1) if m else None)
    name = re.sub(r"\s*\[[A-Za-z0-9_-]{11}\]$", "", base)
    parent = os.path.dirname(path)
    if os.path.abspath(parent) != os.path.abspath(TRANSCRIPTS_DIR):
        channel, title = os.path.basename(parent), name
    else:
        channel, title = (name.split(" - ", 1) + [""])[:2] if " - " in name else ("", name)
    title = info.get("title") or title or name
    channel = info.get("uploader") or info.get("channel") or channel
    url = info.get("webpage_url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "") or find_link(title, channel)
    if not vid:
        m = re.search(r"[?&]v=([A-Za-z0-9_-]{11})", url)
        vid = m.group(1) if m else None
    return {
        "title": title,
        "channel": channel,
        "url": url,
        "id": vid,
        "uploaded": (lambda d: f"{d[:4]}-{d[4:6]}-{d[6:8]}" if d and len(d) == 8 else "")(info.get("upload_date") or ""),
        "duration": info.get("duration"),
        "json": stem + ".info.json" if info else None,
    }


def note_name(title):
    return (re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]+', " ", title or "Untitled")).strip().lstrip(".")[:100].strip() or "Untitled")


def stamp_link(url, vid, t):
    label = (f"{int(t // 3600)}:" if t >= 3600 else "") + f"{int(t % 3600 // 60):02d}:{int(t % 60):02d}"
    if vid and "youtube" in url:
        return f"[{label}](https://www.youtube.com/watch?v={vid}&t={int(t)}s)"
    return f"**{label}**"


def paragraphs(segs, url, vid):
    """The transcript in paragraphs: a new one after a pause of 2 s or about
    every minute, each starting with its time (a link to that moment)."""
    out, cur, start, last_end = [], [], None, None
    for a, b, text in segs:
        if cur and (a - last_end > 2 or a - start > 60) and re.search(r"[.?!]\W*$", cur[-1]):
            out.append(stamp_link(url, vid, start) + " " + " ".join(cur))
            cur = []
        if not cur:
            start = a
        cur.append(text)
        last_end = b
    if cur:
        out.append(stamp_link(url, vid, start) + " " + " ".join(cur))
    return out


def transcript_note(info, segs, day):
    q = json.dumps
    lines = ["---", "title: " + q(info["title"])]
    if info["url"]:
        lines.append("url: " + q(info["url"]))
    if info["channel"]:
        lines.append("channel: " + q(info["channel"]))
    if info["uploaded"]:
        lines.append("published: " + info["uploaded"])
    lines += ["transcribed: " + day, "tags: [\"transcript\"]", "---", "", "# " + re.sub(r"\s+", " ", info["title"]).strip(), ""]
    if info["url"]:
        lines += [f"From [{info['channel'] or 'the video'}]({info['url']}). Transcribed by Whisper ({TRANSCRIPT_MODEL}) at home.", ""]
    lines += [p + "\n" for p in paragraphs(segs, info["url"], info["id"])]
    return "\n".join(lines)


def today():
    try:
        from zoneinfo import ZoneInfo
        import datetime
        return datetime.datetime.now(ZoneInfo(TIMEZONE)).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001 - no zone data: UTC's date is close enough
        return time.strftime("%Y-%m-%d", time.gmtime())


def put_note(text, title, day):
    stem = f"{TRANSCRIPTS_FOLDER}/{day} {note_name(title)}"
    for n in range(1, 21):
        path = stem + (f" {n}" if n > 1 else "") + ".md"
        r = requests.put(WR1T3R_URL + "/api/file", params={"path": path}, data=text.encode("utf-8"), timeout=60,
                         headers={"Authorization": "Bearer " + TRANSCRIPTS_TOKEN, "If-None-Match": "*",
                                  "Content-Type": "text/markdown; charset=utf-8"})
        if r.status_code == 412:
            continue
        if r.status_code == 401:
            raise RuntimeError("wr1t3r turned the token down: its TRANSCRIPTS_TOKEN and this one must match")
        if not r.ok:
            raise RuntimeError(f"wr1t3r answered {r.status_code}: {r.text[:200]}")
        return path
    raise RuntimeError("20 notes with that name already")


def do_video(path):
    info = video_info(path)
    log(f"video: {info['channel']}: {info['title']}")
    t0 = time.time()
    segs = transcribe(path, TRANSCRIPT_MODEL, careful=True)
    if not segs:
        raise RuntimeError("Whisper heard no speech in it")
    day = today()
    where = put_note(transcript_note(info, segs, day), info["title"], day)
    for p in (path, info["json"]):
        if p and os.path.exists(p):
            os.remove(p)
    # The channel's folder MeTube made, once it's empty.
    parent = os.path.dirname(path)
    if os.path.abspath(parent) != os.path.abspath(TRANSCRIPTS_DIR):
        try:
            os.rmdir(parent)
        except OSError:
            pass
    log(f"  saved to wr1t3r as {where} ({len(segs)} lines, {int(time.time() - t0)} s)")


def video_failed(path, err):
    log("  failed:", err)
    bad = os.path.join(TRANSCRIPTS_DIR, "failed")
    os.makedirs(bad, exist_ok=True)
    info = video_info(path)
    for p in (path, info["json"]):
        if p and os.path.exists(p):
            shutil.move(p, os.path.join(bad, os.path.basename(p)))
    with open(os.path.join(bad, os.path.basename(path) + ".error.txt"), "w", encoding="utf-8") as f:
        f.write(str(err) + "\n")


# ---------------------------------------------------------------- one episode

def work(ep):
    tmp = tempfile.mkdtemp(prefix="adfinder-")
    try:
        ext = os.path.splitext(urllib.parse.urlparse(ep["media_url"]).path)[1][:6] or ".mp3"
        src, copy = os.path.join(tmp, "episode" + ext), os.path.join(tmp, "copy.mp3")
        t0 = time.time()
        download(ep["media_url"], src)
        seconds = duration_of(src)
        br = make_copy(src, copy, seconds)
        os.remove(src)
        log(f"  copy made: {mmss(seconds)} long, {br} kbps, {os.path.getsize(copy) // 1024} KB")
        segs = transcribe(copy)
        log(f"  transcribed: {len(segs)} lines in {int(time.time() - t0)} s so far")
        if not segs:
            raise RuntimeError("Whisper heard no speech in it")
        breaks = find_ads(segs)
        total = sum(b - a for a, b in breaks)
        note = f"{len(breaks)} break{'' if len(breaks) == 1 else 's'}, {mmss(total)} in all (Whisper {WHISPER_MODEL}, {OLLAMA_MODEL})"
        # The model marking most of the episode is the model going wrong, not a show that's all ads.
        if total > 0.5 * seconds:
            note = f"Left alone: the model marked {mmss(total)} of {mmss(seconds)} as ads, which can't be right"
            breaks = []
        with open(copy, "rb") as f:
            r = reader("PUT", f"/api/ads/{ep['id']}/copy", data=f, timeout=600,
                       headers={"Content-Type": "audio/mpeg", "Content-Length": str(os.path.getsize(copy))})
        if not r.ok:
            raise RuntimeError(f"Reader didn't take the copy: {r.status_code} {r.text[:200]}")
        r = reader("POST", f"/api/ads/{ep['id']}", json={"breaks": breaks, "transcript": to_vtt(segs), "note": note})
        if not r.ok:
            raise RuntimeError(f"Reader didn't take the results: {r.status_code} {r.text[:200]}")
        log(f"  done in {int(time.time() - t0)} s: {note}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def idle():
    """Waits IDLE_MINUTES, or until a video lands in TRANSCRIPTS_DIR."""
    end = time.time() + IDLE_MINUTES * 60
    while time.time() < end:
        time.sleep(30)
        if transcripts_on() and next_video():
            return


def main():
    if not ADS_TOKEN and not transcripts_on():
        sys.exit("Nothing to do: set ADS_TOKEN (podcast ads) or TRANSCRIPTS_DIR, WR1T3R_URL and TRANSCRIPTS_TOKEN (video transcripts)")
    if ADS_TOKEN:
        log(f"ad finder: {READER_URL}, model {OLLAMA_MODEL} at {OLLAMA_URL}, Whisper {WHISPER_MODEL}")
    if transcripts_on():
        log(f"video transcripts: {TRANSCRIPTS_DIR} -> {WR1T3R_URL} {TRANSCRIPTS_FOLDER}/, Whisper {TRANSCRIPT_MODEL}")
    while True:
        # Videos first (you asked for those yourself), and they don't need Cerebro.
        if transcripts_on():
            video = next_video()
            if video:
                try:
                    do_video(video)
                except Exception as e:  # noqa: BLE001 - kept in failed/ with the reason, and on to the next
                    video_failed(video, e)
                continue
        if not ADS_TOKEN:
            time.sleep(60)
            continue
        try:
            if not ollama_up():
                log(f"Cerebro's Ollama isn't answering at {OLLAMA_URL}; trying again in {IDLE_MINUTES:g} min")
                idle()
                continue
            r = reader("POST", "/api/ads/next")
            if r.status_code == 204:
                idle()
                continue
            if r.status_code == 401:
                sys.exit("Reader turned the token away: ADS_TOKEN doesn't match the Worker's")
            r.raise_for_status()
            ep = r.json()["episode"]
            log(f"#{ep['id']} {ep.get('feed_title', '')}: {ep.get('title', '')}")
            try:
                work(ep)
            except Exception as e:  # noqa: BLE001 - any failure is reported to Reader for this one episode
                log("  failed:", e)
                try:
                    reader("POST", f"/api/ads/{ep['id']}", json={"error": str(e)[:480]})
                except requests.RequestException:
                    pass
        except requests.RequestException as e:
            log("Reader isn't answering:", e)
            time.sleep(60)


if __name__ == "__main__":
    main()
