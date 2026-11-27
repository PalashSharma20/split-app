# Split App — Codebase Reference

A personal web app for two users to import AMEX transactions through Plaid and split expenses in a shared ledger. It learns split preferences per merchant over time.

---

## Project Structure

```
split-app/
├── backend/               # FastAPI backend (deployed to Fly.io)
├── frontend/              # React + Vite frontend (deployed to Netlify)
├── .github/workflows/     # CI/CD (auto-deploys backend on push to main)
└── netlify.toml           # Netlify frontend build config
```

---

## Tech Stack

### Backend
- **FastAPI** 0.129.0 with Uvicorn
- **SQLAlchemy** 2.0 ORM + **Alembic** migrations
- **SQLite** (Postgres-ready schema)
- **Authlib** for Google OAuth
- **itsdangerous** session cookies (HttpOnly, 7-day expiry)
- **requests** for the Plaid API

### Frontend
- **React** 19 + **Vite**
- **Mantine** 9 (responsive UI components)
- **TanStack Query** 5 (server state and mutations)
- **React Router** 7
- **Axios** (withCredentials for cookie auth)
- **TypeScript**

---

## Key Files

### Backend
| Path | Purpose |
|------|---------|
| `backend/app/main.py` | App init, CORS, session middleware |
| `backend/app/config.py` | Settings from env vars |
| `backend/app/models.py` | SQLAlchemy models |
| `backend/app/schemas.py` | Pydantic schemas |
| `backend/app/database.py` | DB engine + session factory |
| `backend/app/auth.py` | Session token sign/verify |
| `backend/app/routes/auth_routes.py` | `/auth/*` endpoints |
| `backend/app/routes/transaction_routes.py` | `/transactions/*` endpoints |
| `backend/app/services/expenses.py` | Shared single/batch expense confirmation logic |
| `backend/app/utils/normalization.py` | AMEX description → merchant keys |
| `backend/app/utils/suggestion.py` | Recency-weighted split suggestion |
| `backend/app/utils/calculations.py` | Split amount math |
| `backend/app/routes/plaid_routes.py` | AMEX connection, cardholder assignment, and sync |
| `backend/alembic/versions/0001_initial_schema.py` | DB schema |
| `backend/alembic/versions/0002_seed_users.py` | Seeds 2 users from env vars |

### Frontend
| Path | Purpose |
|------|---------|
| `frontend/src/App.tsx` | Root routing |
| `frontend/src/context/AuthContext.tsx` | Auth state (React Context) |
| `frontend/src/components/ProtectedRoute.tsx` | Auth guard |
| `frontend/src/components/AppShell.tsx` | Nav + layout |
| `frontend/src/pages/LoginPage.tsx` | Google OAuth entry |
| `frontend/src/pages/DashboardPage.tsx` | Overview, balances, and quick actions |
| `frontend/src/pages/ReviewPage.tsx` | Import and atomically save pending expenses |
| `frontend/src/pages/ActivityPage.tsx` | Saved transaction history and editing |
| `frontend/src/pages/MorePage.tsx` | Recurring expenses and account settings |
| `frontend/src/api/client.ts` | Axios base client |
| `frontend/src/api/auth.ts` | Auth API calls |
| `frontend/src/api/transactions.ts` | Transaction API calls |
| `frontend/src/types.ts` | Shared TypeScript types |
| `frontend/src/utils/calculations.ts` | Split calculation helpers |

---

## Database Schema

### `users`
- `id`, `email` (unique), `splitwise_user_id`, `amex_account_number`, `created_at`
- Only 2 rows. Seeded by Alembic migration from env vars.

### `transactions`
- `id`, `amex_reference` (unique), `date`, `description_raw`, `description_normalized`
- `merchant_key`, `sub_merchant_key` (nullable)
- `amount` (decimal 10,2), `category`
- `card_member` (name on card), `account_number` (e.g. `-XXXXX`, used to identify payer)
- `uploaded_by` (fk users), `synced` (bool), `splitwise_expense_id`, `created_at`

### `split_history`
- `id`, `transaction_id` (fk), `merchant_key`, `sub_merchant_key`
- `split_type` (enum), `percent_you`, `exact_you`, `split_for_user_id` (fk users), `created_at`
- `split_for_user_id` records whose perspective the `*_you` fields use, so either user can view the same ledger correctly.
- Confirmed expense splits write a row here automatically.

---

## Split Types

```python
equal         # 50/50
full_you      # You owe all
full_other    # Other person owes all
percent       # You owe total * (percent_you / 100)
exact         # You owe exact_you
personal      # Record in history without splitting
already_added # Legacy marker that skips ledger and history
```

---

## Split Suggestion Algorithm

1. Query `split_history` by priority, stopping at first non-empty result:
   - merchant + sub_merchant + amount_bucket
   - merchant + sub_merchant
   - merchant + amount_bucket
   - merchant only
   - default `equal`
