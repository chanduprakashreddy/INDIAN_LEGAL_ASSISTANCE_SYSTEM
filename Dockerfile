FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STORAGE_PATH=/app/storage \
    LEXAI_LOW_MEMORY=1 \
    PORT=8000

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    libgl1 \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender1 \
    tesseract-ocr \
    tesseract-ocr-hin \
    tesseract-ocr-tel \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/backend/requirements.txt

COPY backend /app/backend

# Copy and decompress compact SQLite FTS5 RAG index (60 MB gz -> 180 MB on disk, ~142 MB RAM)
RUN mkdir -p /app/storage/derived/rag_v2 /app/storage/uploads /app/storage/enhanced /app/storage/generated /app/storage/logs
COPY storage/derived/rag_v2/rag_fts.db.gz /app/storage/derived/rag_v2/rag_fts.db.gz
RUN gunzip -f /app/storage/derived/rag_v2/rag_fts.db.gz

WORKDIR /app/backend

EXPOSE 8000

CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
