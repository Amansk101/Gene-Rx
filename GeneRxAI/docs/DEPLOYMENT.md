# Deployment

GeneRx AI runs on SQLite for local development and PostgreSQL + Redis + Celery in production.
Configuration is entirely environment-driven (see `.env.example`); settings are read in
`config/settings.py` via `config/env.py`.

---

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | insecure dev value | **Required in production** |
| `DJANGO_DEBUG` | `True` | Set to `False` in production |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost` | Comma-separated host allow-list |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | localhost | Comma-separated trusted origins |
| `DATABASE_ENGINE` | `sqlite` | `sqlite` or `postgres` |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_HOST` / `POSTGRES_PORT` | `generx` / `generx` / `generx` / `127.0.0.1` / `5432` | Postgres connection |
| `CELERY_BROKER_URL` | `redis://127.0.0.1:6379/0` | Celery broker |
| `CELERY_RESULT_BACKEND` | `redis://127.0.0.1:6379/1` | Celery result backend |
| `CELERY_TASK_ALWAYS_EAGER` | `True` | `True` runs jobs in-process (no worker needed) |
| `ML_ARTIFACT_DIR` | `ml/models/artifacts` | Where trained pipelines are stored |
| `ML_MAX_SYNC_TRAINING_SECONDS` | `900` | Cap for synchronous training |
| `OPENFDA_API_KEY` / `NCBI_API_KEY` | empty | Optional; raise provider rate limits |
| `LLM_PROVIDER` | `none` | `gemini` / `openai` / `azure_openai` / `ollama` / `none` |
| `LLM_API_KEY` / `LLM_MODEL` / `LLM_BASE_URL` / `LLM_TIMEOUT_SECONDS` | empty / `gemini-3.5-flash-lite` / Gemini OpenAI-compatible URL / `60` | LLM connection (any OpenAI-compatible endpoint works) |
| `SESSION_COOKIE_AGE`, `MAX_UPLOAD_SIZE_MB`, `RATE_LIMIT_REQUESTS_PER_MINUTE` | 43200 / 20 / 120 | Security & limits |

When `DJANGO_DEBUG=False` the settings automatically enable secure/HttpOnly cookies, HSTS,
SSL redirect and `X-Forwarded-Proto` handling.

---

## Option A — local development (SQLite)

```bash
python -m venv .venv && source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env

python manage.py migrate
python manage.py register_sources
python manage.py createsuperuser
python manage.py runserver
```

Celery is optional locally: with `CELERY_TASK_ALWAYS_EAGER=True` (the default) training and
analysis jobs execute in-process.

---

## Option B — Docker Compose (PostgreSQL + Redis + worker)

```bash
cp .env.example .env          # set DJANGO_SECRET_KEY and DJANGO_DEBUG=False
docker compose up --build

# one-off provisioning
docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py register_sources
docker compose exec web python manage.py import_biomedical_data --source all

# train the models (registers versioned artifacts)
docker compose exec web python -m ml.training.train_drug_repurposing
docker compose exec web python -m ml.training.train_drug_response
docker compose exec web python -m ml.training.train_adverse_reaction
docker compose exec web python -m ml.training.train_interaction_model
```

Services: `web` (gunicorn + WhiteNoise on port 8000), `db` (PostgreSQL 16), `redis`, `worker`
(Celery). Named volumes persist Postgres data, trained artifacts and uploaded media.

---

## Static & media

- **Static** is served by WhiteNoise. Run `python manage.py collectstatic --noinput` during
  build/deploy (the image already does this).
- **Media** (uploaded genetic profiles, reports) lives under `MEDIA_ROOT`; in production mount it
  on persistent storage or an object store and serve it from the reverse proxy.

---

## Health, logs & operations

- Readiness probe: `GET /healthz/` → `{"status":"ok","database":"up","llm_provider":"..."}`
  (returns `503` when the database is unreachable).
- Logs: rotating file at `logs/generx.log` (5 MB × 3) plus console; loggers `django.request`
  and `generx`.
- Audit trail: `apps.administration` records user actions (`AuditLog`) and supports data-retention
  policies (`DataRetentionPolicy`); a `RateLimitMiddleware` enforces
  `RATE_LIMIT_REQUESTS_PER_MINUTE`.

---

## Production checklist

- [ ] `DJANGO_SECRET_KEY` set to a long random value; `.env` never committed.
- [ ] `DJANGO_DEBUG=False`.
- [ ] `DJANGO_ALLOWED_HOSTS` and `DJANGO_CSRF_TRUSTED_ORIGINS` set to the real domain(s).
- [ ] `DATABASE_ENGINE=postgres` with a strong password; automatic backups configured.
- [ ] `collectstatic` run; reverse proxy terminating TLS and forwarding `X-Forwarded-Proto`.
- [ ] Redis reachable and a `worker` process running (or `CELERY_TASK_ALWAYS_EAGER=True`).
- [ ] `ML_ARTIFACT_DIR` on persistent storage so trained models survive restarts.
- [ ] Health probe wired to the platform's readiness check.

---

## Tests

```bash
python manage.py test tests
```

The suite is offline and creates its own test database, so it is safe to run in CI before deploy.
