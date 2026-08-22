FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src:/app

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY loadgen ./loadgen
COPY fake_provider ./fake_provider

RUN python -m pip install --no-cache-dir . \
    && groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --no-create-home appuser \
    && mkdir -p /data \
    && chown appuser:appuser /data

USER appuser

EXPOSE 8080

CMD ["uvicorn", "sloshield.main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
