# Coinbase WebSocket + REST backfill producer -> Kafka (Redpanda).
# Build from the repository root:
#   docker build -f infra/stream/producer.Dockerfile -t ledgerflow-stream-producer .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml ./
COPY ledgerflow ./ledgerflow

RUN pip install --no-cache-dir ".[stream]" \
    && mkdir -p /app/data/stream \
    && printf '#!/bin/sh\nset -e\nif [ "${1#-}" != "$1" ]; then\n  set -- python -m ledgerflow.stream.producer "$@"\nfi\nexec "$@"\n' > /usr/local/bin/docker-entrypoint.sh \
    && chmod +x /usr/local/bin/docker-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["python", "-m", "ledgerflow.stream.producer"]
