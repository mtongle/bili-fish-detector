# CPU-first launcher image. The launcher owns process lifecycle and writable state.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FISH_DATA_DIR=/data \
    FISH_CONFIG=/data/config.json \
    FISH_RESOURCE_ROOT=/app \
    FISH_EMBEDDED_MODEL_DIR=/models/embeddinggemma-2 \
    FISH_EMBEDDING_PROVIDER=openai \
    FISH_EMB_PROVIDER=openai

WORKDIR /app
COPY . /app
ARG FISH_SOURCE_SHA=unrecorded-local-build
ENV FISH_SOURCE_SHA=${FISH_SOURCE_SHA}

RUN if [ ! -f /app/pyproject.toml ] || [ ! -f /app/launcher/fish_launcher/__main__.py ]; then \
      echo "BLOCKED-ON-LAUNCHER: packaged fish_launcher and root pyproject.toml are required" >&2; \
      exit 1; \
    fi \
 && test -f /app/server/server_api.py \
 && test -f /app/server/config.example.json \
 && python packaging/prepare_api.py --destination /app \
 && python -m pip install --upgrade pip \
 && python -m pip install -r packaging/requirements-runtime.txt \
 && python -m pip install --no-deps . \
 && useradd --system --uid 10001 --create-home --home-dir /home/fish fish \
 && mkdir -p /data /models \
 && chown -R fish:fish /data /models /home/fish

ENV HOME=/home/fish

USER 10001:10001
EXPOSE 8790
VOLUME ["/data", "/models"]

CMD ["sh", "-c", "trap 'fish-detector stop >/dev/null 2>&1 || true; exit 0' TERM INT; fish-detector start || exit $?; while fish-detector status --json | python -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get(\"process_alive\") and d.get(\"embedding_ready\") else 1)'; do sleep 2; done; exit 1"]
