from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.config import settings
from app.routes import apple_card_routes, transaction_routes, auth_routes, plaid_routes

_is_prod = settings.FRONTEND_URL.startswith("https://")

if _is_prod and settings.SECRET_KEY == "dev-secret-change-me":
    raise RuntimeError("SECRET_KEY must be set to a secure value in production")

app = FastAPI(title="Split App")

# Only allow localhost origins in dev; in prod only the deployed frontend URL is needed.
_origins: set[str] = set()
if not _is_prod:
    _origins.update({"http://localhost:5173", "http://localhost:3000"})
if settings.FRONTEND_URL:
    _origins.add(settings.FRONTEND_URL)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(_origins),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"],
)

app.add_middleware(
    SessionMiddleware,
    secret_key=settings.SECRET_KEY,
)

app.include_router(auth_routes.router, prefix="/auth", tags=["auth"])
app.include_router(apple_card_routes.router, prefix="/transactions/apple-card", tags=["apple-card"])
app.include_router(transaction_routes.router, prefix="/transactions", tags=["transactions"])
app.include_router(plaid_routes.router, prefix="/plaid", tags=["plaid"])
