"""Track non-AMEX Plaid connections and the origin of their purchases."""

from alembic import op
import sqlalchemy as sa

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("plaid_items", sa.Column("card_bank", sa.String(), nullable=True))
    op.add_column("plaid_items", sa.Column("import_from", sa.Date(), nullable=True))
    op.add_column("transactions", sa.Column("plaid_card_bank", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("transactions", "plaid_card_bank")
    op.drop_column("plaid_items", "import_from")
    op.drop_column("plaid_items", "card_bank")
