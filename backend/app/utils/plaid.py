"""Small Plaid REST client and encrypted access-token storage helpers."""
import base64
import hashlib

import requests
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from app.config import settings


def configured() -> bool:
    return bool(settings.PLAID_CLIENT_ID and settings.PLAID_SECRET)


def _base_url() -> str:
    if settings.PLAID_ENV not in {"sandbox", "development", "production"}:
        raise RuntimeError("PLAID_ENV must be sandbox, development, or production")
    return f"https://{settings.PLAID_ENV}.plaid.com"


def plaid_post(path: str, payload: dict) -> dict:
    if not configured():
        raise HTTPException(status_code=503, detail="Plaid is not configured")
    if settings.PLAID_FETCH_ONLY and path not in {"/transactions/sync", "/transactions/get"}:
        raise HTTPException(status_code=403, detail="This local test only fetches transactions from existing Plaid connections.")
    body = {"client_id": settings.PLAID_CLIENT_ID, "secret": settings.PLAID_SECRET, **payload}
    try:
        response = requests.post(f"{_base_url()}{path}", json=body, timeout=45)
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail="Could not reach Plaid") from exc
    if response.status_code >= 400:
        try:
            error = response.json()
            message = error.get("error_message") or error.get("display_message") or "Plaid request failed"
            code = error.get("error_code")
        except ValueError:
            message, code = "Plaid request failed", None
        raise HTTPException(status_code=502, detail=f"{message}{f' ({code})' if code else ''}")
    return response.json()


def _fernet() -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(settings.SECRET_KEY.encode()).digest())
    return Fernet(key)


def encrypt_access_token(token: str) -> str:
    return _fernet().encrypt(token.encode()).decode()


def decrypt_access_token(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise HTTPException(status_code=500, detail="Stored Plaid connection could not be decrypted") from exc
