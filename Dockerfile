# syntax=docker/dockerfile:1

FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /usr/local/bin/
COPY pyproject.toml uv.lock ./

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --group postgres --no-install-project


FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PYTHONIOENCODING=utf-8 \
    HOME=/tmp \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

RUN groupadd --gid 10001 --system retail \
    && useradd --uid 10001 --gid 10001 --system --home-dir /tmp --shell /usr/sbin/nologin retail \
    && mkdir -p /app/runtime /data/cn-v1 \
    && chown -R retail:retail /app/runtime

COPY --from=builder --chown=root:root /app/.venv /app/.venv
COPY --chown=root:root pyproject.toml .env.example ./
COPY --chown=root:root agents ./agents
COPY --chown=root:root api ./api
COPY --chown=root:root core ./core
COPY --chown=root:root evaluation ./evaluation
COPY --chown=root:root knowledge/cny ./knowledge/cny
COPY --chown=root:root mcp_tools ./mcp_tools
COPY --chown=root:root memory ./memory
COPY --chown=root:root monitor ./monitor
COPY --chown=root:root skills ./skills

RUN /app/.venv/bin/python -m compileall -q agents api core evaluation mcp_tools memory monitor

USER 10001:10001

EXPOSE 8000

CMD ["uvicorn", "api.postgres_web:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]


FROM python:3.12-slim AS qwen-builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /build

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /usr/local/bin/
COPY evaluation/embedding_requirements.lock ./evaluation/embedding_requirements.lock

RUN --mount=type=cache,target=/root/.cache/uv \
    uv venv /opt/qwen-env --python /usr/local/bin/python3 \
    && uv pip sync --python /opt/qwen-env/bin/python \
       --extra-index-url https://download.pytorch.org/whl/cpu \
       --index-strategy unsafe-best-match \
       evaluation/embedding_requirements.lock


FROM runtime AS runtime-full

USER root

COPY --from=qwen-builder --chown=root:root /opt/qwen-env /opt/qwen-env
COPY --chown=root:root \
    knowledge/retail_v2/manifest.json \
    knowledge/retail_v2/knowledge.jsonl \
    knowledge/retail_v2/entries.json \
    knowledge/retail_v2/TAU2-LICENSE.txt \
    ./knowledge/retail_v2/

RUN mkdir -p /models/qwen /models/chroma_cache

ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    TOKENIZERS_PARALLELISM=false \
    RETAIL_QWEN_PYTHON=/opt/qwen-env/bin/python \
    RETAIL_QWEN_MODEL_DIR=/models/qwen \
    CHROMA_EMBEDDING_CACHE=/models/chroma_cache

USER 10001:10001

EXPOSE 8000

CMD ["uvicorn", "api.postgres_web:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
