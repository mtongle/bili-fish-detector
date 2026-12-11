# Internal CI-only API smoke image. Not the user-facing Docker image.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY packaging/requirements-api.txt /app/packaging/requirements-api.txt
RUN python -m pip install --no-cache-dir -r /app/packaging/requirements-api.txt \
 && useradd --system --uid 10001 --no-create-home fish
COPY server/server_api.py /app/server/server_api.py
COPY server/config.example.json /app/server/config.example.json
COPY embedded/fish_embedded/__init__.py /app/embedded/fish_embedded/__init__.py
COPY embedded/fish_embedded/trees.py /app/embedded/fish_embedded/trees.py
COPY model/semantic_lgb.json /app/model/semantic_lgb.json
USER 10001:10001
EXPOSE 8790
CMD ["python", "/app/server/server_api.py"]
