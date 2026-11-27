"""Stream a copy of the Fly ledger into a fresh local SQLite database."""

import argparse
import base64
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import sys

import sqlalchemy as sa
from cryptography.fernet import Fernet

from app.database import Base, engine

LEDGER_TABLES = ("users", "recurring_expenses", "transactions", "split_history", "settlements")
PLAID_TABLES = ("plaid_items", "plaid_accounts", "plaid_cardholders")


def export_snapshot(local_key):
    if engine.dialect.name != "postgresql":
        raise SystemExit("Snapshots must be read from PostgreSQL.")
    tables = LEDGER_TABLES + (PLAID_TABLES if local_key else ())
    snapshot = {}
    with engine.connect() as db, db.begin():
        db.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        metadata = sa.MetaData()
        for name in tables:
            table = sa.Table(name, metadata, autoload_with=db, resolve_fks=False)
            snapshot[name] = [dict(row) for row in db.execute(sa.select(table)).mappings()]
    if local_key:
        from app.utils.plaid import decrypt_access_token

        target = Fernet(base64.urlsafe_b64encode(sha256(local_key.encode()).digest()))
        for item in snapshot["plaid_items"]:
            plaintext = decrypt_access_token(item["access_token_encrypted"])
            item["access_token_encrypted"] = target.encrypt(plaintext.encode()).decode()
    json.dump(snapshot, sys.stdout, default=str)


def _typed_row(table, raw):
    row = {key: value for key, value in raw.items() if key in table.c}
    for key, value in row.items():
        if value is None:
            continue
        field_type = table.c[key].type
        if isinstance(field_type, sa.DateTime):
            row[key] = datetime.fromisoformat(value)
        elif isinstance(field_type, sa.Date):
            row[key] = date.fromisoformat(value)
    return row


def restore_snapshot(live_plaid):
    import app.models  # noqa: F401

    if engine.dialect.name != "sqlite" or not Path(engine.url.database).is_absolute():
        raise SystemExit("Restore requires an explicit local SQLite path.")
    snapshot = json.load(sys.stdin)
    names = LEDGER_TABLES + (PLAID_TABLES if live_plaid else ())
    if set(snapshot) != set(names):
        raise SystemExit("Snapshot does not contain the requested tables.")
    with engine.begin() as db:
        db.exec_driver_sql("PRAGMA foreign_keys=ON")
        for name in names:
            table = Base.metadata.tables[name]
            if db.execute(sa.select(table.c.id).limit(1)).first() is not None:
                raise SystemExit("Restore refused: destination is not empty.")
            rows = [_typed_row(table, row) for row in snapshot[name]]
            if rows:
                db.execute(sa.insert(table), rows)
    print(f"Restored {len(snapshot['transactions'])} transactions into the isolated local database.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["export", "restore"])
    parser.add_argument("--local-key")
    parser.add_argument("--live-plaid", action="store_true")
    args = parser.parse_args()
    if args.mode == "export":
        export_snapshot(args.local_key)
    else:
        restore_snapshot(args.live_plaid)