2. Score rows with exponential decay: `weight = exp(-0.3 * rank)` (rank 0 = most recent)
3. Sum weights per split_type; highest wins
4. `confidence = winning_score / total_score`

## Amount Buckets

Transactions are bucketed by amount for more precise suggestions (e.g. a $12 Amazon charge vs a $150 Amazon charge may have different split patterns):

| Bucket | Range |
|--------|-------|
| `xs` | < $20 |
| `sm` | $20 – $75 |
| `md` | $75 – $250 |
| `lg` | $250+ |

Defined in `backend/app/utils/normalization.py → amount_to_bucket()`. Stored in `split_history.amount_bucket`. Migration 0006 backfills existing rules automatically from the linked transaction amount.

---

## API Endpoints

### Auth (`/auth`)
- `GET /auth/login` — Redirect to Google OAuth (accepts `?next=` for localhost redirect)
- `GET /auth/callback` — OAuth callback; redirects to `/finalize?token=...`
- `GET /auth/finalize` — Exchange short-lived token for `auth_session` cookie
- `POST /auth/logout` — Clear session cookie
- `GET /auth/me` — Returns current user or 401

### Transactions (`/transactions`)
- `GET /transactions/` — List unsynced transactions with split suggestions
- `GET /transactions/history` — Synced transactions (paginated, 25/page)
- `GET /transactions/last-date` — Date of most recent imported AMEX transaction
- `POST /transactions/{id}/confirm` — Save one reviewed split to the local ledger
- `POST /transactions/batch-confirm` — Atomically confirm a reviewed group of expenses
- `DELETE /transactions/pending` — Delete all unsynced transactions

### Plaid (`/plaid`)
- `GET /plaid/status` — Connection and cardholder assignments
- `POST /plaid/link-token` and `POST /plaid/exchange` — Connect an AMEX account
- `POST /plaid/cardholders/discover` and `PATCH /plaid/cardholders/{id}/payer` — Discover and assign cardholders
- `POST /plaid/sync` — Import posted transactions using the saved cursor

---

## Environment Variables

### Backend (`.env` or Fly.io secrets)
```
DATABASE_URL=sqlite:///./app.db
SECRET_KEY=<session signing key>
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=
FRONTEND_URL=https://<netlify-url>
USER_1_EMAIL=
USER_1_NAME=
USER_1_AMEX_ACCOUNT=-XXXXX
USER_2_EMAIL=
USER_2_NAME=
USER_2_AMEX_ACCOUNT=-YYYYY
PLAID_CLIENT_ID=
PLAID_SECRET=
PLAID_ENV=sandbox
PLAID_REDIRECT_URI=
PLAID_WEBHOOK_URL=
HISTORY_WINDOW=10       # optional, default 10
DECAY_LAMBDA=0.3        # optional, default 0.3
```

### Frontend
```
VITE_API_BASE_URL=           # empty — all API calls use relative paths, proxied to fly.dev
VITE_API_DIRECT_URL=https://split-app-api.fly.dev  # OAuth origin and Vite proxy target
```

---

## Proxy Architecture

All API calls (`/auth/*`, `/transactions/*`, `/plaid/*`) are proxied through the same origin as the
frontend so that auth cookies are first-party (avoids cross-site cookie blocks).

| Environment | Proxy | Config |
|-------------|-------|--------|
| Dev (Vite) | Fly by default, or the backend set in `VITE_API_DIRECT_URL` | `vite.config.ts` |
| Prod (Netlify) | `https://split-app-api.fly.dev` | `netlify.toml` |

The OAuth login redirect (`window.location.href`) goes directly to fly.dev via
`VITE_API_DIRECT_URL` because OAuth callbacks must hit fly.dev's real hostname.

---

## Merchant Normalization

Raw AMEX descriptions are normalized:
1. Lowercase, strip numbers and special chars, collapse whitespace
2. Platform-specific rules extract `merchant_key` and `sub_merchant_key`:
   - `GRUBHUB*JOES PIZZA 239182` → merchant=`grubhub`, sub=`joes`
   - Handles AplPay, TST, SQ, PayPal, Doordash prefixes
3. `sub_merchant_key` is null when not extractable

---

## Payer Detection

Plaid cardholder labels are matched using the configured name and AMEX card
suffix. Review prompts for ambiguous assignments. Existing CSV entries use
the stored AMEX account number to identify who paid.

---

## Deployment

### Backend → Fly.io
- Region: `lax`, 1 shared CPU, 256 MB RAM
- Container starts with: `alembic upgrade head && uvicorn app.main:app ...`
- Auto-deployed via GitHub Actions on push to `main` (changes under `backend/`)

### Frontend → Netlify
- Builds from `frontend/`, publishes `dist/`
- SPA routing: all paths → `index.html`
- Auto-deployed by Netlify on push to `main`

---

## Local Dev

See [README.md](README.md#local-development) for the local backend, Vite, and Plaid Sandbox setup.
