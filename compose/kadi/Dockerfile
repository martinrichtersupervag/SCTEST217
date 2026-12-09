FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive \
    KADI_CONFIG_FILE=/opt/kadi/config/kadi.py

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    git \
    libpq-dev \
    libmagic1 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir psycopg2-binary==2.9.10 && \
    pip install --no-cache-dir kadi gunicorn

WORKDIR /opt/kadi

RUN mkdir -p /opt/kadi/storage/uploads /opt/kadi/storage/data /opt/kadi/config

EXPOSE 5000

CMD ["gunicorn", "-w", "2", "-b", "0.0.0.0:5000", "--timeout", "300", "kadi.app:create_app()"]
