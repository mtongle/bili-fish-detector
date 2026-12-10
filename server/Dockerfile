# syntax=docker/dockerfile:1
# 构建上下文 = fish-detector/ 根目录：
#   docker build -f server/Dockerfile -t fish-detector-server .
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FISH_CONFIG=/app/config.json

WORKDIR /app

COPY server/requirements.txt /app/server/requirements.txt
RUN pip install --no-cache-dir -r /app/server/requirements.txt

COPY server/server_api.py /app/server/server_api.py
COPY server/config.example.json /app/config.json
COPY embedded/fish_embedded/__init__.py /app/embedded/fish_embedded/__init__.py
COPY embedded/fish_embedded/trees.py /app/embedded/fish_embedded/trees.py
COPY model/ /app/model/

RUN useradd --system --uid 10001 --no-create-home fish \
 && chown -R fish:fish /app
USER fish

EXPOSE 8790

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
  CMD python -c "import json,sys,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:8790/health', timeout=3)); sys.exit(0 if d.get('status')=='ok' else 1)"

CMD ["python", "/app/server/server_api.py"]
