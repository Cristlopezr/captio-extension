FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim

COPY --from=denoland/deno:bin /deno /usr/local/bin/deno

ENV PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:${PATH}" \
    LD_LIBRARY_PATH="/opt/venv/lib/python3.11/site-packages/nvidia/cublas/lib:/opt/venv/lib/python3.11/site-packages/nvidia/cudnn/lib"

WORKDIR /app

COPY .python-version pyproject.toml uv.lock ./

RUN uv sync --frozen --no-dev --no-install-project --no-cache \
    && uv pip install --no-cache --python /opt/venv/bin/python nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"

COPY . .

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
