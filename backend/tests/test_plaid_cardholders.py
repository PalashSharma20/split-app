import unittest
from datetime import date
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import PlaidAccount, PlaidItem, Transaction, User
from app.routes.plaid_routes import (
    PayerRequest,
    discover_cardholders,
    map_cardholder_payer,
    sync_transactions,
)


class PlaidCardholderTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.user = User(email="first@example.com")
        self.other = User(email="second@example.com")
        self.db.add_all([self.user, self.other])
        self.db.flush()
        self.item = PlaidItem(connected_by=self.user.id, item_id="item", access_token_encrypted="token")
        self.db.add(self.item)
        self.db.flush()
        self.db.add(PlaidAccount(
            plaid_item_id=self.item.id, account_id="shared", name="AMEX",
            account_type="credit", payer_id=self.user.id,
        ))
        self.db.commit()

    def page(self, *owners):
        return {
            "added": [
                {"transaction_id": str(index), "account_id": "shared", "date": "2026-11-27",
                 "amount": 10, "name": "Purchase", "account_owner": owner}
                for index, owner in enumerate(owners)
            ],
            "next_cursor": "next",
        }

    def discover_and_assign(self):
        with patch("app.routes.plaid_routes._transaction_pages", return_value=[self.page("First", "Second")]):
            result = discover_cardholders(self.db, self.user)
        self.assertIsNone(self.item.cursor)
        holders = result["accounts"][0]["cardholders"]
        map_cardholder_payer(holders[0]["id"], PayerRequest(payer="you"), db=self.db, current_user=self.user)
        map_cardholder_payer(holders[1]["id"], PayerRequest(payer="other"), db=self.db, current_user=self.user)

    def test_assigns_two_cardholders_on_one_credit_account(self):
        self.discover_and_assign()
        with patch("app.routes.plaid_routes._transaction_pages", return_value=[self.page(" first ", "SECOND")]):
            self.assertEqual(sync_transactions(self.db, self.user)["inserted"], 2)
        rows = self.db.query(Transaction).order_by(Transaction.plaid_transaction_id).all()
        self.assertEqual([row.payer_id for row in rows], [self.user.id, self.other.id])
        self.assertEqual(self.item.cursor, "next")

    def test_discovers_unique_name_and_card_suffix_matches(self):
        self.user.display_name = "First Person"
        self.user.amex_account_number = "-12345"
        self.other.display_name = "Second Person"
        self.other.amex_account_number = "-67890"
        self.db.commit()
        page = self.page("FIRST PERSON •12345", "Second Person 7890", "First Person 67890", "Second Person")
        with patch("app.routes.plaid_routes._transaction_pages", return_value=[page]):
            result = discover_cardholders(self.db, self.user)
        holders = {row["label"]: row for row in result["accounts"][0]["cardholders"]}
        self.assertEqual(holders["FIRST PERSON •12345"]["payer"], "you")
        self.assertEqual(holders["Second Person 7890"]["payer"], "other")
        self.assertIsNone(holders["First Person 67890"]["payer"])
        self.assertIsNone(holders["Second Person"]["payer"])

        map_cardholder_payer(
            holders["FIRST PERSON •12345"]["id"], PayerRequest(payer="other"),
            db=self.db, current_user=self.user,
        )
        with patch("app.routes.plaid_routes._transaction_pages", return_value=[page]):
            result = discover_cardholders(self.db, self.user)
        holders = {row["label"]: row for row in result["accounts"][0]["cardholders"]}
        self.assertEqual(holders["FIRST PERSON •12345"]["payer"], "other")

    def test_first_sync_skips_csv_dates_before_checking_cardholder(self):
        self.discover_and_assign()
        self.db.add(Transaction(
            amex_reference="csv", date=date(2026, 11, 27), description_raw="CSV purchase",
            description_normalized="CSV purchase", merchant_key="csv", amount=10, is_custom=False,
        ))
        self.db.commit()
        with patch("app.routes.plaid_routes._transaction_pages", return_value=[self.page(None)]):
            result = sync_transactions(self.db, self.user)
        self.assertEqual((result["inserted"], result["skipped"]), (0, 1))
        self.assertEqual(self.db.query(Transaction).count(), 1)

    def test_unknown_or_missing_label_cannot_fall_back_to_account_owner(self):
        self.discover_and_assign()
        for label in ("Unknown", None):
            with self.subTest(label=label):
                with patch("app.routes.plaid_routes._transaction_pages", return_value=[self.page("First", label)]):
                    with self.assertRaises(HTTPException) as result:
                        sync_transactions(self.db, self.user)
                self.assertEqual(result.exception.status_code, 409)
                self.db.rollback()
                self.assertEqual(self.db.query(Transaction).count(), 0)
                self.assertIsNone(self.item.cursor)
