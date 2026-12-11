# CPU-first launcher image. The launcher owns process lifecycle and writable state.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FISH_DATA_DIR=/data

WORKDIR /app
COPY . /app

RUN if [ ! -f /app/pyproject.toml ] || [ ! -f /app/fish_launcher/__main__.py ]; then \
      echo "BLOCKED-ON-LAUNCHER: fish_launcher and root pyproject.toml are required" >&2; \
      exit 1; \
    fi \
 && python -m pip install --upgrade pip \
 && python -m pip install -r packaging/requirements-runtime.txt \
 && python -m pip install ./embedded --no-deps \
 && python -m pip install . \
 && useradd --system --uid 10001 --create-home --home-dir /home/fish fish \
 && mkdir -p /data /models \
 && chown -R fish:fish /data /models /home/fish

ENV HOME=/home/fish \
    FISH_EMBEDDED_MODEL_DIR=/models/embeddinggemma-2

USER 10001:10001
EXPOSE 8790
VOLUME ["/data", "/models"]

CMD ["fish-detector", "start"]
