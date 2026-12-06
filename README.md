# Mrittika Organics — Soil Nutrition & Verified Agri-Commerce Platform

A full-stack, multilingual (**English**, **Kannada**, **Telugu**) D2C + B2B commerce platform built with **FastAPI**, **SQLAlchemy**, **Alembic**, **Jinja2**, and vanilla progressive JS/CSS for organic manures, composts, and bio-enriched soil inputs.

Includes live batch-level inventory locking, public laboratory batch-report verification, manual UPI / COD checkout with ReportLab GST PDF receipts, wholesale dealer onboarding, an owner operations console, Day/Night themes, and a responsive website-grounded AI assistant (**Bhoomi Guide**).

---

## Visual Tour

### Storefront Hero (Day Theme)
![Mrittika Organics Storefront Hero](.github/images/storefront-hero.png)

### Quality Laboratory & Indian Testing Facility Showcase
![Mrittika Organics Indian Quality Lab Section](.github/images/indian-lab-showcase.png)

### Night Theme & Website-Only AI Assistant (`Bhoomi Guide`)
| Botanical Night Theme | Responsive AI Assistant Drawer |
| --- | --- |
| ![Night Mode Storefront](.github/images/storefront-night.png) | ![Night Mode AI Assistant](.github/images/night-mode-ai-assistant.png) |

### Product Detail & Mobile Responsive View
| Pack Selector & Live Stock | Mobile Storefront & Dock (`390×844`) |
| --- | --- |
| ![Product Detail Page](.github/images/product-detail.png) | ![Mobile Shop View](.github/images/mobile-shop.png) |

### Multilingual Storefront (`English` · `ಕನ್ನಡ` · `తెలుగు`)
| Kannada (`kn`) with Language Switcher | Telugu (`te`) Localized Storefront |
| --- | --- |
| ![Kannada Storefront](.github/images/lang-kannada.png) | ![Telugu Storefront](.github/images/lang-telugu.png) |

### Owner Admin Console (`/admin/login`)
| Redesigned Split Login | Operations Dashboard |
| --- | --- |
| ![Admin Login Screen](.github/images/admin-login.png) | ![Admin Dashboard Overview](.github/images/admin-dashboard.png) |

---

## Core Capabilities

- **Multilingual Storefront (`en`, `kn`, `te`)**: Localized navigation, copy, crop guides, and dedicated typography (`Playfair Display`, `Plus Jakarta Sans`, `JetBrains Mono`, plus local Kannada & Telugu `@font-face` sets).
- **Crop & Need Discovery**: Product catalogue, pack-size variants, audience filters (`farmers` / `home-garden`), crop suitability guide, and interactive product finder.
- **Batch-Level Lab Verification (`/en/quality/verify`)**: Public lookup by printed batch code showing lab summary, tested FCO parameter tables, SHA-256 checksums, and downloadable PDF lab reports.
- **Retail Cart, Shipping & Checkout**: Pincode shipping estimator, batch inventory holds, Cash on Delivery & manual UPI payment flow, plus PDF order documents / GST tax invoices (`reportlab`).
- **Wholesale B2B Portal (`/en/wholesale/apply`)**: Dealer application workflow, admin review/approval, tier quotes, and business login.
- **Owner Admin Workspace (`/admin/login`)**: Unified backoffice for orders, inventory & batch lots, lab drafts/publishing, wholesale approvals, customer enquiries, CMS pages, site settings, TOTP MFA, audit logs, and background notification workers.
- **Day & Night Palette**: Crisp ivory-parchment Day mode and high-contrast botanical Night mode across storefront and admin pages.
- **Website-Only AI Assistant (`POST /api/ai/chat`)**: Drawer assistant available on every page, grounded strictly in live store settings, published products, lab reports, and policy pages—never fabricating external prices or medical/agronomic claims.

---

## Quick Start (Local Development)

### 1. Create a virtual environment and install dependencies

**Windows (PowerShell):**
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**macOS / Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment variables (optional)
Copy `.env.example` to `.env` if you want to customise database, SMTP, OAuth, or AI API keys:
```powershell
Copy-Item .env.example .env
```

### 3. Run the application
```powershell
python main.py
```

`main.py` automatically creates `.env` (if missing), runs Alembic database migrations, seeds brand defaults and sample catalogue items on first boot, creates a local admin account when none exists, and starts `uvicorn` at:

- **Storefront**: `http://127.0.0.1:8000/`
- **Admin Console**: `http://127.0.0.1:8000/admin/login`
  - **Default Local ID**: `admin`
  - **Default Local Password**: `admin#pass`

> **Security Note:** Change the default password (`FIRST_RUN_ADMIN_PASSWORD` / `scripts/create_admin.py`) and enable TOTP MFA before exposing any instance outside your local machine.

---

## Single-Key Website AI Chatbot (`Bhoomi Guide`)

`Bhoomi Guide` answers customer questions **using only live database data from your website** (products, pack prices, published batch reports, shipping/wholesale info, and brand settings).

To enable live LLM responses, simply set **`AI_API_KEY`** in `.env` (or Render/Docker environment variables) and set `AI_ASSISTANT_ENABLED=true`:

