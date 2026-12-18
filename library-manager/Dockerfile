FROM python:3.11-slim AS builder

WORKDIR /build

RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc g++ && \
    rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
COPY backend/ backend/

RUN pip wheel --no-cache-dir --wheel-dir=/wheels ".[all]"

# ---------------------------------------------------------------------------
FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && \
    apt-get install -y --no-install-recommends curl && \
    rm -rf /var/lib/apt/lists/*

COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir /wheels/* && rm -rf /wheels

COPY backend/ .

# COPY preserves host modes, including 0600 files from a private checkout.
# Give the service group read access to the code. Only its data is writable.
RUN useradd -r -s /bin/false appuser && \
    chgrp -R appuser /app && chmod -R g=rX,o-w /app && \
    mkdir -p /app/data/content && \
    chown -R appuser:appuser /app/data

USER appuser
RUN test -r /app/main.py && test ! -w /app/main.py && test -w /app/data/content

ARG LAMB_BUILD_REVISION=unknown
LABEL org.opencontainers.image.revision=$LAMB_BUILD_REVISION

EXPOSE 9091

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD curl -f http://127.0.0.1:9091/health || exit 1

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "9091"]
