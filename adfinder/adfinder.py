"""Reader's ad finder: runs at home (a container on Archive).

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

_whisper = None


def transcribe(path):
    """-> [(start, end, text)] for the copy, in seconds."""
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel
        log("loading Whisper", WHISPER_MODEL)
        _whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8", cpu_threads=WHISPER_THREADS)
    segments, _info = _whisper.transcribe(path, beam_size=1, condition_on_previous_text=False, vad_filter=True)
    return [(round(s.start, 2), round(s.end, 2), s.text.strip()) for s in segments if s.text.strip()]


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


def main():
    if not ADS_TOKEN:
        sys.exit("ADS_TOKEN isn't set (the same value as the reader Worker's ADS_TOKEN secret)")
    log(f"ad finder: {READER_URL}, model {OLLAMA_MODEL} at {OLLAMA_URL}, Whisper {WHISPER_MODEL}")
    while True:
        try:
            if not ollama_up():
                log(f"Cerebro's Ollama isn't answering at {OLLAMA_URL}; trying again in {IDLE_MINUTES:g} min")
                time.sleep(IDLE_MINUTES * 60)
                continue
            r = reader("POST", "/api/ads/next")
            if r.status_code == 204:
                time.sleep(IDLE_MINUTES * 60)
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
