# Jarvis Telegram bot as a long-running worker (polls Telegram; no web port needed).
# Python pinned to .python-version (3.11).
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Persistent state (memory, inbox). Mount a volume here or set DATA_DIR / JARVIS_DATA_DIR.
ENV DATA_DIR=/data
RUN mkdir -p /data
VOLUME ["/data"]

# If the host sets PORT, a tiny health endpoint answers GET /health on it.
CMD ["python", "bot.py"]
