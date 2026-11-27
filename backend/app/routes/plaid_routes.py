from datetime import date, datetime
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from app.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.models import PlaidAccount, PlaidCardholder, PlaidItem, SplitHistory, SplitType, Transaction, User
from app.utils.normalization import amount_to_bucket, is_payment_transaction, parse_description
from app.utils.plaid import configured, decrypt_access_token, encrypt_access_token, plaid_post

router = APIRouter()

AdditionalCardBank = Literal["bofa", "wells_fargo", "capital_one", "discover"]
ADDITIONAL_CARD_BANKS = {
    "bofa": "Bank of America",
    "wells_fargo": "Wells Fargo",
    "capital_one": "Capital One",
    "discover": "Discover",
}


class ExchangeRequest(BaseModel):
    public_token: str


class CardExchangeRequest(ExchangeRequest):
    bank: AdditionalCardBank | None = None
    institution_name: str | None = Field(default=None, max_length=160)


class CardSetup(BaseModel):
    import_from: date
    account_ids: list[int] = Field(min_length=1)


class PayerRequest(BaseModel):
    payer: str


def _name(user: User) -> str:
    return settings.USER_DISPLAY_NAMES.get(user.email) or user.display_name or user.email.split("@")[0]


def _cardholder_out(cardholder: PlaidCardholder, current_user: User) -> dict:
    return {
        "id": cardholder.id,
        "label": cardholder.label,
        "payer": "you" if cardholder.payer_id == current_user.id else "other" if cardholder.payer_id else None,
    }


def _account_out(account: PlaidAccount, current_user: User) -> dict:
    return {
        "id": account.id,
        "account_id": account.account_id,
        "name": account.name,
        "official_name": account.official_name,
        "mask": account.mask,
        "account_type": account.account_type,
        "subtype": account.subtype,
        "cardholders": [_cardholder_out(holder, current_user) for holder in account.cardholders],
    }


