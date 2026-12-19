FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    SENTINEL_DB=/data/sentinel.db SENTINEL_DATA_DIR=/data/raw

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY sentinel ./sentinel

# Run as a non-root user; /data is the only writable path and is meant to be a volume.
RUN useradd --create-home app && mkdir -p /data/raw && chown -R app /data
USER app
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"

CMD ["uvicorn", "sentinel.api:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8000"]
