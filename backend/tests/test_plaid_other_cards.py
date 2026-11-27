import unittest
from datetime import date, timedelta
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import PlaidAccount, PlaidItem, SplitType, Transaction, User
from app.routes.plaid_routes import (
    CardExchangeRequest,
    CardSetup,
    card_connections,
    configure_cards,
    create_card_link_token,
    exchange_card_token,
    plaid_status,
    reconnect_cards,
    reconnect_amex,
    sync_cards,
)
from app.routes.transaction_routes import _calculate_balance, last_transaction_date, list_unsynced
from app.schemas import ConfirmRequest
from app.services.expenses import confirm_expense


class OtherPlaidCardsTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.user = User(email="first@example.com", amex_account_number="-12345")
        self.other = User(email="second@example.com", amex_account_number="-67890")
        self.db.add_all([self.user, self.other])
        self.db.commit()
        self.start = date.today() - timedelta(days=14)

    def exchange(self, owner, bank="bofa"):
        with patch("app.routes.plaid_routes.plaid_post", side_effect=[
            {"access_token": "secret", "item_id": f"{bank}-{owner.id}"},
            {"item": {"institution_name": "Bank of America"}},
            {"accounts": [
                {"account_id": f"card-{owner.id}", "name": "Visa", "mask": "0123", "type": "credit", "subtype": "credit card"},
                {"account_id": f"other-card-{owner.id}", "name": "Mastercard", "type": "credit", "subtype": "credit card"},
                {"account_id": f"checking-{owner.id}", "name": "Checking", "type": "depository", "subtype": "checking"},
            ]},
        ]):
            return exchange_card_token(CardExchangeRequest(bank=bank, public_token="public"), self.db, owner)

    def test_each_user_can_link_the_same_bank(self):
        first = self.exchange(self.user)
        second = self.exchange(self.other)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(len(first["accounts"]), 2)
        self.assertTrue(all(not account["selected"] for account in first["accounts"]))
        from_first = card_connections(self.db, self.user)
        from_second = card_connections(self.db, self.other)
        self.assertEqual([row["id"] for row in from_first], [first["id"], second["id"]])
        self.assertEqual([row["id"] for row in from_second], [first["id"], second["id"]])
        self.assertEqual([row["mine"] for row in from_first], [True, False])
        self.assertEqual([row["mine"] for row in from_second], [False, True])
        self.assertEqual(from_second[0]["accounts"], [])
        self.assertFalse(plaid_status(self.db, self.user)["connected"])
        with self.assertRaises(HTTPException) as error:
            reconnect_cards(first["id"], self.db, self.other)
        self.assertEqual(error.exception.status_code, 404)
        with self.assertRaises(HTTPException) as error:
            configure_cards(first["id"], CardSetup(import_from=self.start, account_ids=[first["accounts"][0]["id"]]), self.db, self.other)
        self.assertEqual(error.exception.status_code, 404)
        with self.assertRaises(HTTPException) as error:
            self.exchange(self.user)
        self.assertEqual(error.exception.status_code, 409)
        with patch("app.routes.plaid_routes.plaid_post", return_value={"link_token": "link"}) as plaid:
            self.assertEqual(reconnect_cards(first["id"], self.db, self.user), {"link_token": "link"})
        self.assertEqual(plaid.call_args.args[1]["access_token"], "secret")
        self.assertNotIn("products", plaid.call_args.args[1])

    def test_link_uses_plaid_institution_and_keeps_discover_under_capital_one(self):
        with patch("app.routes.plaid_routes.plaid_post", return_value={"link_token": "link"}) as plaid:
            self.assertEqual(create_card_link_token(db=self.db, current_user=self.user), {"link_token": "link"})
        self.assertEqual(plaid.call_args.args[1]["account_filters"], {"credit": {"account_subtypes": ["credit card"]}})
        with patch("app.routes.plaid_routes.plaid_post", side_effect=[
            {"access_token": "secret", "item_id": "capital-one"},
            {"item": {"institution_name": "Capital One"}},
            {"accounts": [
                {"account_id": "savor", "name": "Savor", "type": "credit", "subtype": "credit card"},
                {"account_id": "discover", "name": "Discover", "type": "credit", "subtype": "credit card"},
            ]},
        ]):
            result = exchange_card_token(CardExchangeRequest(public_token="public"), self.db, self.user)
        self.assertEqual(result["bank"], "capital_one")
        self.assertEqual([account["name"] for account in result["accounts"]], ["Savor", "Discover"])
        with patch("app.routes.plaid_routes.plaid_post") as plaid:
            with self.assertRaises(HTTPException) as error:
                exchange_card_token(
                    CardExchangeRequest(public_token="duplicate", institution_name="Capital One"), self.db, self.user,
                )
        self.assertEqual(error.exception.status_code, 409)
        plaid.assert_not_called()

    def test_amex_uses_shared_connection_and_only_owner_can_reconnect(self):
        with patch("app.routes.plaid_routes.plaid_post", side_effect=[
            {"access_token": "secret", "item_id": "amex"},
            {"item": {"institution_name": "American Express"}},
            {"accounts": [{"account_id": "shared", "name": "AMEX", "type": "credit", "subtype": "credit card"}]},
        ]):
            result = exchange_card_token(CardExchangeRequest(public_token="public"), self.db, self.user)
        self.assertEqual(result, {"bank": "amex"})
        item = self.db.query(PlaidItem).one()
        item.cursor = "existing-cursor"
        self.db.commit()
        self.assertTrue(plaid_status(self.db, self.other)["connected"])
        self.assertFalse(plaid_status(self.db, self.other)["can_reconnect_amex"])
        self.assertTrue(plaid_status(self.db, self.user)["can_reconnect_amex"])
        with self.assertRaises(HTTPException):
            reconnect_amex(self.db, self.other)
        with patch("app.routes.plaid_routes.plaid_post", return_value={"link_token": "retry"}) as plaid:
            self.assertEqual(reconnect_amex(self.db, self.user), {"link_token": "retry"})
        self.assertEqual(plaid.call_args.args[1]["access_token"], "secret")
        self.assertNotIn("products", plaid.call_args.args[1])
        self.assertEqual(item.cursor, "existing-cursor")

    def test_selected_cards_sync_independently_and_do_not_affect_amex(self):
        first = self.exchange(self.user)
        second = self.exchange(self.other)
        connection_id = first["id"]
        card_id = first["accounts"][0]["id"]
        configure_cards(connection_id, CardSetup(import_from=self.start, account_ids=[card_id]), self.db, self.user)

        def row(transaction_id, **extra):
            return {
                "transaction_id": transaction_id, "account_id": f"card-{self.user.id}",
                "date": self.start.isoformat(), "amount": "20.00", "name": "Cafe", "iso_currency_code": "USD",
                **extra,
            }

        page = {"added": [
            row("selected"), row("refund", amount="-4.00"),
            row("older", date=(self.start - timedelta(days=1)).isoformat()),
            row("other-card", account_id=f"other-card-{self.user.id}"),
            row("payment", personal_finance_category={"detailed": "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"}),
        ], "next_cursor": "first-sync"}
        with patch("app.routes.plaid_routes._transaction_pages", return_value=[page]):
            result = sync_cards(connection_id, self.db, self.other)
        self.assertEqual((result["inserted"], result["skipped"]), (2, 3))
        self.assertIsNone(self.db.get(PlaidItem, second["id"]).cursor)
        self.assertTrue(self.db.get(PlaidAccount, card_id).active)

        with patch("app.routes.plaid_routes._transaction_pages", return_value=[dict(page, next_cursor="next")]) as pages:
            self.assertEqual(sync_cards(connection_id, self.db, self.user)["inserted"], 0)
        self.assertEqual(pages.call_args.args[1], "first-sync")
        self.assertEqual(self.db.query(Transaction).count(), 2)
        pending = list_unsynced(self.db, self.user)
        self.assertEqual({row.source for row in pending}, {"bofa"})
        self.assertTrue(all(row.you_paid for row in pending))
        for transaction in pending:
            confirm_expense(self.db, transaction.id, ConfirmRequest(split_type=SplitType.equal), self.user)
        self.db.commit()
        balance = _calculate_balance(self.db, self.user, generate=False)
        self.assertEqual((balance.settlement_amount, balance.your_amex_total, balance.other_amex_total), (8, 0, 0))
        self.assertIsNone(last_transaction_date(self.db, self.user)["date"])
