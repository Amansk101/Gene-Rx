#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# GeneRx AI — Render build script
#
# Runs from the project root (GeneRxAI/) on every deploy:
#   1. install the Python dependencies
#   2. collect static assets for WhiteNoise
#   3. apply database migrations
#   4. register the external biomedical data sources
# ---------------------------------------------------------------------------
set -o errexit

pip install --upgrade pip
pip install -r requirements.txt

python manage.py collectstatic --noinput
python manage.py migrate --noinput
python manage.py register_sources || true
