FROM debian:bookworm-slim AS ocr_languages
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr-eng tesseract-ocr-fil && rm -rf /var/lib/apt/lists/*

FROM python:3.11-slim
COPY --from=ocr_languages /usr/share/tesseract-ocr/5/tessdata/ /opt/tessdata/
ENV TESSDATA_PREFIX=/opt/tessdata
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080 STORAGE_MODE=none
COPY requirements-cloud.txt .
RUN pip install --no-cache-dir -r requirements-cloud.txt
COPY ticketpilot/ ./ticketpilot/
COPY data/knowledge_base.json ./data/knowledge_base.json
COPY artifacts/model_numpy.npz artifacts/vectorizer.joblib ./artifacts/
RUN useradd -r -u 10001 appuser && mkdir -p /app/state && chown -R appuser:appuser /app
USER appuser
EXPOSE 8080
CMD ["sh","-c","exec uvicorn ticketpilot.api:app --host 0.0.0.0 --port ${PORT:-8080}"]
