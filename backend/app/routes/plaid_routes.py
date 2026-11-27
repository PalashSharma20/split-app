from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.models import PlaidAccount, PlaidItem, SplitHistory, SplitType, Transaction, User
from app.utils.normalization import amount_to_bucket, is_payment_transaction, parse_description
from app.utils.plaid import configured, decrypt_access_token, encrypt_access_token, plaid_post

router = APIRouter()


class ExchangeRequest(BaseModel):
    public_token: str


class PayerRequest(BaseModel):
    payer: str


def _name(user: User) -> str:
    return settings.USER_DISPLAY_NAMES.get(user.email) or user.display_name or user.email.split("@")[0]


def _account_out(account: PlaidAccount, current_user: User) -> dict:
    return {
        "id": account.id,
        "account_id": account.account_id,
        "name": account.name,
        "official_name": account.official_name,
        "mask": account.mask,
        "account_type": account.account_type,
        "subtype": account.subtype,
        "payer": "you" if account.payer_id == current_user.id else "other" if account.payer_id else None,
    }


@router.get("/status")
def plaid_status(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    other = db.query(User).filter(User.id != current_user.id).first()
    items = db.query(PlaidItem).order_by(PlaidItem.id).all()
    accounts = db.query(PlaidAccount).filter_by(active=True).order_by(PlaidAccount.name).all()
    return {
        "configured": configured(),
        "environment": settings.PLAID_ENV,
        "connected": bool(items),
        "institutions": [item.institution_name or "American Express" for item in items],
        "your_name": _name(current_user),
        "other_name": _name(other) if other else "Other person",
        "accounts": [_account_out(account, current_user) for account in accounts],
    }


@router.post("/link-token")
def create_link_token(current_user: User = Depends(get_current_user)):
    payload = {
        "user": {"client_user_id": str(current_user.id)},
        "client_name": "Split",
        "products": ["transactions"],
        "country_codes": ["US"],
        "language": "en",
        "transactions": {"days_requested": 730},
    }
    if settings.PLAID_REDIRECT_URI:
        payload["redirect_uri"] = settings.PLAID_REDIRECT_URI
    if settings.PLAID_WEBHOOK_URL:
        payload["webhook"] = settings.PLAID_WEBHOOK_URL
    response = plaid_post("/link/token/create", payload)
    return {"link_token": response["link_token"]}


@router.post("/exchange")
def exchange_public_token(
    body: ExchangeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    exchanged = plaid_post("/item/public_token/exchange", {"public_token": body.public_token})
    access_token, item_id = exchanged["access_token"], exchanged["item_id"]
    item_data = plaid_post("/item/get", {"access_token": access_token})
    institution_name = "American Express"
    institution_id = item_data.get("item", {}).get("institution_id")
    if institution_id:
        institution = plaid_post("/institutions/get_by_id", {"institution_id": institution_id, "country_codes": ["US"]})
        institution_name = institution.get("institution", {}).get("name") or institution_name
    item = db.query(PlaidItem).filter_by(item_id=item_id).first()
    if item is None:
        item = PlaidItem(connected_by=current_user.id, item_id=item_id)
        db.add(item)
    item.access_token_encrypted = encrypt_access_token(access_token)
    item.institution_name = institution_name
    db.flush()
    accounts_data = plaid_post("/accounts/get", {"access_token": access_token})
    for raw in accounts_data.get("accounts", []):
        account = db.query(PlaidAccount).filter_by(account_id=raw["account_id"]).first()
        if account is None:
            account = PlaidAccount(plaid_item_id=item.id, account_id=raw["account_id"], name=raw["name"])
            db.add(account)
        account.name = raw["name"]
        account.official_name = raw.get("official_name")
        account.mask = raw.get("mask")
        account.account_type = raw.get("type")
        account.subtype = raw.get("subtype")
        account.active = True
    db.commit()
    return plaid_status(db, current_user)


@router.patch("/accounts/{account_id}/payer")
def map_account_payer(
    account_id: str,
    body: PayerRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if body.payer not in {"you", "other"}:
        raise HTTPException(status_code=422, detail="payer must be you or other")
    account = db.query(PlaidAccount).filter_by(account_id=account_id, active=True).first()
    if account is None:
        raise HTTPException(status_code=404, detail="Plaid account not found")
    other = db.query(User).filter(User.id != current_user.id).first()
    if other is None:
        raise HTTPException(status_code=500, detail="Could not find the second user")
    account.payer_id = current_user.id if body.payer == "you" else other.id
    payer = current_user if body.payer == "you" else other
    # Account mapping is the source of truth. Correct previously imported rows
    # too, so a mistaken assignment can be fixed without reimporting.
    for tx in db.query(Transaction).filter_by(plaid_account_id=account.account_id).all():
        tx.payer_id = payer.id
        tx.card_member = _name(payer)
        tx.account_number = payer.amex_account_number
    db.commit()
    return _account_out(account, current_user)


def _upsert_transaction(db: Session, raw: dict, account: PlaidAccount, connected_by: int) -> tuple[str, Transaction | None]:
    if raw.get("pending"):
        return "skipped", None
    transaction_id = raw["transaction_id"]
    existing = db.query(Transaction).filter_by(plaid_transaction_id=transaction_id).first()
    description = raw.get("original_description") or raw.get("merchant_name") or raw.get("name") or "Unknown"
    normalized, merchant, sub = parse_description(description)
    amount = float(raw["amount"])
    payer = db.get(User, account.payer_id)
    if existing is not None:
        if not existing.synced:
            existing.date = datetime.strptime(raw["date"], "%Y-%m-%d").date()
            existing.description_raw = description
            existing.description_normalized = normalized
            existing.merchant_key = merchant or "unknown"
            existing.sub_merchant_key = sub
            existing.amount = str(amount)
            existing.category = (raw.get("personal_finance_category") or {}).get("primary")
        return "updated", existing
    is_payment = is_payment_transaction(description)
    tx = Transaction(
        amex_reference=f"plaid:{transaction_id}",
        plaid_transaction_id=transaction_id,
        plaid_account_id=account.account_id,
        date=datetime.strptime(raw["date"], "%Y-%m-%d").date(),
        description_raw=description,
        description_normalized=normalized,
        merchant_key=merchant or "unknown",
        sub_merchant_key=sub,
        amount=str(amount),
        category=(raw.get("personal_finance_category") or {}).get("primary"),
        card_member=_name(payer),
        account_number=payer.amex_account_number,
        payer_id=payer.id,
        uploaded_by=connected_by,
        synced=is_payment,
        is_custom=False,
    )
    db.add(tx)
    db.flush()
    if is_payment:
        db.add(SplitHistory(
            transaction_id=tx.id,
            merchant_key=tx.merchant_key,
            sub_merchant_key=tx.sub_merchant_key,
            split_type=SplitType.personal,
            split_for_user_id=payer.id,
            amount_bucket=amount_to_bucket(amount),
        ))
    return "inserted", tx


@router.post("/sync")
def sync_transactions(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    accounts = db.query(PlaidAccount).filter_by(active=True).all()
    mapped = {account.account_id: account for account in accounts if account.payer_id}
    credit_accounts = [account for account in accounts if account.account_type == "credit"]
    if not credit_accounts:
        raise HTTPException(status_code=409, detail="Connect an AMEX credit account first")
    unmapped = [account.name for account in credit_accounts if not account.payer_id]
    if unmapped:
        raise HTTPException(status_code=409, detail=f"Choose a card member for: {', '.join(unmapped)}")
    counts = {"inserted": 0, "updated": 0, "removed": 0, "skipped": 0}
    # Existing CSV imports are considered complete through their latest date.
    # On the first Plaid sync, skip older history so the 24-month backfill does
    # not duplicate the ledger. Later syncs use Plaid's cursor exclusively.
    csv_cutoff = db.query(func.max(Transaction.date)).filter(
        Transaction.is_custom == False,
        Transaction.plaid_transaction_id.is_(None),
    ).scalar()
    for item in db.query(PlaidItem).all():
        access_token = decrypt_access_token(item.access_token_encrypted)
        cursor, has_more = item.cursor, True
        initial_sync = cursor is None
        while has_more:
            payload = {"access_token": access_token, "options": {"include_original_description": True}}
            if cursor:
                payload["cursor"] = cursor
            response = plaid_post("/transactions/sync", payload)
            for raw in [*response.get("added", []), *response.get("modified", [])]:
                raw_date = datetime.strptime(raw["date"], "%Y-%m-%d").date()
                if initial_sync and csv_cutoff and raw_date <= csv_cutoff:
                    counts["skipped"] += 1
                    continue
                account = mapped.get(raw.get("account_id"))
                if account is None:
                    counts["skipped"] += 1
                    continue
                action, _ = _upsert_transaction(db, raw, account, item.connected_by)
                counts[action] += 1
            for removed in response.get("removed", []):
                tx = db.query(Transaction).filter_by(plaid_transaction_id=removed["transaction_id"]).first()
                if tx and not tx.synced:
                    db.delete(tx)
                    counts["removed"] += 1
            cursor = response["next_cursor"]
            has_more = response.get("has_more", False)
        item.cursor = cursor
        db.commit()
    return counts


@router.post("/webhook", include_in_schema=False)
def plaid_webhook(payload: dict):
    # Sync remains explicit in the UI for now. This endpoint is registered so
    # Plaid can validate the URL and future background processing can use it.
    return {"received": True}
