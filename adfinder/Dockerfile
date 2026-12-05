# Reader's ad finder (docs/setup.md, "Ad skipping").
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
# av is pinned: newer av (19) dropped the metadata_errors argument faster-whisper 1.1.1 passes.
# yt-dlp only looks a video's address up by its title, for a transcript's link.
RUN pip install --no-cache-dir faster-whisper==1.1.1 requests==2.32.3 av==13.1.0 yt-dlp
# Whisper's model is downloaded once into /models (a volume), not into the image.
ENV HF_HOME=/models PYTHONUNBUFFERED=1
COPY adfinder.py /app/adfinder.py
CMD ["python", "/app/adfinder.py"]
