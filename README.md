# Split App

A personal web app for two users to review AMEX transactions, add shared expenses, and see the current settle-up amount. Learns split preferences per merchant over time.

## How it works

1. Connect AMEX through Plaid, assign each cardholder, and sync transactions from Review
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
