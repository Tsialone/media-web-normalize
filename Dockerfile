FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TRANSCODAGE_STORAGE_DIR=/app/storage \
    TRANSCODAGE_DATABASE_URL=sqlite:////app/storage/transcodage.db

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system appuser \
    && useradd --system --gid appuser --create-home --home-dir /home/appuser appuser

WORKDIR /app

COPY pyproject.toml alembic.ini main.py ./
COPY migrations ./migrations
COPY src ./src

RUN pip install --no-cache-dir . \
    && mkdir -p /app/storage/inputs /app/storage/api_inputs /app/storage/outputs /app/storage/segments /app/storage/logs \
    && chown -R appuser:appuser /app

VOLUME ["/app/storage"]

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["python", "main.py", "serve", "--host", "0.0.0.0", "--port", "8000"]
