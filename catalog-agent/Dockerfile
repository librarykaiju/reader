# The media catalog's agent (docs/setup.md, Part 10).
FROM python:3.12-slim
RUN pip install --no-cache-dir requests==2.32.3
ENV PYTHONUNBUFFERED=1
COPY agent.py /app/agent.py
CMD ["python", "/app/agent.py"]