| Provider | Key Prefix | Auto-Detected Base URL & Default Model |
| --- | --- | --- |
| **Groq** | `gsk_...` | `https://api.groq.com/openai/v1` · `llama-3.1-8b-instant` |
| **OpenRouter** | `sk-or-...` | `https://openrouter.ai/api/v1` · `meta-llama/llama-3.1-8b-instruct` |
| **Google Gemini** | `AIza...` | `https://generativelanguage.googleapis.com/v1beta/openai` · `gemini-2.0-flash` |
| **OpenAI** | `sk-...` | `https://api.openai.com/v1` · `gpt-4o-mini` |

- Optional overrides: `AI_BASE_URL` and `AI_MODEL` can be set for any OpenAI-compatible endpoint.
- If `AI_API_KEY` is left blank (or `AI_ASSISTANT_ENABLED` is `false` locally), `/api/ai/chat` seamlessly uses a deterministic on-site catalog/FAQ responder so the chat widget always stays helpful offline without external API charges.

---

## Project Structure

```text
.
├── app/
│   ├── admin/           # Admin dashboard, catalogue/lab/order management, CMS & settings routes
│   ├── ai/              # Provider auto-detection, website-only context builder & chat service
│   ├── auth/            # Admin sessions, TOTP MFA, customer email OTP & Google/Microsoft OAuth
│   ├── catalog/         # Categories, products, pack variants & inventory helpers
│   ├── commerce/        # Cart, order placement, UPI/COD handling & ReportLab GST PDF invoices
│   ├── content/         # Static editorial pages, enquiries & en/kn/te i18n bundles
│   ├── core/            # Pydantic settings, CSRF, rate limiting, logging & security headers
│   ├── database/        # SQLAlchemy engine & session lifecycle
│   ├── lab/             # Batch verification & signed/private lab report PDF storage
│   ├── notifications/   # Background email & webhook queue
│   ├── settings/        # Dynamic brand/theme/feature-flag configuration service
│   ├── shipping/        # Zone rules & pincode serviceability estimator
│   ├── static/          # Modular CSS (site, premium, fieldwork, admin), JS, SVGs, fonts & lab images
│   ├── templates/       # Jinja2 storefront & admin templates
│   ├── wholesale/       # B2B dealer registration, quotes & portal
│   ├── bootstrap.py     # Safe startup migrations & initial seeding
│   ├── main.py          # FastAPI app factory, security middleware & lifespan hooks
│   ├── routes.py        # Public storefront, API, AI chat, cart & checkout routes
│   └── web.py           # Template renderer & public context helpers
├── media_seed/          # Bundled CC0/CC-BY farm & crop showcase WebP photography
├── migrations/          # Alembic schema migration revisions
├── scripts/             # Production CLI tools (admin creation, seeding, worker, backups)
├── main.py              # Zero-friction local runner
├── alembic.ini          # Alembic migration configuration
├── Dockerfile           # Container image definition
├── docker-compose.yml   # App + PostgreSQL local/staging stack
├── render.yaml          # Render Blueprint deployment definition
├── requirements.txt     # Runtime Python dependencies
├── requirements-postgres.txt
├── .env.example         # Environment configuration reference
└── DEPLOY.md            # Production deployment checklist
```

---

## Operational CLI Scripts (`scripts/`)

| Script | Purpose |
| --- | --- |
| `scripts/create_admin.py` | Create or promote an admin user safely in staging/production |
| `scripts/seed_settings.py` | Populate non-empty brand/region settings defaults |
| `scripts/seed_demo.py` | Seed sample products & pack variants for local demos |
| `scripts/seed_lab_reports.py` | Attach sample batch numbers & PDF lab reports (`--pdf <file>`) |
| `scripts/worker.py` | Run background email notification & hold-cleanup tasks |
| `scripts/diagnose.py` | Inspect DB connectivity, schema head, and media configuration |
| `scripts/migrate_sqlite_to_supabase.py` | Migrate data from local SQLite into PostgreSQL/Supabase |
| `scripts/backup_database.sh` / `restore_database.sh` | Database backup & restore helpers |

---

## Production Deployment

Full step-by-step instructions are documented in [`DEPLOY.md`](DEPLOY.md). Summary checklist:

1. Use **PostgreSQL** (`DATABASE_URL` with `postgresql+psycopg://...`, installing `requirements-postgres.txt`).
2. Set `APP_ENV=production`, a 32+ char `SECRET_KEY`, strict `ALLOWED_HOSTS`, `PUBLIC_BASE_URL=https://...`, and `SESSION_HTTPS_ONLY=true`.
3. Configure `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `SUPABASE_STORAGE_BUCKET` for persistent uploaded media/PDF storage.
4. Configure real SMTP credentials (`SMTP_*`), set `AI_API_KEY` + `AI_ASSISTANT_ENABLED=true`, and update business contact/UPI/GSTIN details inside **Admin → Site Settings** before launch.
5. Deploy with Docker (`docker-compose.yml` / `Dockerfile`) or Render (`render.yaml` / `Procfile`).

---

## Media & Attribution

All bundled imagery uses verified **CC0 / Public Domain / Creative Commons (CC BY / CC BY-SA)** licences (including Indian agricultural photography in `media_seed/public/content/` and Indian laboratory photography by **CDC Global India** and **Wikimedia Commons** contributors in `app/static/img/lab/`). Full attributions are displayed on the storefront at `/en/image-credits`.
