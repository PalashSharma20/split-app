"""Add Plaid connections and transaction identifiers.

Revision ID: 0015
Revises: 0014
"""
from alembic import op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plaid_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("connected_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("item_id", sa.String(), nullable=False),
        sa.Column("access_token_encrypted", sa.String(), nullable=False),
        sa.Column("cursor", sa.String(), nullable=True),
        sa.Column("institution_name", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_plaid_items_item_id", "plaid_items", ["item_id"], unique=True)
    op.create_table(
        "plaid_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("plaid_item_id", sa.Integer(), sa.ForeignKey("plaid_items.id"), nullable=False),
        sa.Column("account_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("official_name", sa.String(), nullable=True),
        sa.Column("mask", sa.String(), nullable=True),
        sa.Column("account_type", sa.String(), nullable=True),
        sa.Column("subtype", sa.String(), nullable=True),
        sa.Column("payer_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_plaid_accounts_account_id", "plaid_accounts", ["account_id"], unique=True)
    with op.batch_alter_table("transactions") as batch_op:
        batch_op.add_column(sa.Column("plaid_transaction_id", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("plaid_account_id", sa.String(), nullable=True))
        batch_op.create_index("ix_transactions_plaid_transaction_id", ["plaid_transaction_id"], unique=True)
        batch_op.create_index("ix_transactions_plaid_account_id", ["plaid_account_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("transactions") as batch_op:
        batch_op.drop_index("ix_transactions_plaid_account_id")
        batch_op.drop_index("ix_transactions_plaid_transaction_id")
        batch_op.drop_column("plaid_account_id")
        batch_op.drop_column("plaid_transaction_id")
    op.drop_table("plaid_accounts")
    op.drop_table("plaid_items")
