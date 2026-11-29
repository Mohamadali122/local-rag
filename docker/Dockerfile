# Base pinned by digest (python:3.12-slim, 2026-11-24). Bump deliberately: docker pull python:3.12-slim, then copy the new digest.
FROM python:3.12-slim@sha256:37fc60d303cb9294d3718b5b48998a0210bb1c73611c1399ef5eb7964c0536e5 AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1 TESSDATA_PREFIX=/opt/tessdata
# OCR: Tesseract from Debian + pinned, hash-checked 'best' models for Arabic, English, French (P3).
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*
COPY docker/fetch_tessdata.py /tmp/fetch_tessdata.py
RUN python /tmp/fetch_tessdata.py /opt/tessdata && rm /tmp/fetch_tessdata.py
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin rag \
 && mkdir /data && chown 10001:10001 /data   # ownership is copied into a fresh named volume
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-compile --require-hashes -r requirements.txt
COPY backend/app ./app
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8000/api/roots', timeout=4); sys.exit(0)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header", "--no-access-log", "--workers", "1"]

FROM app AS test
USER root
COPY requirements-test.txt .
RUN pip install --no-compile --require-hashes -r requirements-test.txt
COPY tests ./tests
USER 10001
ENV RAG_DATA_DIR=/tmp/ragdata RAG_SOURCES_DIR=/tmp/sources
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]
