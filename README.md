# Split App

A personal web app for two users to review AMEX transactions, add shared expenses, and see the current settle-up amount. Learns split preferences per merchant over time.

## How it works

1. Add banks under **Review → Plaid connections**. AMEX uses its shared cardholder mapping. Owners set up their other cards, and either person can sync them for review. Apple Card statements have a separate CSV import.
2. Review each transaction — the app suggests a split based on past history
3. Save splits to the app's local shared-expense ledger
4. Add cash or other non-AMEX expenses directly, then settle the displayed net amount
5. The app remembers your choices and improves suggestions over time

## Tech stack

- **Backend** — FastAPI + SQLAlchemy + SQLite (Postgres in prod), deployed to Fly.io
- **Frontend** — React 19 + TypeScript + Mantine + TanStack Query, deployed to Netlify
- **Auth** — Google OAuth with signed session cookies

## Local development

### Backend

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in your secrets
alembic upgrade head
uvicorn app.main:app --reload
```

Runs at `http://localhost:8000`.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Runs at `http://localhost:5173`. Vite proxies to the deployed API by default.
To test against the local backend with Plaid Sandbox, run:

```bash
VITE_API_DIRECT_URL=http://localhost:8000 npm run dev
```

For this setup, register `http://localhost:8000/auth/callback` with Google OAuth
and `http://localhost:5173/review` as the Plaid Sandbox redirect URI.

### Isolated testing

Run from the repository root after installing both sets of dependencies:

```bash
bash scripts/local-test.sh                       # Fresh SQLite database and Plaid Sandbox
bash scripts/local-test.sh --fly-snapshot        # Copy the real ledger, without Plaid connections
bash scripts/local-test.sh --live-plaid          # Copy the ledger and fetch from existing live connections
```

The Fly modes require an authenticated `fly` CLI. Each invocation creates a private,
temporary SQLite database and points both apps at it. Fly snapshots are read-only.
For live fetching, set the production `PLAID_CLIENT_ID`, `PLAID_SECRET`, and
`PLAID_ENV=production` in `backend/.env`. The script re-encrypts copied access
tokens with a fresh local key. Sync saves changes and cursors only in SQLite;
linking and reconnecting are disabled. Keep the temporary database private.
For sign-in, the Google OAuth client must allow `http://localhost:8000/auth/callback`.

## Environment variables

Copy `backend/.env.example` and fill in:

| Variable | Description |
|---|---|
| `SECRET_KEY` | Session signing key (any random string) |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Google OAuth app credentials |
| `USER_1_EMAIL` / `USER_2_EMAIL` | Email addresses of the two users |
| `USER_1_AMEX_ACCOUNT` / `USER_2_AMEX_ACCOUNT` | Last 5 digits of each AMEX account (e.g. `-12345`) |
| `PLAID_CLIENT_ID` / `PLAID_SECRET` | Server-side Plaid credentials |
| `PLAID_ENV` | `sandbox` locally; `production` for real AMEX accounts |
| `PLAID_REDIRECT_URI` | Exact registered frontend OAuth return URL, e.g. `https://example.netlify.app/review` |
| `PLAID_WEBHOOK_URL` | Backend webhook URL, e.g. `https://split-app-api.fly.dev/plaid/webhook` |

Plaid access tokens are encrypted before storage using a key derived from `SECRET_KEY`.
Do not rotate `SECRET_KEY` without reconnecting stored Plaid Items.

## Deployment

- **Backend** auto-deploys to Fly.io on push to `main` (only when `backend/` files change)
- **Frontend** auto-deploys to Netlify on push to `main`
