from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, case, select
from sqlalchemy.orm import Session
from datetime import date, timedelta
import calendar

from app.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.models import RecurringExpense, Settlement, SplitHistory, SplitType, Transaction, User
from app.schemas import BalanceResult, BatchConfirmRequest, BatchConfirmResponse, BatchConfirmResult, ConfirmRequest, ConfirmResponse, CustomExpenseRequest, EditTransactionRequest, MarkSettlementRequest, RecurringExpenseOut, RecurringExpenseRequest, SyncedPage, SyncedTransactionOut, TransactionOut
from app.services.expenses import ConfirmationError, confirm_expense
from app.utils.calculations import calculate_split, orient_split
from app.utils.normalization import amount_to_bucket, parse_description
from app.utils.suggestion import suggest_split
from uuid import uuid4

router = APIRouter()

# ---------------------------------------------------------------------------
# GET /transactions/   — list unsynced with suggestions
# ---------------------------------------------------------------------------

@router.get("/history", response_model=SyncedPage)
def list_synced(
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _generate_due_recurring_expenses(db)
    from sqlalchemy import func

    base = db.query(Transaction).filter_by(synced=True)
    total = base.count()

    rows = (
        base
        .order_by(Transaction.date.desc(), Transaction.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    # Fetch most recent split_history entry per transaction in one query
    tx_ids = [tx.id for tx in rows]
    latest_history: dict[int, SplitHistory] = {}
    if tx_ids:
        # subquery: max(id) per transaction_id
        subq = (
            db.query(func.max(SplitHistory.id).label("id"))
            .filter(SplitHistory.transaction_id.in_(tx_ids))
            .group_by(SplitHistory.transaction_id)
            .subquery()
        )
        for h in db.query(SplitHistory).filter(SplitHistory.id.in_(subq)):
            latest_history[h.transaction_id] = h

    other_user = db.query(User).filter(User.id != current_user.id).first()
    items = []
    for tx in rows:
        history = latest_history.get(tx.id)
        split_type, percent_you, exact_you = _history_values_for_user(
            history, float(tx.amount), current_user.id
        )
        items.append(SyncedTransactionOut(
            id=tx.id,
            date=tx.date,
            description_raw=tx.description_raw,
            amount=str(tx.amount),
            merchant_key=tx.merchant_key,
            sub_merchant_key=tx.sub_merchant_key,
            card_member=tx.card_member,
            paid_by=_user_name(_resolve_payer(tx, current_user, other_user)[0]) if other_user else "You",
            splitwise_expense_id=tx.splitwise_expense_id,
            split_type=split_type,
            percent_you=percent_you,
            exact_you=exact_you,
            you_paid=_you_paid(tx, current_user, other_user) if other_user else True,
            source=_transaction_source(tx),
        ))

    return SyncedPage(items=items, total=total, has_more=(offset + limit) < total)


@router.get("/last-date")
def last_transaction_date(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    # Only imported AMEX transactions count toward the displayed date.
    latest_amex_date = db.query(func.max(Transaction.date)).filter(
        Transaction.is_custom.is_(False),
        Transaction.recurring_expense_id.is_(None),
        Transaction.apple_card_owner_id.is_(None),
        Transaction.plaid_card_bank.is_(None),
    ).scalar()
    return {"date": latest_amex_date.isoformat() if latest_amex_date else None}


@router.get("/", response_model=list[TransactionOut])
def list_unsynced(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _generate_due_recurring_expenses(db)
    transactions = (
        db.query(Transaction)
        .filter_by(synced=False)
        .order_by(Transaction.date.asc())
        .all()
    )
    return [_tx_to_out(db, tx, current_user) for tx in transactions]


# ---------------------------------------------------------------------------
# POST /transactions/{id}/confirm   — record in the local ledger
# ---------------------------------------------------------------------------

@router.post("/{tx_id}/confirm", response_model=ConfirmResponse)
def confirm_transaction(
    tx_id: int,
    body: ConfirmRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        result = confirm_expense(db, tx_id, body, current_user)
        db.commit()
        return result
    except ConfirmationError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/batch-confirm", response_model=BatchConfirmResponse)
def batch_confirm_transactions(
    body: BatchConfirmRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Atomically save all reviewed expenses in a single database transaction."""
    try:
        confirmed = []
        for item in body.items:
            result = confirm_expense(db, item.transaction_id, item, current_user)
            confirmed.append(
                BatchConfirmResult(
                    transaction_id=item.transaction_id,
                    you_owed=result.you_owed,
                    other_owed=result.other_owed,
                )
            )
        db.commit()
    except ConfirmationError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return BatchConfirmResponse(
        confirmed=confirmed,
        balance=_calculate_balance(db, current_user, generate=False),
    )


@router.post("/custom", response_model=ConfirmResponse)
def create_custom_expense(
    body: CustomExpenseRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Add an expense directly to the shared local ledger, outside AMEX."""
    other_user = db.query(User).filter(User.id != current_user.id).first()
    if other_user is None:
        raise HTTPException(status_code=500, detail="Could not find the second user")
    if body.split_type in {SplitType.personal, SplitType.already_added}:
        raise HTTPException(status_code=422, detail="Custom expenses must be shared expenses")

    normalized, merchant, sub = parse_description(body.description)
    payer = current_user if body.payer == "you" else other_user
    tx = Transaction(
        amex_reference=f"custom-{uuid4()}",
        date=body.date,
        description_raw=body.description,
        description_normalized=normalized,
        merchant_key=merchant or "custom",
        sub_merchant_key=sub,
        amount=str(body.amount),
        card_member=_user_name(payer),
        uploaded_by=current_user.id,
        payer_id=payer.id,
        is_custom=True,
        synced=True,
    )
    db.add(tx)
    db.flush()
    db.add(SplitHistory(
        transaction_id=tx.id,
        merchant_key=tx.merchant_key,
        sub_merchant_key=tx.sub_merchant_key,
        split_type=body.split_type,
        percent_you=body.percent_you,
        exact_you=body.exact_you,
        split_for_user_id=current_user.id,
        amount_bucket=amount_to_bucket(body.amount),
    ))
    you_owed, other_owed = calculate_split(body.split_type, body.amount, body.percent_you, body.exact_you)
    db.commit()
    return ConfirmResponse(you_owed=you_owed, other_owed=other_owed)


@router.get("/recurring", response_model=list[RecurringExpenseOut])
def list_recurring_expenses(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    other_user = db.query(User).filter(User.id != current_user.id).first()
    return [
        _recurring_to_out(template, current_user, other_user)
        for template in db.query(RecurringExpense).filter_by(active=True).order_by(RecurringExpense.description).all()
    ]


@router.post("/recurring", response_model=RecurringExpenseOut)
def create_recurring_expense(
    body: RecurringExpenseRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    other_user = db.query(User).filter(User.id != current_user.id).first()
    if other_user is None:
        raise HTTPException(status_code=500, detail="Could not find the second user")
    template = RecurringExpense(
        description=body.description,
        amount=str(body.amount),
        start_date=body.start_date,
        cadence=body.cadence,
        payer_id=current_user.id if body.payer == "you" else other_user.id,
        split_type=body.split_type,
        percent_you=body.percent_you,
        exact_you=body.exact_you,
        split_for_user_id=current_user.id,
    )
    db.add(template)
    db.commit()
    db.refresh(template)
    _generate_due_recurring_expenses(db)
    return _recurring_to_out(template, current_user, other_user)


@router.patch("/recurring/{recurring_id}", response_model=RecurringExpenseOut)
def edit_recurring_expense(
    recurring_id: int,
    body: RecurringExpenseRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    template = db.get(RecurringExpense, recurring_id)
    if template is None or not template.active:
        raise HTTPException(status_code=404, detail="Recurring expense not found")
    other_user = db.query(User).filter(User.id != current_user.id).first()
    if other_user is None:
        raise HTTPException(status_code=500, detail="Could not find the second user")
    template.description = body.description
    template.amount = str(body.amount)
    template.start_date = body.start_date
    template.cadence = body.cadence
    template.payer_id = current_user.id if body.payer == "you" else other_user.id
    template.split_type = body.split_type
    template.percent_you = body.percent_you
    template.exact_you = body.exact_you
    template.split_for_user_id = current_user.id
    db.commit()
    db.refresh(template)
    _generate_due_recurring_expenses(db)
    return _recurring_to_out(template, current_user, other_user)


@router.delete("/recurring/{recurring_id}", status_code=204)
def delete_recurring_expense(
    recurring_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    template = db.get(RecurringExpense, recurring_id)
    if template is None or not template.active:
        raise HTTPException(status_code=404, detail="Recurring expense not found")
    # Preserve generated occurrences as history; only stop future generation.
    template.active = False
    db.commit()


@router.post("/settlements/mark-settled", response_model=BalanceResult)
def mark_settled(
    body: MarkSettlementRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Record payment of the currently outstanding net balance."""
    balance = _calculate_balance(db, current_user, generate=False)
    if balance.settlement_amount <= 0 or not balance.settlement_from or not balance.settlement_to:
        raise HTTPException(status_code=422, detail="There is no outstanding settlement to mark as paid")
    other_user = db.query(User).filter(User.id != current_user.id).first()
    from_user = current_user if balance.settlement_from == _user_name(current_user) else other_user
    to_user = current_user if balance.settlement_to == _user_name(current_user) else other_user
    db.add(Settlement(
        from_user_id=from_user.id,
        to_user_id=to_user.id,
        amount=balance.settlement_amount,
        settled_on=body.settled_on or date.today(),
        note=body.note,
    ))
    db.commit()
    return _calculate_balance(db, current_user, generate=False)


@router.patch("/{tx_id}", response_model=ConfirmResponse)
def edit_transaction(
    tx_id: int,
    body: EditTransactionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Correct a ledger entry; recurring edits affect this occurrence only."""
    tx = db.get(Transaction, tx_id)
    if tx is None or not tx.synced:
        raise HTTPException(status_code=404, detail="Saved transaction not found")
    other_user = db.query(User).filter(User.id != current_user.id).first()
    if other_user is None:
        raise HTTPException(status_code=500, detail="Could not find the second user")
    if body.split_type == SplitType.already_added:
        raise HTTPException(status_code=422, detail="Already recorded is only for legacy imports")

    # Imported card records are an audit of the statement, so only their
    # allocation can change. Local entries may be corrected in full.
    if not tx.is_custom and any(value is not None for value in (body.description, body.amount, body.date)):
        raise HTTPException(status_code=422, detail="Imported card amount, date, and description cannot be edited")
    if tx.is_custom:
        if body.description is not None:
            normalized, merchant, sub = parse_description(body.description)
            tx.description_raw = body.description
            tx.description_normalized = normalized
            tx.merchant_key = merchant or "custom"
            tx.sub_merchant_key = sub
        if body.amount is not None:
            tx.amount = str(body.amount)
        if body.date is not None:
            tx.date = body.date

    total = float(tx.amount)
    if body.split_type == SplitType.exact and (body.exact_you is None or body.exact_you > abs(total)):
        raise HTTPException(status_code=422, detail="Exact share must not exceed the expense amount")
    try:
        you_owed, other_owed = calculate_split(body.split_type, total, body.percent_you, body.exact_you)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    tx.payer_id = current_user.id if body.payer == "you" else other_user.id
    tx.card_member = _user_name(current_user if body.payer == "you" else other_user)
    db.add(SplitHistory(
        transaction_id=tx.id,
        merchant_key=tx.merchant_key,
        sub_merchant_key=tx.sub_merchant_key,
        split_type=body.split_type,
        percent_you=body.percent_you,
        exact_you=body.exact_you,
        split_for_user_id=current_user.id,
        amount_bucket=amount_to_bucket(total),
    ))
    db.commit()
    return ConfirmResponse(you_owed=you_owed, other_owed=other_owed)


@router.delete("/{tx_id}/custom", status_code=204)
def delete_custom_transaction(
    tx_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    tx = db.get(Transaction, tx_id)
    if tx is None or not tx.synced:
        raise HTTPException(status_code=404, detail="Saved transaction not found")
    if not tx.is_custom:
        raise HTTPException(status_code=422, detail="Imported AMEX transactions cannot be deleted")
    if tx.recurring_expense_id:
        raise HTTPException(status_code=422, detail="Delete or change the recurring template instead")
    db.query(SplitHistory).filter_by(transaction_id=tx.id).delete()
    db.delete(tx)
    db.commit()


# ---------------------------------------------------------------------------
# GET /transactions/balance
# ---------------------------------------------------------------------------

@router.get("/balance", response_model=BalanceResult)
def get_balance(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Sum each person's imported AMEX transactions by card (all-time), plus the
    shared-ledger net settlement. Custom expenses deliberately do not affect AMEX.
    Uses a SQL aggregate so performance stays constant regardless of row count.
    """
    return _calculate_balance(db, current_user, generate=True)


def _calculate_balance(db: Session, current_user: User, generate: bool) -> BalanceResult:
    if generate:
        _generate_due_recurring_expenses(db)
    other_user = db.query(User).filter(User.id != current_user.id).first()
    if other_user is None:
        raise HTTPException(status_code=500, detail="Could not find the second user")

    your_account = current_user.amex_account_number
    other_account = other_user.amex_account_number

    row = db.query(
        func.sum(case((Transaction.account_number == your_account, Transaction.amount), else_=0)).label("your_total"),
        func.sum(case((Transaction.account_number == other_account, Transaction.amount), else_=0)).label("other_total"),
    ).filter(
        Transaction.synced.is_(True),
        Transaction.is_custom.is_(False),
        Transaction.apple_card_owner_id.is_(None),
        Transaction.plaid_card_bank.is_(None),
    ).one()

    latest_history_ids = (
        select(func.max(SplitHistory.id))
        .group_by(SplitHistory.transaction_id)
    )
    histories = (
        db.query(SplitHistory, Transaction)
        .join(Transaction, SplitHistory.transaction_id == Transaction.id)
        .filter(
            SplitHistory.id.in_(latest_history_ids),
            Transaction.synced == True,
            SplitHistory.split_type.notin_([SplitType.personal, SplitType.already_added]),
        )
        .all()
    )
    net_you_owed = 0.0
    for history, tx in histories:
        you_share, other_share = _history_shares_for_user(
            history, float(tx.amount), current_user.id
        )
        payer, _ = _resolve_payer(tx, current_user, other_user)
        # Positive means the other person owes the current user.
        net_you_owed += other_share if payer.id == current_user.id else -you_share

    for settlement in db.query(Settlement).all():
        if settlement.from_user_id == current_user.id:
            net_you_owed += float(settlement.amount)
        elif settlement.to_user_id == current_user.id:
            net_you_owed -= float(settlement.amount)

    settlement_from = settlement_to = None
    if round(net_you_owed, 2) > 0:
        settlement_from, settlement_to = _user_name(other_user), _user_name(current_user)
    elif round(net_you_owed, 2) < 0:
        settlement_from, settlement_to = _user_name(current_user), _user_name(other_user)

    return BalanceResult(
        your_amex_total=round(float(row.your_total or 0), 2),
        other_amex_total=round(float(row.other_total or 0), 2),
        your_name=_user_name(current_user),
        other_name=_user_name(other_user),
        settlement_from=settlement_from,
        settlement_to=settlement_to,
        settlement_amount=round(abs(net_you_owed), 2),
    )


# ---------------------------------------------------------------------------
# DELETE /transactions/pending   — clear all unsynced transactions
# ---------------------------------------------------------------------------

@router.delete("/pending", status_code=204)
def clear_pending(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    db.query(Transaction).filter_by(synced=False).delete()
    db.commit()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _resolve_payer(tx: Transaction, current_user: User, other_user: User) -> tuple[User, User]:
    """
    Return (payer, non_payer) based on account_number matching.
    Falls back to current_user as payer if no match is found.
    """
    if tx.payer_id:
        return (current_user, other_user) if tx.payer_id == current_user.id else (other_user, current_user)
    if tx.account_number:
        if other_user.amex_account_number and tx.account_number == other_user.amex_account_number:
            return other_user, current_user
        if current_user.amex_account_number and tx.account_number == current_user.amex_account_number:
            return current_user, other_user
    return current_user, other_user


def _user_name(user: User) -> str:
    return settings.USER_DISPLAY_NAMES.get(user.email) or user.display_name or user.email.split("@")[0]


def _history_values_for_user(
    history: SplitHistory | None,
    total: float,
    current_user_id: int,
) -> tuple[SplitType | None, float | None, float | None]:
    if history is None:
        return None, None, None
    return orient_split(
        history.split_type,
        total,
        float(history.percent_you) if history.percent_you is not None else None,
        float(history.exact_you) if history.exact_you is not None else None,
        reverse=(
            history.split_for_user_id is not None
            and history.split_for_user_id != current_user_id
        ),
    )


def _history_shares_for_user(
    history: SplitHistory,
    total: float,
    current_user_id: int,
) -> tuple[float, float]:
    """Calculate shares once, then swap them to avoid per-row rounding drift."""
    stored_user_share, other_share = calculate_split(
        history.split_type,
        total,
        float(history.percent_you) if history.percent_you is not None else None,
        float(history.exact_you) if history.exact_you is not None else None,
    )
    if (
        history.split_for_user_id is not None
        and history.split_for_user_id != current_user_id
    ):
        return other_share, stored_user_share
    return stored_user_share, other_share


def _recurring_to_out(template: RecurringExpense, current_user: User, other_user: User | None) -> RecurringExpenseOut:
    split_type, percent_you, exact_you = orient_split(
        template.split_type,
        float(template.amount),
        float(template.percent_you) if template.percent_you is not None else None,
        float(template.exact_you) if template.exact_you is not None else None,
        reverse=(
            template.split_for_user_id is not None
            and template.split_for_user_id != current_user.id
        ),
    )
    return RecurringExpenseOut(
        id=template.id,
        description=template.description,
        amount=float(template.amount),
        start_date=template.start_date,
        cadence=template.cadence,
        active=template.active,
        payer="you" if template.payer_id == current_user.id else "other",
        split_type=split_type,
        percent_you=percent_you,
        exact_you=exact_you,
    )


def _next_occurrence(occurrence: date, cadence: str, anchor_day: int | None = None) -> date:
    if cadence == "weekly":
        return occurrence + timedelta(days=7)
    # Preserve the configured day where possible; e.g. Jan 31 → Feb 28 → Mar 31.
    next_month = occurrence.month % 12 + 1
    year = occurrence.year + (1 if occurrence.month == 12 else 0)
    day = min(anchor_day or occurrence.day, calendar.monthrange(year, next_month)[1])
    return date(year, next_month, day)


def _generate_due_recurring_expenses(db: Session) -> int:
    """Materialize each missing recurring occurrence through today.

    This deliberately runs during normal app use, avoiding a scheduler while
    still catching up after the app has not been opened for a while.
    """
    created = 0
    today = date.today()
    templates = db.query(RecurringExpense).filter(
        RecurringExpense.active == True,
        RecurringExpense.start_date <= today,
    ).all()
    for template in templates:
        existing_dates = {
            row[0] for row in db.query(Transaction.date).filter(
                Transaction.recurring_expense_id == template.id
            ).all()
        }
        occurrence = template.start_date
        while occurrence <= today:
            if occurrence not in existing_dates:
                normalized, merchant, sub = parse_description(template.description)
                tx = Transaction(
                    amex_reference=f"recurring-{template.id}-{occurrence.isoformat()}",
                    date=occurrence,
                    description_raw=template.description,
                    description_normalized=normalized,
                    merchant_key=merchant or "recurring",
                    sub_merchant_key=sub,
                    amount=str(template.amount),
                    card_member=_user_name(db.get(User, template.payer_id)),
                    payer_id=template.payer_id,
                    uploaded_by=template.split_for_user_id,
                    is_custom=True,
                    recurring_expense_id=template.id,
                    synced=True,
                )
                db.add(tx)
                db.flush()
                db.add(SplitHistory(
                    transaction_id=tx.id,
                    merchant_key=tx.merchant_key,
                    sub_merchant_key=tx.sub_merchant_key,
                    split_type=template.split_type,
                    percent_you=template.percent_you,
                    exact_you=template.exact_you,
                    split_for_user_id=template.split_for_user_id,
                    amount_bucket=amount_to_bucket(float(tx.amount)),
                ))
                created += 1
            occurrence = _next_occurrence(occurrence, template.cadence, template.start_date.day)
    if created:
        db.commit()
    return created


def _you_paid(tx: Transaction, current_user: User, other_user: User) -> bool:
    payer, _ = _resolve_payer(tx, current_user, other_user)
    return payer.id == current_user.id


def _transaction_source(tx: Transaction):
    if tx.apple_card_owner_id is not None:
        return "apple_card"
    if tx.plaid_card_bank:
        return tx.plaid_card_bank
    if tx.recurring_expense_id:
        return "recurring"
    return "custom" if tx.is_custom else "amex"


def _tx_to_out(db: Session, tx: Transaction, current_user: User) -> TransactionOut:
    other_user = db.query(User).filter(User.id != current_user.id).first()

    suggestion_data = suggest_split(
        db, tx.merchant_key, tx.sub_merchant_key, float(tx.amount), current_user.id
    )

    from app.schemas import SplitSuggestion
    return TransactionOut(
        id=tx.id,
        date=tx.date,
        description_raw=tx.description_raw,
        amount=str(tx.amount),
        merchant_key=tx.merchant_key,
        sub_merchant_key=tx.sub_merchant_key,
        card_member=tx.card_member,
        source=_transaction_source(tx),
        you_paid=_you_paid(tx, current_user, other_user) if other_user else True,
        suggestion=SplitSuggestion(**suggestion_data),
    )
