from collections import Counter
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.models import Transaction, User
from app.utils.normalization import parse_description

router = APIRouter()
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class AppleRow(BaseModel):
    date: date
    cleared_on: date
    merchant: Text
    description: Text
    amount: Decimal = Field(max_digits=10, decimal_places=2)


class AppleImport(BaseModel):
    owner_id: int
    purchased_by: Text | None = None
    rows: list[AppleRow] = Field(min_length=1, max_length=1000)


def _name_key(name: str) -> str:
    return " ".join(name.casefold().split())


def _display_name(user: User) -> str:
    return settings.USER_DISPLAY_NAMES.get(user.email) or user.display_name or user.email.split("@")[0]


@router.get("/status")
def apple_card_status(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    dates = dict(db.query(
        Transaction.apple_card_owner_id, func.max(Transaction.apple_cleared_on),
    ).filter(Transaction.apple_card_owner_id.is_not(None)).group_by(Transaction.apple_card_owner_id).all())
    return [
        {
            "id": user.id,
            "name": _display_name(user),
            "latest_cleared_on": dates.get(user.id),
        }
        for user in db.query(User).order_by(User.id)
    ]


@router.post("/import")
def import_apple_card(body: AppleImport, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    owner = db.query(User).filter(User.id == body.owner_id).with_for_update().one_or_none()
    if owner is None:
        raise HTTPException(status_code=404, detail="Apple Card owner not found")
    if body.purchased_by:
        name = _name_key(body.purchased_by)
        for user in db.query(User).filter(User.id != owner.id):
            names = (user.display_name, settings.USER_DISPLAY_NAMES.get(user.email))
            if any(label and _name_key(label) == name for label in names):
                raise HTTPException(status_code=422, detail="This statement names the other cardholder. Select their Apple Card.")

    occurrences: Counter[str] = Counter()
    rows_by_reference = {}
    for row in body.rows:
        if not row.amount:
            raise HTTPException(status_code=422, detail="Apple Card purchase and refund amounts must be nonzero")
        signature = json.dumps([
            row.date.isoformat(), row.cleared_on.isoformat(), _name_key(row.description),
            _name_key(row.merchant), format(row.amount, ".2f"),
        ])
        fingerprint = sha256(signature.encode()).hexdigest()
        occurrences[fingerprint] += 1
        reference = f"apple:{owner.id}:{fingerprint}:{occurrences[fingerprint]}"
        rows_by_reference[reference] = row

    existing = {ref for (ref,) in db.query(Transaction.amex_reference).filter(
        Transaction.amex_reference.in_(rows_by_reference),
    )}
    for reference, row in rows_by_reference.items():
        if reference in existing:
            continue
        normalized, merchant, sub = parse_description(row.merchant)
        db.add(Transaction(
            amex_reference=reference,
            date=row.date,
            description_raw=row.description,
            description_normalized=normalized,
            merchant_key=merchant or "unknown",
            sub_merchant_key=sub,
            amount=row.amount,
            card_member=_display_name(owner),
            payer_id=owner.id,
            apple_card_owner_id=owner.id,
            apple_cleared_on=row.cleared_on,
            uploaded_by=current_user.id,
        ))
    db.commit()
    return {"inserted": len(rows_by_reference) - len(existing), "duplicates": len(existing)}
