"""Add Plaid cardholder mappings."""

from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plaid_cardholders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("plaid_account_id", sa.Integer(), sa.ForeignKey("plaid_accounts.id"), nullable=False),
        sa.Column("label", sa.String(), nullable=False),
        sa.Column("label_key", sa.String(), nullable=False),
        sa.Column("payer_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
    )
    op.create_index(
        "ix_plaid_cardholders_account_label", "plaid_cardholders",
        ["plaid_account_id", "label_key"], unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_plaid_cardholders_account_label", table_name="plaid_cardholders")
    op.drop_table("plaid_cardholders")
