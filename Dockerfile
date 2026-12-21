# syntax=docker/dockerfile:1
# ---------- Giai đoạn 1: build frontend ----------
FROM node:22-slim AS frontend
WORKDIR /fe
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- Giai đoạn 2: backend + OCR + LibreOffice ----------
FROM python:3.12-slim-bookworm
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

# Tesseract, OCRmyPDF phụ thuộc (ghostscript, qpdf, unpaper), LibreOffice Writer (headless) và font tương thích Word
RUN apt-get update && apt-get install -y --no-install-recommends \
      tesseract-ocr tesseract-ocr-vie tesseract-ocr-eng tesseract-ocr-osd \
      ghostscript qpdf unpaper pngquant libgl1 curl ca-certificates \
      libreoffice-writer libreoffice-java-common- \
      fonts-liberation fonts-liberation2 fonts-crosextra-carlito fonts-crosextra-caladea \
      fonts-dejavu fonts-noto-core fonts-noto-cjk fontconfig \
    && rm -rf /var/lib/apt/lists/*

# tessdata_fast và tessdata_best (Apache-2.0) cho tiếng Việt, tiếng Anh, osd
ARG TESSDATA_REF=4.1.0
RUN set -eux; \
    for kind in fast best; do \
      mkdir -p /opt/tessdata_$kind; \
      for lang in vie eng osd; do \
        curl -fsSL -o /opt/tessdata_$kind/$lang.traineddata \
          https://github.com/tesseract-ocr/tessdata_$kind/raw/$TESSDATA_REF/$lang.traineddata; \
      done; \
    done

RUN useradd -m -u 10001 docextract
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt
RUN set -eux; \
    sys_td="$(ls -d /usr/share/tesseract-ocr/*/tessdata | head -n1)"; \
    for kind in fast best; do \
      ln -sfn "$sys_td/configs" /opt/tessdata_$kind/configs; \
      ln -sfn "$sys_td/tessconfigs" /opt/tessdata_$kind/tessconfigs; \
      ln -sfn "$sys_td/pdf.ttf" /opt/tessdata_$kind/pdf.ttf; \
    done

# PaddleOCR DBNet (rapidocr-onnxruntime, Apache-2.0) + VietOCR (MIT) chạy CPU cục bộ
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --default-timeout=300 --retries 10 \
      rapidocr-onnxruntime einops gdown pyyaml
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --default-timeout=300 --retries 10 \
      --index-url https://download.pytorch.org/whl/cpu torch torchvision
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --default-timeout=300 --retries 10 --no-deps vietocr

# Tải sẵn trọng số VietOCR để xử lý hoàn toàn offline lúc chạy
RUN set -eux; \
    mkdir -p /opt/vietocr; \
    curl -fSL --retry 5 --retry-delay 3 -C - -o /opt/vietocr/vgg_seq2seq.pth https://vocr.vn/data/vietocr/vgg_seq2seq.pth; \
    curl -fSL --retry 5 --retry-delay 3 -C - -o /opt/vietocr/vgg_transformer.pth https://vocr.vn/data/vietocr/vgg_transformer.pth

COPY backend/ backend/
COPY --from=frontend /fe/dist frontend/dist

ENV STORAGE_DIR=/app/storage \
    TESSDATA_FAST_DIR=/opt/tessdata_fast \
    TESSDATA_BEST_DIR=/opt/tessdata_best \
    TESSDATA_PREFIX=/opt/tessdata_fast \
    VIETOCR_WEIGHTS_DIR=/opt/vietocr \
    FRONTEND_DIST=/app/frontend/dist
RUN mkdir -p /app/storage/originals /app/storage/converted /app/storage/temp && chown -R docextract /app/storage
USER docextract
WORKDIR /app/backend
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD curl -fs http://localhost:8000/api/health || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
