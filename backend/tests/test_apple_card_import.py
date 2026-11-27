import unittest
from datetime import date

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import SplitType, Transaction, User
from app.routes.apple_card_routes import AppleImport, AppleRow, apple_card_status, import_apple_card
from app.routes.transaction_routes import _calculate_balance, last_transaction_date, list_unsynced
from app.schemas import ConfirmRequest
from app.services.expenses import confirm_expense


class AppleCardImportTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.first = User(email="first@example.com", display_name="First Person")
        self.second = User(email="second@example.com", display_name="Second Person")
        self.db.add_all([self.first, self.second])
        self.db.commit()
        self.row = AppleRow(
            date=date(2026, 11, 1), cleared_on=date(2026, 11, 3),
            description="Coffee", merchant="Coffee", amount="12.34",
        )

    def test_import_is_idempotent_and_keeps_distinct_owners(self):
        body = AppleImport(owner_id=self.first.id, purchased_by="First Person", rows=[self.row, self.row])
        self.assertEqual(import_apple_card(body, self.db, self.first), {"inserted": 2, "duplicates": 0})
        self.assertEqual(import_apple_card(body, self.db, self.first), {"inserted": 0, "duplicates": 2})
        second = AppleImport(owner_id=self.second.id, purchased_by="Second Person", rows=[self.row])
        self.assertEqual(import_apple_card(second, self.db, self.first), {"inserted": 1, "duplicates": 0})
        transactions = self.db.query(Transaction).order_by(Transaction.id).all()
        self.assertEqual([tx.payer_id for tx in transactions], [self.first.id, self.first.id, self.second.id])
        self.assertTrue(all(not tx.synced for tx in transactions))
        statuses = apple_card_status(self.db, self.first)
        self.assertEqual([account["latest_cleared_on"] for account in statuses], [date(2026, 11, 3)] * 2)

    def test_rejects_a_statement_assigned_to_the_wrong_known_owner(self):
        body = AppleImport(owner_id=self.second.id, purchased_by="first person", rows=[self.row])
        with self.assertRaises(HTTPException) as error:
            import_apple_card(body, self.db, self.first)
        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(self.db.query(Transaction).count(), 0)

    def test_reviewed_apple_card_expenses_only_affect_shared_balance(self):
        body = AppleImport(owner_id=self.first.id, rows=[self.row])
        import_apple_card(body, self.db, self.first)
        pending = list_unsynced(self.db, self.first)
        self.assertEqual(pending[0].source, "apple_card")
        self.assertEqual(_calculate_balance(self.db, self.first, generate=False).settlement_amount, 0)

        confirm_expense(self.db, pending[0].id, ConfirmRequest(split_type=SplitType.equal), self.first)
        self.db.commit()
        balance = _calculate_balance(self.db, self.first, generate=False)
        self.assertEqual(balance.settlement_amount, 6.17)
        self.assertEqual((balance.your_amex_total, balance.other_amex_total), (0, 0))
        self.assertIsNone(last_transaction_date(self.db, self.first)["date"])
