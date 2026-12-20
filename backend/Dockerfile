# syntax=docker/dockerfile:1.7

ARG NODE_IMAGE=node:20-alpine
ARG PYTHON_IMAGE=python:3.11-slim

FROM ${NODE_IMAGE} AS frontend-build
WORKDIR /frontend/svelte-app

# Local builds can use git. Compose passes the revision for source snapshots.
RUN apk add --no-cache git

COPY frontend/chat-markdown/ /frontend/chat-markdown/
COPY frontend/svelte-app/package.json ./package.json
RUN npm install --install-links

COPY frontend/svelte-app/ ./
ARG LAMB_BUILD_REVISION=unknown
RUN test -f static/config.js || cp static/config.js.sample static/config.js
RUN npm run build

# LTI module app (lamb-0.8): built into /frontend/build/m/ next to the Creator app
WORKDIR /frontend/module-chat
COPY frontend/module-chat/package.json ./package.json
RUN npm install --install-links
COPY frontend/module-chat/ ./
RUN test -f static/config.js || cp static/config.js.sample static/config.js
RUN npm run build

# LTI module app (lamb-0.8): built into /frontend/build/m/ next to the Creator app
WORKDIR /frontend/module-file-eval
COPY frontend/module-file-eval/package.json ./package.json
RUN npm install
COPY frontend/module-file-eval/ ./
RUN test -f static/config.js || cp static/config.js.sample static/config.js
RUN npm run build

FROM ${PYTHON_IMAGE} AS runtime
WORKDIR /app/backend

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PORT=9099

RUN apt-get update && apt-get install -y --no-install-recommends curl git && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -r requirements.txt
# Prepare and verify GPT-2 vocabulary once. No downloads during Moodle reviews or KB jobs.
ENV TIKTOKEN_CACHE_DIR=/usr/local/share/tiktoken
RUN python -c "import tiktoken; tiktoken.get_encoding('gpt2')"
# Fingerprint of the installed requirements; dev containers compare it against
# the bind-mounted requirements.txt to detect dependencies newer than the image.
RUN sha256sum requirements.txt | cut -d' ' -f1 > /usr/local/lib/lamb-requirements.sha256

COPY backend/ ./
# An existing static volume hides new files in /app/backend/static.
# Keep the release assets separate from uploads and the older client.
COPY backend/static/css/ /app/release-static/css/
COPY backend/static/img/ /app/release-static/img/
COPY backend/static/md/ /app/release-static/md/
COPY backend/static/json/ /app/release-static/json/
COPY --from=frontend-build /frontend/build /app/frontend/build
RUN chmod +x /app/backend/docker-entrypoint.py

ARG LAMB_BUILD_REVISION=unknown
LABEL org.opencontainers.image.revision=$LAMB_BUILD_REVISION

EXPOSE 9099

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=5 CMD curl --fail --max-time 4 http://127.0.0.1:${PORT}/status || exit 1

ENTRYPOINT ["python", "/app/backend/docker-entrypoint.py"]
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "9099", "--forwarded-allow-ips", "*"]
