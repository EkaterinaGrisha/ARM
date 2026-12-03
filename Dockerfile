# Веб-интерфейс + API + базовый конвейер (с OCR) в одном образе.
#   docker build -t arm-kd .
#   docker run -p 127.0.0.1:8000:8000 -v arm-data:/data arm-kd   (the API has no login: keep the port local)
FROM node:22-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# The PP-OCRv5 recognizer (ADR-0024) and text detector (ADR-0036), converted to ONNX: PaddlePaddle has Linux wheels for x86-64 only, and
# the ONNX file is the same on any platform
FROM --platform=linux/amd64 python:3.11-slim AS models
# PaddlePaddle needs the OpenMP runtime, which the slim image lacks
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir paddlepaddle==3.3.1 paddle2onnx==2.1.0 packaging==26.3 setuptools==84.2.1 pyyaml==6.0.2
COPY configs/models.yaml /app/configs/models.yaml
COPY scripts/fetch_ppocr.py /app/scripts/fetch_ppocr.py
RUN ARM_CONFIG_DIR=/app/configs ARM_MODELS_DIR=/app/models python /app/scripts/fetch_ppocr.py
# The Russian word forms that correct letters of the GOST type (ADR-0037)
COPY scripts/fetch_lexicon.py /app/scripts/fetch_lexicon.py
RUN ARM_CONFIG_DIR=/app/configs ARM_MODELS_DIR=/app/models python /app/scripts/fetch_lexicon.py

FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-rus fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY packages/kdcheck /app/packages/kdcheck
RUN pip install --no-cache-dir --no-deps /app/packages/kdcheck
# Thresholds, templates, dictionaries and limits (ADR-0012); mount another folder over it to change them
COPY configs/ /app/configs/
# Versioned prompts of the vision-language model (ADR-0014)
COPY prompts/ /app/prompts/
COPY --from=models /app/models /app/models
COPY backend/ ./
COPY --from=frontend /app/frontend/dist /app/frontend/dist
# onnxruntime may spin for ever at the exit of a process reading files, in the teardown of its telemetry. The job
# process starts in the folder of its job, so arm_web is found by PYTHONPATH, not by the working directory
ENV ARM_DATA_DIR=/data \
    ARM_CONFIG_DIR=/app/configs \
    ARM_PROMPTS_DIR=/app/prompts \
    ARM_MODELS_DIR=/app/models \
    ARM_FRONTEND_DIST=/app/frontend/dist \
    ORT_DISABLE_TELEMETRY=1 \
    PYTHONPATH=/app/backend \
    PYTHONUNBUFFERED=1
# The service runs as a user of its own, not root: an uploaded file that breaks a reader gets no more than this user
RUN useradd --system --uid 10001 --home-dir /data --no-create-home arm && mkdir -p /data && chown arm /data
USER arm
VOLUME /data
EXPOSE 8000
CMD ["python", "-m", "arm_web", "serve", "--host", "0.0.0.0", "--port", "8000"]
