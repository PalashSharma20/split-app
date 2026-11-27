from sqlalchemy import Column, Integer, String, Date, DateTime, Boolean, Numeric, ForeignKey, Enum, Index
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base
import enum



class SplitType(str, enum.Enum):
    equal = "equal"
    full_you = "full_you"
    full_other = "full_other"
    percent = "percent"
    exact = "exact"
    personal = "personal"       # not split; recorded in history
    already_added = "already_added"  # legacy marker; skips the ledger and history


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    email = Column(String, unique=True, index=True, nullable=False)
    display_name = Column(String, nullable=True)
    splitwise_user_id = Column(String, nullable=True)
    amex_account_number = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    transactions = relationship(
        "Transaction", back_populates="uploader", foreign_keys="Transaction.uploaded_by"
    )


class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True)
    amex_reference = Column(String, unique=True, index=True, nullable=False)
    date = Column(Date, nullable=False)
    description_raw = Column(String, nullable=False)
    description_normalized = Column(String, nullable=False)
    merchant_key = Column(String, index=True, nullable=False)
    sub_merchant_key = Column(String, nullable=True, index=True)
    amount = Column(Numeric(10, 2), nullable=False)
    category = Column(String, nullable=True)
    card_member = Column(String, nullable=True)      # "PALASH SHARMA" / "ANUSHKA R MAGANTI"
    account_number = Column(String, nullable=True)   # "-51010" — used to infer who paid
    # Custom ledger entries have no AMEX account to infer this from.
    payer_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    is_custom = Column(Boolean, default=False, nullable=False)
    recurring_expense_id = Column(Integer, ForeignKey("recurring_expenses.id"), nullable=True)
    plaid_transaction_id = Column(String, unique=True, index=True, nullable=True)
    plaid_account_id = Column(String, index=True, nullable=True)
    plaid_card_bank = Column(String, nullable=True)
    apple_card_owner_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=True)
    apple_cleared_on = Column(Date, nullable=True)
    uploaded_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    synced = Column(Boolean, default=False, nullable=False)
    splitwise_expense_id = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    uploader = relationship("User", back_populates="transactions", foreign_keys=[uploaded_by])
    split_history = relationship("SplitHistory", back_populates="transaction")


class SplitHistory(Base):
    """
    Audit trail and memory source. Written on every confirmed expense (including personal).
    merchant_key and sub_merchant_key are denormalised so the suggestion engine can
    query without joining to transactions.
    """
    __tablename__ = "split_history"

    id = Column(Integer, primary_key=True)
    transaction_id = Column(Integer, ForeignKey("transactions.id"), nullable=False)
    merchant_key = Column(String, nullable=False)
    sub_merchant_key = Column(String, nullable=True)
    split_type = Column(Enum(SplitType), nullable=False)
    percent_you = Column(Numeric(5, 2), nullable=True)
    exact_you = Column(Numeric(10, 2), nullable=True)
    # The user whose share is represented by full_you/full_other,
    # percent_you, and exact_you. Without this, the same split is interpreted
    # differently depending on which user happens to request the balance.
    split_for_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    amount_bucket = Column(String, nullable=True)  # xs / sm / md / lg
    created_at = Column(DateTime, default=datetime.utcnow)

    transaction = relationship("Transaction", back_populates="split_history")

    __table_args__ = (
        Index("ix_split_history_merchant", "merchant_key"),
        Index("ix_split_history_merchant_sub", "merchant_key", "sub_merchant_key"),
        Index("ix_split_history_created_at", "created_at"),
    )


class RecurringExpense(Base):
    """A template whose dated ledger entries are generated when the app is used."""
    __tablename__ = "recurring_expenses"

    id = Column(Integer, primary_key=True)
    description = Column(String, nullable=False)
    amount = Column(Numeric(10, 2), nullable=False)
    start_date = Column(Date, nullable=False)
    cadence = Column(String, nullable=False)  # weekly | monthly
    payer_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    split_type = Column(Enum(SplitType), nullable=False)
    percent_you = Column(Numeric(5, 2), nullable=True)
    exact_you = Column(Numeric(10, 2), nullable=True)
    split_for_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class Settlement(Base):
    """Money paid between the two users to settle previously recorded debt."""
    __tablename__ = "settlements"

    id = Column(Integer, primary_key=True)
    from_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    to_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount = Column(Numeric(10, 2), nullable=False)
    settled_on = Column(Date, nullable=False)
    note = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class PlaidItem(Base):
    __tablename__ = "plaid_items"

    id = Column(Integer, primary_key=True)
    connected_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    item_id = Column(String, unique=True, index=True, nullable=False)
    access_token_encrypted = Column(String, nullable=False)
    cursor = Column(String, nullable=True)
    institution_name = Column(String, nullable=True)
    card_bank = Column(String, nullable=True)  # null for the shared AMEX feed
    import_from = Column(Date, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class PlaidAccount(Base):
    __tablename__ = "plaid_accounts"

    id = Column(Integer, primary_key=True)
    plaid_item_id = Column(Integer, ForeignKey("plaid_items.id"), nullable=False)
    account_id = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=False)
    official_name = Column(String, nullable=True)
    mask = Column(String, nullable=True)
    account_type = Column(String, nullable=True)
    subtype = Column(String, nullable=True)
    payer_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    cardholders = relationship("PlaidCardholder", order_by="PlaidCardholder.label")


class PlaidCardholder(Base):
    __tablename__ = "plaid_cardholders"
    __table_args__ = (
        Index("ix_plaid_cardholders_account_label", "plaid_account_id", "label_key", unique=True),
    )

    id = Column(Integer, primary_key=True)
    plaid_account_id = Column(Integer, ForeignKey("plaid_accounts.id"), nullable=False)
    label = Column(String, nullable=False)
    label_key = Column(String, nullable=False)
    payer_id = Column(Integer, ForeignKey("users.id"), nullable=True)
