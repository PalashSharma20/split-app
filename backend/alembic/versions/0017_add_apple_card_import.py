"""Track which Apple Card statement imported a transaction."""

from alembic import op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("transactions") as batch:
        batch.add_column(sa.Column("apple_card_owner_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("apple_cleared_on", sa.Date(), nullable=True))
        batch.create_foreign_key("fk_transactions_apple_card_owner", "users", ["apple_card_owner_id"], ["id"])
        batch.create_index("ix_transactions_apple_card_owner_id", ["apple_card_owner_id"])


def downgrade() -> None:
    with op.batch_alter_table("transactions") as batch:
        batch.drop_index("ix_transactions_apple_card_owner_id")
        batch.drop_constraint("fk_transactions_apple_card_owner", type_="foreignkey")
        batch.drop_column("apple_cleared_on")
        batch.drop_column("apple_card_owner_id")
