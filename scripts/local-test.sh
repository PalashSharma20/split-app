#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
  "") mode=fresh ;;
  --fly-snapshot) mode=snapshot ;;
  --live-plaid) mode=live ;;
  *) echo "Usage: bash scripts/local-test.sh [--fly-snapshot | --live-plaid]" >&2; exit 2 ;;
esac
if [[ $# -gt 1 ]]; then exit 2; fi

root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
backend="$root/backend"
frontend="$root/frontend"
py="$backend/.venv/bin/python"
if [[ ! -x "$py" || ! -x "$frontend/node_modules/.bin/vite" ]]; then
  echo "Install the backend and frontend dependencies first (see README.md)." >&2
  exit 1
fi
cd "$backend"
if [[ "$mode" == live ]]; then
  "$py" -c 'from app.config import settings; import sys; sys.exit(0 if settings.PLAID_ENV == "production" and settings.PLAID_CLIENT_ID and settings.PLAID_SECRET else "Set production Plaid credentials and PLAID_ENV=production in backend/.env first.")'
fi
"$py" -c 'import socket
for port in (8000, 5173):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            raise SystemExit(f"Port {port} is in use. Stop that server before launching the isolated app.")
'

umask 077
test_dir="$(mktemp -d)"
export DATABASE_URL="sqlite:///$test_dir/split-test.db"
export SECRET_KEY="$("$py" -c 'import secrets; print(secrets.token_hex(32))')"
export FRONTEND_URL=http://localhost:5173
export PLAID_REDIRECT_URI=http://localhost:5173/review
export PLAID_WEBHOOK_URL=
export PLAID_ENV=sandbox
export PLAID_FETCH_ONLY=0
if [[ "$mode" == live ]]; then
  export PLAID_ENV=production PLAID_FETCH_ONLY=1
fi

if [[ "$mode" == fresh ]]; then
  "$py" -m alembic upgrade head
else
  USER_1_EMAIL= USER_2_EMAIL= "$py" -m alembic upgrade head
  payload="$("$py" -c 'import base64; from pathlib import Path; print(base64.b64encode(Path("devtools/ledger_snapshot.py").read_bytes()).decode())')"
  remote_command="python -c 'import base64;exec(base64.b64decode(\"$payload\"))' export"
  if [[ "$mode" == live ]]; then
    fly ssh console -q -a split-app-api -C "$remote_command --local-key $SECRET_KEY" \
      | "$py" -m devtools.ledger_snapshot restore --live-plaid
  else
    fly ssh console -q -a split-app-api -C "$remote_command" | "$py" -m devtools.ledger_snapshot restore
  fi
fi

"$py" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --no-access-log &
backend_pid=$!
trap 'kill "$backend_pid" 2>/dev/null || true' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
printf 'Local database: %s\nPlaid mode: %s\n' "$test_dir/split-test.db" "$PLAID_ENV"
cd "$frontend"
VITE_API_BASE_URL= VITE_API_DIRECT_URL=http://localhost:8000 ./node_modules/.bin/vite --host 127.0.0.1 --strictPort
