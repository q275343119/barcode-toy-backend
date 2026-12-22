FROM python:3.11-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.26 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml ./
ARG UV_DEFAULT_INDEX=https://pypi.org/simple/
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && uv sync --no-dev \
    && useradd --system --uid 10001 appuser \
    && install -d -o 10001 -g 10001 /app/data
COPY app app
COPY alembic alembic
COPY alembic.ini .
COPY static_audio static_audio
ENV PATH="/app/.venv/bin:$PATH" APP_ENV=production PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--workers", "1", "--no-access-log"]
