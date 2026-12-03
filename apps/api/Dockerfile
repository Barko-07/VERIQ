FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
# OpenCV runtime libraries
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
# Warm the OCR model download into the image at build time.
RUN python -c "from rapidocr_onnxruntime import RapidOCR; RapidOCR()"

COPY alembic.ini ./
COPY migrations ./migrations
COPY models ./models
COPY veriq ./veriq

RUN useradd --system --uid 10001 veriq && mkdir -p /data/storage && chown -R veriq /data
USER veriq
ENV VERIQ_STORAGE_DIR=/data/storage VERIQ_MODELS_DIR=/app/models
EXPOSE 8000
# Only trust X-Forwarded-For from the reverse proxy (FORWARDED_ALLOW_IPS, set in docker-compose).
# Trusting '*' would let any client forge its IP and bypass per-IP rate limits.
ENV FORWARDED_ALLOW_IPS=127.0.0.1
CMD ["sh", "-c", "alembic upgrade head && uvicorn veriq.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]
