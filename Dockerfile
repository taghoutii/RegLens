# syntax=docker/dockerfile:1.7
# API image for RegLens. Multi-stage, non-root, CPU-only, and it starts with no network:
# decision D1 bakes the model weights in (docs/backlog_remaining.md).
#
# Build (repository root). Fetch the weights as their own build first:
#   docker build --target weights -t reglens-weights .
#   docker build -t reglens-api .
# BuildKit builds the stages in parallel, so a failure in `builder` cancels the weights
# stage mid-download and a cancelled layer is not cached. Doing it in two commands means a
# slow or flaky link costs the 4.6 GB at most once.
# Run against the development Qdrant and Redis by joining their compose network, which
# avoids host.docker.internal entirely: docker-compose.yml binds those ports to 127.0.0.1,
# and the dev Redis may not be published to the host at all.
#   docker run --rm --name reglens-api --network reglens_default -p 8001:8000 \
#     --env-file .env \
#     -e QDRANT_URL=http://qdrant:6333 \
#     -e REDIS_URL=redis://redis:6379/0 \
#     -e CORPUS_VERSION=local-6886 reglens-api
# .env points QDRANT_URL and REDIS_URL at 127.0.0.1, which inside a container means the
# container itself, so both must be overridden; -e wins over --env-file.
# Host port 8001, not 8000: Windows IP Helper (iphlpsvc) holds 8000 on the dev machine.
#
# Stage order is chosen for the layer cache: the 4.6 GB of weights depend only on
# scripts/prefetch_models.py, so editing application code never re-downloads them.

ARG PYTHON_IMAGE=python:3.11-slim-bookworm
ARG HF_HUB_VERSION=2.8.0
ARG TORCH_VERSION=2.15.0

# ---------------------------------------------------------------- weights (4.6 GB)
# Only the 14 files the pipeline loads. Fetched file by file on purpose: see
# scripts/prefetch_models.py for why that, and not snapshot_download, is what lets
# HF_HUB_OFFLINE=1 serve this cache without placeholder files.
FROM ${PYTHON_IMAGE} AS weights
ARG HF_HUB_VERSION
ENV HF_HOME=/opt/hf
RUN pip install --no-cache-dir "huggingface_hub[hf_xet]==${HF_HUB_VERSION}"
COPY scripts/prefetch_models.py /tmp/prefetch_models.py
RUN python /tmp/prefetch_models.py && rm -rf /opt/hf/hub/.locks /opt/hf/xet

# ---------------------------------------------------------------- builder
FROM ${PYTHON_IMAGE} AS builder
ARG TORCH_VERSION
# No PIP_NO_CACHE_DIR here: the cache mounts below reuse downloads across attempts, so a
# retry after a timeout resumes instead of refetching gigabytes. PIP_DEFAULT_TIMEOUT is the
# per-read socket timeout (default 15 s), which a ~300 kB/s link exceeds on a large wheel.
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=300 \
    PIP_RETRIES=10 \
    PATH=/opt/venv/bin:$PATH
# lxml and the presidio stack need a compiler; none of this reaches the runtime image.
RUN apt-get update \
 && apt-get install --no-install-recommends -y build-essential \
 && rm -rf /var/lib/apt/lists/*
RUN python -m venv /opt/venv
# CPU torch first, from the PyTorch index: on Linux, PyPI's default build bundles CUDA
# (several GB) and there is no GPU here. The pin matches pyproject, so the install below
# finds it satisfied and does not pull the CUDA wheel.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install "torch==${TORCH_VERSION}" --index-url https://download.pytorch.org/whl/cpu
WORKDIR /build
COPY pyproject.toml README.md ./
COPY src ./src
# `models` brings the two spaCy wheels (en_core_web_md, fr_core_news_md) that Presidio and
# the sentence splitter load; they install into site-packages, so nothing to prefetch.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install ".[models]"

# ---------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --system reglens \
 && useradd --system --gid reglens --no-log-init --home-dir /app reglens

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/opt/hf \
    HF_HUB_OFFLINE=1 \
    HF_HUB_DISABLE_SYMLINKS_WARNING=1 \
    TOKENIZERS_PARALLELISM=false \
    OMP_NUM_THREADS=4

COPY --from=builder --chown=reglens:reglens /opt/venv /opt/venv
COPY --from=weights --chown=reglens:reglens /opt/hf /opt/hf

WORKDIR /app
# data/sources.yaml is read at startup: it supplies the act aliases the answer cache and
# the PII guard use. The corpus itself is not copied; see CORPUS_VERSION below.
COPY --chown=reglens:reglens data/sources.yaml ./data/sources.yaml

USER reglens
EXPOSE 8000

# The first query must not pay for loading bge-m3, the reranker and two spaCy models, so
# the start period covers it: about 2 minutes on a laptop CPU, longer on a small instance.
HEALTHCHECK --interval=30s --timeout=10s --start-period=240s --retries=3 \
    CMD ["python", "-c", "import httpx,sys; sys.exit(0 if httpx.get('http://127.0.0.1:8000/api/v1/health', timeout=5).status_code == 200 else 1)"]

CMD ["uvicorn", "reglens.api.app:app", "--host", "0.0.0.0", "--port", "8000"]

# Environment this image expects (all secrets from the environment, never baked in):
#   OPENROUTER_API_KEY  required; without it every question fails at generation
#   QDRANT_URL          e.g. http://qdrant:6333
#   REDIS_URL           e.g. redis://redis:6379/0
#   CORPUS_VERSION      set it. The answer cache versions its keys by hashing the chunk
#                       files, which are not in this image (data/processed is gitignored).
#                       Without it, cache_from_settings logs "cache off: corpus version
#                       unknown" and the API answers every question from scratch. Use a
#                       value that changes whenever the indexed corpus changes.
#   API_ALLOWED_ORIGINS the front's origin, e.g. ["http://localhost:3000"]
