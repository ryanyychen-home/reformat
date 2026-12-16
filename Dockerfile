FROM node:22-bookworm-slim AS frontend
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm AS runtime
LABEL org.opencontainers.image.source="https://github.com/ryanyychen-home/reformat"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    REFORMAT_DATA_DIR=/data REFORMAT_FRONTEND_DIR=/app/frontend/dist
RUN apt-get update && apt-get install -y --no-install-recommends libcairo2 libffi8 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 reformat && useradd -u 10001 -g reformat -M reformat \
    && mkdir /data && chown reformat:reformat /data
WORKDIR /app
COPY backend/requirements.lock /app/requirements.lock
RUN pip install --no-cache-dir -r requirements.lock
COPY backend/ /app/backend/
RUN pip install --no-cache-dir --no-deps ./backend
COPY --from=frontend /build/frontend/dist /app/frontend/dist
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
# Exactly one ASGI process owns startup recovery and cleanup.
CMD ["uvicorn", "reformat.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
