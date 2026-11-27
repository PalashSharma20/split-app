import unittest
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import RecurringExpense, SplitType, Transaction, User
from app.routes.transaction_routes import last_transaction_date


class LastAmexDateTest(unittest.TestCase):
    def setUp(self) -> None:
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine)()
        self.user = User(email="user@example.com", amex_account_number="-1")
        self.db.add(self.user)
        self.db.flush()

    def tearDown(self) -> None:
        self.db.close()

    def add_transaction(self, reference: str, tx_date: date, **kwargs) -> Transaction:
        tx = Transaction(
            amex_reference=reference,
            date=tx_date,
            description_raw=reference,
            description_normalized=reference,
            merchant_key=reference,
            amount="10.00",
            uploaded_by=self.user.id,
            synced=True,
            **kwargs,
        )
        self.db.add(tx)
        self.db.commit()
        return tx

    def test_custom_and_recurring_expenses_do_not_set_latest_amex_date(self) -> None:
        amex_date = date(2026, 8, 20)
        self.add_transaction("amex", amex_date, account_number="-1", is_custom=False)
        self.add_transaction("custom", date(2026, 9, 10), is_custom=True)
        recurring = RecurringExpense(
            description="WiFi",
            amount="75.00",
            start_date=date(2026, 9, 11),
            cadence="monthly",
            payer_id=self.user.id,
            split_type=SplitType.equal,
        )
        self.db.add(recurring)
        self.db.flush()
        self.add_transaction(
            "recurring",
            date(2026, 9, 11),
            is_custom=False,
            recurring_expense_id=recurring.id,
        )

        result = last_transaction_date(self.db, self.user)

        self.assertEqual(result["date"], amex_date.isoformat())

    def test_no_amex_history_returns_no_date(self) -> None:
        self.add_transaction("custom", date(2026, 9, 10), is_custom=True)

        result = last_transaction_date(self.db, self.user)

        self.assertIsNone(result["date"])


if __name__ == "__main__":
    unittest.main()
