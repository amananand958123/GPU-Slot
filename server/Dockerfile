# Try GPU Slot without a GPU: docker compose up (see compose.yaml). With no nvidia-smi the GPU card is simply hidden.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends procps util-linux curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
COPY static ./static
ENV GS_DB=/data/gpuslot.db GS_WORK=/data/work GS_BACKUP_DIR=/data/backups
VOLUME /data
EXPOSE 8100
HEALTHCHECK --interval=30s --timeout=5s CMD curl -fsS http://127.0.0.1:8100/healthz || exit 1
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8100", "--proxy-headers"]
