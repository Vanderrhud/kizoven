# Kizoven

A creator and content workspace focused on making content creation more affordable and accessible.

## Stack

- Frontend: Next.js, React, TypeScript, Tailwind CSS
- Backend: Python, FastAPI, Pydantic
- Database: PostgreSQL
- External integrations: Deepgram, Gemini, E2B, Cloudflare R2

> The complete list is available in the dependency files. Technology decisions are documented in [DECISIONS.md](docs/static/DECISIONS.md).

## Getting Started

### 1. Prerequisites

- Python 3.10 or later and pip
- Node.js 22.18.0 or later and npm for `npm run check` (`cspell`)
- PostgreSQL
- FFmpeg and FFprobe for local media processing
- Vale CLI for frontend prose checks

### 2. Installation

Install dependencies from each component's directory.

**API (`kizoven-api/`):**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

**App (`kizoven-app/`) and Web (`kizoven-web/`):**

```bash
npm ci
```

### 3. Configuration

Use the `.env.example` file provided in each component.

**API — `kizoven-api/.env`**

| Purpose | Environment variables |
| --- | --- |
| Database | `DATABASE_URL` |
| API configuration | `APP_HOST`, `APP_PORT`, `CORS_ALLOW_ORIGINS` |
| Authentication & Google OAuth | `AUTH_SESSION_TTL_DAYS`, `AUTH_COOKIE_NAME`, `AUTH_HINT_COOKIE_NAME`, `AUTH_COOKIE_DOMAIN`, `AUTH_COOKIE_SECURE`, `AUTH_COOKIE_SAMESITE`, `AUTH_APP_BASE_URL`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_OAUTH_REDIRECT_URI` |
| Credit rates | `CREDIT_ANALYSIS_PER_MINUTE`, `CREDIT_RENDER_720P`, `CREDIT_RENDER_1080P` (positive integers) |
| Backend selection | `COMPUTE_BACKEND`, `STORAGE_BACKEND` |
| Transcription | `DEEPGRAM_API_KEY` |
| Clip curation | `GEMINI_API_KEY` |
| E2B compute | `E2B_API_KEY`, `E2B_TEMPLATE_ID` |
| Cloudflare R2 storage | `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET_NAME` |

For local development without remote compute or object storage, select `local` for both `COMPUTE_BACKEND` and `STORAGE_BACKEND`. Deepgram and Gemini credentials are still required for the normal video processing pipeline.

E2B and R2 configuration is required only when their respective adapters are selected.

New accounts start with zero credits. An operator funds an account from `kizoven-api/` with `python -m app.platform.billing.grant --email <email> --credits <amount> --reason "<reason>"`.

Google OAuth login is enabled automatically when both `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are set. For cookie-authenticated local development across ports, keep the frontend and API on the same hostname (such as `localhost` or `10.7.0.1`) and list exact frontend origins in `CORS_ALLOW_ORIGINS` rather than `*`.

**App — `kizoven-app/.env.local`**

- `NEXT_PUBLIC_API_URL`
- `NEXT_PUBLIC_APP_URL`
- `NEXT_PUBLIC_WEB_URL`

**Web — `kizoven-web/.env.local`**

- `NEXT_PUBLIC_WEB_URL`
- `NEXT_PUBLIC_APP_URL`

Refer to the component configuration files for additional settings. Never commit credentials.

### 4. Run

Ensure PostgreSQL is available and the configured database exists. Run each component from its respective directory. For `kizoven-api/`, run Python commands with the virtual environment active (or via `.venv/bin/python`).

| Component | Command | Default port |
| --- | --- | --- |
| API | `python -m uvicorn app.main:app --reload` | 8000 |
| App | `npm run dev` | 3011 |
| Web | `npm run dev` | 3012 |

The API runs the queue worker by default. For a split deployment, start the API with
`EMBEDDED_WORKER=false` and run `python -m app.worker` from `kizoven-api/` with the same
PostgreSQL and storage settings. For local storage, use the same jobs directory in both
processes. Use `python -m app.worker --once` to run recovery, dispatch one pass, and wait
for the dispatched jobs to finish.

Run `npm run build` from each of `kizoven-app/` and `kizoven-web/` to create its production build.

## Testing

**Backend tests (`kizoven-api/`):**

Create a disposable local PostgreSQL database named `autoclipper_test`. Set the shell variable `TEST_DSN` to its DSN, matching the `TEST_POSTGRES_URL` connection settings in the test files. Tests use those fixture constants directly. `DATABASE_URL` points the app initialized at import time at the same test database.

Run with the API virtual environment active and leave `PROBE_TIMEOUT_SEC` unset in the test environment and API `.env` so the default-value test sees the built-in setting.

```bash
DATABASE_URL="${TEST_DSN:?Set TEST_DSN to the local autoclipper_test DSN}" \
  STORAGE_BACKEND=local COMPUTE_BACKEND=local python -m pytest
```

The local test run requires no R2 or E2B credentials. Tests can clear database tables, so use the disposable database only.

During iterative changes, run only the affected test file(s) for fast feedback; run the full test suite before completing a wave or merging.

**Frontend unit tests**

Run the TypeScript `node:test` suites through `tsx` using `npx`.

```bash
# From kizoven-app/
npx --yes tsx --test src/lib/__tests__/*.test.ts src/components/clipper/__tests__/*.test.ts

# From kizoven-web/
npx --yes tsx --test src/lib/__tests__/*.test.ts
```

**Frontend quality checks (`kizoven-app/` and `kizoven-web/`):**

```bash
npm run check
```

## Project Structure

- `kizoven-web/`: Public website and product discovery.
- `kizoven-app/`: Creator and content workspace.
- `kizoven-api/`: Backend API and video processing engine.

## Documentation

- [Documentation Guide](docs/living/GUIDE.md)
- [Product](docs/living/PRODUCT.md)
- [Architecture](docs/living/ARCHITECTURE.md)
- [Decisions](docs/static/DECISIONS.md)
- [Agent Instructions](AGENTS.md)
