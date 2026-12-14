# ---------------------------------------------------------------------------
# GeneRx AI — production image
# Python 3.11 (the project also runs on 3.12/3.13; see requirements.txt).
# ---------------------------------------------------------------------------
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DJANGO_SETTINGS_MODULE=config.settings

WORKDIR /app

# System packages: build tools for scientific wheels + libpq for Postgres.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libpq-dev curl \
    && rm -rf /var/lib/apt/lists/*

# Core runtime dependencies (Django, DRF, scikit-learn, reportlab, whitenoise,
# gunicorn, psycopg on Linux).
COPY requirements.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt

# Optional job-queue dependencies. The application also runs without them
# (training executes synchronously), so their absence is not fatal.
RUN pip install "celery>=5.3" "redis>=5.0"

# Project source.
COPY . .

# Collect static assets for WhiteNoise.
RUN python manage.py collectstatic --noinput

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/healthz/ || exit 1

# Default process: the WSGI server. Override with the celery command for a worker.
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "120"]
