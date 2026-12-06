# Deployment Runbook (Production)

Target: any PaaS (Render/Railway/Fly) with **PostgreSQL**, or a VPS via the included `Dockerfile`.
The app refuses to boot in production with a weak config — `app/core/config.py` validates every requirement below at startup.

## 1. Required environment

| Variable | Production value |
| --- | --- |
| `APP_ENV` | `production` |
| `APP_DEBUG` | `false` |
| `SECRET_KEY` | 32+ random chars (`python -c "import secrets;print(secrets.token_urlsafe(48))"`) |
| `MFA_ENCRYPTION_KEY` | separate random 32+ chars (keeps admin TOTP safe from SECRET_KEY rotation) |
| `DATABASE_URL` | `postgresql+psycopg://user:pass@host:5432/dbname` (Supabase pooler URIs work as-is) |
| `PUBLIC_BASE_URL` | `https://yourdomain.com` (HTTPS enforced by validator) |
| `ALLOWED_HOSTS` | `yourdomain.com` (+ any proxy host) |
| `SESSION_HTTPS_ONLY` | `true` |
| `TRUST_PROXY_HEADERS` | `true` only when behind your own reverse proxy (right-most X-Forwarded-For hop is used) |
| `SMTP_*` | Brevo or equivalent; blank disables email sending (outbox keeps retrying) |
| `SMS_OTP_ENDPOINT` | HTTPS endpoint that delivers the OTP JSON payload |
| `MEDIA_DIR` | path on a **persistent volume** (product images + private lab PDFs) |
| `LOCAL_DEMO_MODE` | must be absent/false (validator rejects it in production) |

## 2. First deployment

```bash
# 1) apply schema
python -m alembic upgrade head

# 2) create the first administrator (no admin is auto-created in production)
python scripts/create_admin.py --email admin@example.com --password 'a-strong-password'

# 3) start the web process
python -m uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 2 --proxy-headers
```

On Render/Railway the `Procfile` handles this: `release:` migrates + prunes, `web:` serves.
Docker: mount a volume on `/data/media`, set env vars, then exec step 1 and 2 once inside the container.

## 3. Background jobs — run the worker (recommended) or cron

Email delivery, stale-hold cleanup and retention pruning are decoupled from the
web process. Two supported styles:

**Option A (recommended): dedicated worker process**

```bash
python scripts/worker.py
```

On Render/Railway the `Procfile` already defines the `worker` process; on
Docker use `docker compose` (web + worker services included) or run a second
container with `python scripts/worker.py`. Intervals:

| Env var | Default | Job |
| --- | --- | --- |
| `WORKER_EMAIL_INTERVAL_SECONDS` | 60 | Deliver pending outbox emails |
| `WORKER_HOUSEKEEPING_INTERVAL_SECONDS` | 3600 | Auto-cancel unverified UPI holds (>48h) + prune sessions/login attempts |

**Option B: cron** (if you prefer no long-running process)

```cron
*/5 * * * *  python scripts/send_notifications.py
 hourly      python scripts/cancel_stale_holds.py
 daily       python scripts/prune_expired.py
```

Emails are queued transactionally in the outbox table (`admin > Notifications`) — nothing is lost if the worker/cron is late. The worker survives SMTP outages; failed rows retry with exponential backoff.

## 4. Health checks

- `GET /health/live` — process up.
- `GET /health/ready` — DB reachable **and** migrations current (use this for platform probes).

## 5. Operational notes

- **Backups**: Postgres automated backups + weekly volume snapshot of `MEDIA_DIR` (lab PDFs live there).
- **Scaling**: app is stateless except `MEDIA_DIR`; OTP challenges and sessions live in Postgres, so multiple workers/replicas are safe.
- **Admin hardening**: enable TOTP for every admin (Admin → My account); recovery codes are shown once.
- **Cache busting**: `/static/*` is served with `immutable` caching — bump filenames or deploy under a new release dir when changing CSS/JS.
- **Logs**: unhandled errors are logged with request IDs; wire platform log drain to your alerting.