@router.get("/status")
def plaid_status(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    other = db.query(User).filter(User.id != current_user.id).first()
    items = db.query(PlaidItem).filter(PlaidItem.card_bank.is_(None)).order_by(PlaidItem.id).all()
    accounts = db.query(PlaidAccount).join(PlaidItem).options(selectinload(PlaidAccount.cardholders)).filter(
        PlaidItem.card_bank.is_(None), PlaidAccount.active.is_(True),
    ).order_by(PlaidAccount.name).all()
    return {
        "configured": configured(),
        "can_link": not settings.PLAID_FETCH_ONLY,
        "can_reconnect_amex": any(item.connected_by == current_user.id for item in items),
        "environment": settings.PLAID_ENV,
        "connected": bool(items),
        "institutions": [item.institution_name or "American Express" for item in items],
        "your_name": _name(current_user),
        "other_name": _name(other) if other else "Other person",
        "accounts": [_account_out(account, current_user) for account in accounts],
    }


@router.post("/link-token")
def create_link_token(current_user: User = Depends(get_current_user)):
    return _link_token(current_user)


def _link_token(current_user: User, *, cards_only: bool = False, access_token: str | None = None):
    payload = {
        "user": {"client_user_id": str(current_user.id)},
        "client_name": "Split",
        "country_codes": ["US"],
        "language": "en",
    }
    if access_token:
        payload["access_token"] = access_token
    else:
        payload.update({"products": ["transactions"], "transactions": {"days_requested": 730}})
        if cards_only:
            payload["account_filters"] = {"credit": {"account_subtypes": ["credit card"]}}
    if settings.PLAID_REDIRECT_URI:
        payload["redirect_uri"] = settings.PLAID_REDIRECT_URI
    if settings.PLAID_WEBHOOK_URL:
        payload["webhook"] = settings.PLAID_WEBHOOK_URL
    response = plaid_post("/link/token/create", payload)
    return {"link_token": response["link_token"]}


def _bank_from_institution(name: str) -> AdditionalCardBank | None:
    if name.strip().casefold() == "american express":
        return None
    for bank, label in ADDITIONAL_CARD_BANKS.items():
        if name.strip().casefold() == label.casefold():
            return bank
    raise HTTPException(422, "Choose American Express, Bank of America, Wells Fargo, Capital One, or Discover in Plaid.")


def _exchange_item(
    public_token: str, db: Session, current_user: User, bank: AdditionalCardBank | None = None, *,
    detect_bank: bool = False,
):
    exchanged = plaid_post("/item/public_token/exchange", {"public_token": public_token})
    access_token, item_id = exchanged["access_token"], exchanged["item_id"]
    item_data = plaid_post("/item/get", {"access_token": access_token})["item"]
    institution_name = item_data.get("institution_name")
    institution_id = item_data.get("institution_id")
    if not institution_name and institution_id:
        institution = plaid_post("/institutions/get_by_id", {"institution_id": institution_id, "country_codes": ["US"]})
        institution_name = institution.get("institution", {}).get("name") or institution_name
    if detect_bank:
        bank = _bank_from_institution(institution_name or "")
    expected_name = ADDITIONAL_CARD_BANKS[bank] if bank else "American Express"
    if (institution_name or "").casefold() != expected_name.casefold() and settings.PLAID_ENV != "sandbox":
        raise HTTPException(422, f"Choose {expected_name} in Plaid Link.")
    # Lock the owner for an individual bank, or a shared user row for AMEX.
    users = db.query(User.id)
    if bank is not None:
        users = users.filter(User.id == current_user.id)
    users.order_by(User.id).limit(1).with_for_update().one()
    _already_connected(db, current_user, bank)
    item = db.query(PlaidItem).filter_by(item_id=item_id).first()
    if item is not None and (item.connected_by != current_user.id or item.card_bank != bank):
        raise HTTPException(409, "This bank login is already linked.")
    accounts_data = plaid_post("/accounts/get", {"access_token": access_token})["accounts"]
    if bank:
        accounts_data = [raw for raw in accounts_data if raw["type"] == "credit" and raw.get("subtype") == "credit card"]
        if not accounts_data:
            raise HTTPException(422, "Plaid did not return any credit cards for this login.")
    if item is None:
        item = PlaidItem(connected_by=current_user.id, item_id=item_id, card_bank=bank)
        db.add(item)
    item.access_token_encrypted = encrypt_access_token(access_token)
    item.institution_name = institution_name or expected_name
    db.flush()
    for raw in accounts_data:
        account = db.query(PlaidAccount).filter_by(account_id=raw["account_id"]).first()
        if account is not None and account.plaid_item_id != item.id:
            raise HTTPException(409, "This card is already linked under another connection.")
        if account is None:
            account = PlaidAccount(
                plaid_item_id=item.id, account_id=raw["account_id"], name=raw["name"],
                active=bank is None, payer_id=current_user.id if bank else None,
            )
            db.add(account)
        account.name = raw["name"]
        account.official_name = raw.get("official_name")
        account.mask = raw.get("mask")
        account.account_type = raw.get("type")
        account.subtype = raw.get("subtype")
    return item


@router.post("/exchange")
def exchange_public_token(
    body: ExchangeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _exchange_item(body.public_token, db, current_user)
    db.commit()
    return plaid_status(db, current_user)


def _credit_accounts(db: Session) -> dict[str, PlaidAccount]:
    accounts = db.query(PlaidAccount).join(PlaidItem).options(selectinload(PlaidAccount.cardholders)).filter(
        PlaidItem.card_bank.is_(None), PlaidAccount.active.is_(True), PlaidAccount.account_type == "credit",
    )
    return {account.account_id: account for account in accounts}


def _posted_transactions(page: dict):
    for raw in (*page.get("added", []), *page.get("modified", [])):
        if not raw.get("pending"):
            yield raw


def _cardholder_label(raw: dict) -> str:
    return " ".join((raw.get("account_owner") or "").split())


def _name_key(value: str | None) -> str:
    return " ".join(re.findall(r"[^\W\d_]+", (value or "").casefold()))


def _match_cardholder(label: str, users: list[User]) -> int | None:
    name = _name_key(label)
    numbers = re.findall(r"[0-9]+", label)
    if not name or len(numbers) != 1 or len(numbers[0]) not in {4, 5}:
        return None
    suffix = numbers[0]
    name_matches = [
        user.id for user in users
        if name in {_name_key(user.display_name), _name_key(settings.USER_DISPLAY_NAMES.get(user.email))}
    ]
    card_matches = [
        user.id for user in users
        if user.amex_account_number and user.amex_account_number.endswith(suffix)
    ]
    return name_matches[0] if len(name_matches) == 1 and name_matches == card_matches else None


def _transaction_pages(item: PlaidItem, cursor: str | None):
    token = decrypt_access_token(item.access_token_encrypted)
    while True:
        payload = {
            "access_token": token,
            "count": 500,
            "options": {"include_original_description": True},
        }
        if cursor:
            payload["cursor"] = cursor
        page = plaid_post("/transactions/sync", payload)
        yield page
        if not page.get("has_more"):
            break
        cursor = page["next_cursor"]


def _locked_items(db: Session) -> list[PlaidItem]:
    return db.query(PlaidItem).filter(PlaidItem.card_bank.is_(None)).order_by(PlaidItem.id).with_for_update().all()


@router.post("/cardholders/discover")
def discover_cardholders(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    items = _locked_items(db)
    accounts = _credit_accounts(db)
    known = {
        (account.id, holder.label_key): holder
        for account in accounts.values()
        for holder in account.cardholders
    }
    users = db.query(User).all()
    for holder in known.values():
        if holder.payer_id is None:
            holder.payer_id = _match_cardholder(holder.label, users)
    for item in items:
        # Read the full feed so connections that already synced can still discover cardholders.
        for page in _transaction_pages(item, None):
            for raw in _posted_transactions(page):
                account = accounts.get(raw["account_id"])
                label = _cardholder_label(raw)
                if account is None or not label:
                    continue
                key = (account.id, label.casefold())
                if key not in known:
                    holder = PlaidCardholder(
                        plaid_account_id=account.id, label_key=key[1], label=label,
                        payer_id=_match_cardholder(label, users),
                    )
                    db.add(holder)
                    known[key] = holder
    db.commit()
    return plaid_status(db, current_user)


@router.patch("/cardholders/{cardholder_id}/payer")
def map_cardholder_payer(
    cardholder_id: int,
    body: PayerRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if body.payer not in {"you", "other"}:
        raise HTTPException(status_code=422, detail="payer must be you or other")
    _locked_items(db)
    cardholder = db.query(PlaidCardholder).join(PlaidAccount).join(PlaidItem).filter(
        PlaidCardholder.id == cardholder_id, PlaidAccount.active.is_(True),
        PlaidAccount.account_type == "credit",
        PlaidItem.card_bank.is_(None),
    ).first()
    if cardholder is None:
        raise HTTPException(status_code=404, detail="Plaid cardholder not found")
    other = db.query(User).filter(User.id != current_user.id).first()
    if other is None:
        raise HTTPException(status_code=500, detail="Could not find the second user")
    cardholder.payer_id = current_user.id if body.payer == "you" else other.id
    db.commit()
    return _cardholder_out(cardholder, current_user)


def _upsert_transaction(db: Session, raw: dict, payer: User, connected_by: int, bank: str | None = None) -> str:
    transaction_id = raw["transaction_id"]
    existing = db.query(Transaction).filter_by(plaid_transaction_id=transaction_id).first()
    description = raw.get("original_description") or raw.get("merchant_name") or raw.get("name") or "Unknown"
    normalized, merchant, sub = parse_description(description)
    amount = float(raw["amount"])
    if existing is not None:
        if not existing.synced:
            existing.date = datetime.strptime(raw["date"], "%Y-%m-%d").date()
            existing.description_raw = description
            existing.description_normalized = normalized
            existing.merchant_key = merchant or "unknown"
            existing.sub_merchant_key = sub
            existing.amount = str(amount)
            existing.category = (raw.get("personal_finance_category") or {}).get("primary")
            existing.payer_id = payer.id
            existing.card_member = _name(payer)
            existing.account_number = payer.amex_account_number if bank is None else None
        return "updated"
    is_payment = bank is None and is_payment_transaction(description)
    tx = Transaction(
        amex_reference=f"plaid:{transaction_id}",
        plaid_transaction_id=transaction_id,
        plaid_account_id=raw["account_id"],
        plaid_card_bank=bank,
        date=datetime.strptime(raw["date"], "%Y-%m-%d").date(),
        description_raw=description,
        description_normalized=normalized,
        merchant_key=merchant or "unknown",
        sub_merchant_key=sub,
        amount=str(amount),
        category=(raw.get("personal_finance_category") or {}).get("primary"),
        card_member=_name(payer),
        account_number=payer.amex_account_number if bank is None else None,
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
    return "inserted"


@router.post("/sync")
def sync_transactions(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    items = _locked_items(db)
    accounts = _credit_accounts(db)
    if not accounts:
        raise HTTPException(status_code=409, detail="Connect an AMEX credit account first")
    mappings = {
        (account.account_id, holder.label_key): holder.payer_id
        for account in accounts.values()
        for holder in account.cardholders
        if holder.payer_id
    }
    counts = {"inserted": 0, "updated": 0, "removed": 0, "skipped": 0}
    # Existing CSV imports are considered complete through their latest date.
    # On the first Plaid sync, skip older history so the 24-month backfill does
    # not duplicate the ledger. Later syncs use Plaid's cursor exclusively.
    csv_cutoff = db.query(func.max(Transaction.date)).filter(
        Transaction.is_custom == False,
        Transaction.recurring_expense_id.is_(None),
        Transaction.apple_card_owner_id.is_(None),
        Transaction.plaid_transaction_id.is_(None),
    ).scalar()
    for item in items:
        initial_sync = item.cursor is None
        for response in _transaction_pages(item, item.cursor):
            changed = response.get("added", []) + response.get("modified", [])
            for raw in changed:
                raw_date = datetime.strptime(raw["date"], "%Y-%m-%d").date()
                if raw.get("pending") or raw["account_id"] not in accounts or (
                    initial_sync and csv_cutoff and raw_date <= csv_cutoff
                ):
                    counts["skipped"] += 1
                    continue
                label = _cardholder_label(raw)
                if not label:
                    raise HTTPException(status_code=409, detail="Plaid returned a transaction without a cardholder. Sync stopped before importing the batch.")
                payer_id = mappings.get((raw["account_id"], label.casefold()))
                if payer_id is None:
                    raise HTTPException(status_code=409, detail={
                        "code": "CARDHOLDER_ASSIGNMENT_REQUIRED",
                        "message": "An AMEX cardholder needs an assignment before syncing.",
                    })
                action = _upsert_transaction(db, raw, db.get(User, payer_id), item.connected_by)
                counts[action] += 1
            for removed in response.get("removed", []):
                tx = db.query(Transaction).filter_by(
                    plaid_transaction_id=removed["transaction_id"], plaid_card_bank=None,
                ).first()
                if tx and not tx.synced:
                    db.delete(tx)
                    counts["removed"] += 1
            item.cursor = response["next_cursor"]
    db.commit()
    return counts


def _card_item(db: Session, connection_id: int, *, owner: User | None = None, lock: bool = False) -> PlaidItem:
    query = db.query(PlaidItem).filter(
        PlaidItem.id == connection_id, PlaidItem.card_bank.is_not(None),
    )
    if owner is not None:
        query = query.filter(PlaidItem.connected_by == owner.id)
    item = (query.with_for_update() if lock else query).one_or_none()
    if item is None:
        raise HTTPException(404, "Card connection not found.")
    return item


def _card_accounts(db: Session, item: PlaidItem):
    return db.query(PlaidAccount).filter_by(plaid_item_id=item.id, account_type="credit").order_by(PlaidAccount.id)


def _card_connection_out(db: Session, item: PlaidItem, current_user: User) -> dict:
    mine = item.connected_by == current_user.id
    owner = current_user if mine else db.get(User, item.connected_by)
    return {
        "id": item.id,
        "bank": item.card_bank,
        "owner_name": _name(owner),
        "mine": mine,
        "import_from": item.import_from,
        "has_synced": bool(item.cursor),
        "accounts": [
            {
                "id": account.id,
                "name": account.official_name or account.name,
                "mask": account.mask,
                "selected": account.active,
            }
            for account in _card_accounts(db, item)
            if mine or account.active
        ],
    }


@router.get("/cards")
def card_connections(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    items = db.query(PlaidItem).filter(
        PlaidItem.card_bank.is_not(None),
    ).order_by(PlaidItem.id)
    return [_card_connection_out(db, item, current_user) for item in items]


def _already_connected(db: Session, user: User, bank: AdditionalCardBank | None) -> None:
    lookup = db.query(PlaidItem.id).filter_by(card_bank=bank)
    if bank is not None:
        lookup = lookup.filter_by(connected_by=user.id)
    if lookup.first() is not None:
        message = (
            "You already linked this bank. Use Reconnect for the existing connection."
            if bank is not None else "American Express is already linked as a shared connection."
        )
        raise HTTPException(409, message)


@router.post("/cards/link-token")
def create_card_link_token(
    bank: AdditionalCardBank | None = None, db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    if bank is not None:
        _already_connected(db, current_user, bank)
    return _link_token(current_user, cards_only=True)


@router.post("/cards/exchange")
def exchange_card_token(
    body: CardExchangeRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    # The Link callback helps reject duplicate Items before exchanging a token.
    # The institution returned by Plaid's server still determines what is stored.
    if body.bank is not None:
        _already_connected(db, current_user, body.bank)
    elif body.institution_name:
        _already_connected(db, current_user, _bank_from_institution(body.institution_name))
    item = _exchange_item(body.public_token, db, current_user, bank=body.bank, detect_bank=body.bank is None)
    db.commit()
    if item.card_bank is None:
        return {"bank": "amex"}
    return _card_connection_out(db, item, current_user)


@router.post("/cards/{connection_id}/reconnect")
def reconnect_cards(
    connection_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    item = _card_item(db, connection_id, owner=current_user)
    return _link_token(current_user, access_token=decrypt_access_token(item.access_token_encrypted))


@router.post("/amex/reconnect")
def reconnect_amex(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    item = db.query(PlaidItem).filter_by(card_bank=None, connected_by=current_user.id).order_by(PlaidItem.id).first()
    if item is None:
        raise HTTPException(404, "Only the user who linked American Express can reconnect it.")
    return _link_token(current_user, access_token=decrypt_access_token(item.access_token_encrypted))


@router.patch("/cards/{connection_id}")
def configure_cards(
    connection_id: int, body: CardSetup, db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    item = _card_item(db, connection_id, owner=current_user, lock=True)
    if item.cursor:
        raise HTTPException(409, "Card selection and start date are set after the first sync.")
    if body.import_from > date.today():
        raise HTTPException(422, "Choose a start date of today or earlier.")
    accounts = _card_accounts(db, item).all()
    selected = set(body.account_ids)
    if not selected.issubset({account.id for account in accounts}):
        raise HTTPException(422, "Choose cards from this connection.")
    item.import_from = body.import_from
    for account in accounts:
        account.active = account.id in selected
    db.commit()
    return _card_connection_out(db, item, current_user)


def _is_card_payment(raw: dict) -> bool:
    category = raw.get("personal_finance_category") or {}
    description = raw.get("original_description") or raw.get("name") or ""
    return (
        category.get("primary") in {"TRANSFER_IN", "TRANSFER_OUT"}
        or category.get("detailed") == "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"
        or is_payment_transaction(description)
        or description.strip().casefold() in {"payment", "automatic payment", "credit card payment", "autopay"}
    )


@router.post("/cards/{connection_id}/sync")
def sync_cards(
    connection_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    item = _card_item(db, connection_id, lock=True)
    owner = db.get(User, item.connected_by)
    selected = {account.account_id for account in _card_accounts(db, item).filter_by(active=True)}
    if not selected or not item.import_from:
        raise HTTPException(409, "Choose which cards to import and set a start date first.")
    counts = {"inserted": 0, "updated": 0, "removed": 0, "skipped": 0}
    for page in _transaction_pages(item, item.cursor):
        for raw in page.get("added", []) + page.get("modified", []):
            currency = raw.get("iso_currency_code")
            if (
                raw["account_id"] not in selected or raw.get("pending")
                or date.fromisoformat(raw["date"]) < item.import_from
                or currency not in {None, "USD"} or raw.get("unofficial_currency_code")
                or not raw["amount"] or _is_card_payment(raw)
            ):
                counts["skipped"] += 1
                continue
            action = _upsert_transaction(db, raw, owner, current_user.id, bank=item.card_bank)
            counts[action] += 1
        removed = [entry["transaction_id"] for entry in page.get("removed", [])]
        if removed:
            pending = db.query(Transaction).filter(
                Transaction.plaid_transaction_id.in_(removed),
                Transaction.plaid_account_id.in_(selected),
                Transaction.synced.is_(False),
            )
            counts["removed"] += pending.delete(synchronize_session=False)
        item.cursor = page["next_cursor"]
    db.commit()
    return counts


@router.post("/webhook", include_in_schema=False)
def plaid_webhook(payload: dict):
    # Sync remains explicit in the UI for now. This endpoint is registered so
    # Plaid can validate the URL and future background processing can use it.
    return {"received": True}
