"""The UnderCover database: SQLite, seeded from data/."""

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

DATA = Path(__file__).parent.parent / "data"

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY, position INTEGER, status TEXT, record TEXT
);
CREATE TABLE IF NOT EXISTS policies (policy_id TEXT PRIMARY KEY, record TEXT);
CREATE TABLE IF NOT EXISTS customers (customer_id TEXT PRIMARY KEY, record TEXT);
CREATE TABLE IF NOT EXISTS handlers (handler_id TEXT PRIMARY KEY, record TEXT);
CREATE TABLE IF NOT EXISTS decisions (
    claim_id TEXT PRIMARY KEY, decision TEXT, payout REAL, reason TEXT,
    policy_section TEXT, decided_at TEXT, signed_off_by TEXT, signed_off_at TEXT,
    paid_amount REAL, paid_at TEXT
);
CREATE TABLE IF NOT EXISTS steps (
    step_id INTEGER PRIMARY KEY AUTOINCREMENT, claim_id TEXT, at TEXT, text TEXT
);
"""

TABLES = ["claims", "policies", "customers", "handlers", "decisions", "steps"]


def load(name: str) -> Any:
    """Read one of the JSON seed files."""
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def connect() -> sqlite3.Connection:
    """Open the database named in UNDERCOVER_DB, or undercover.db by default."""
    # FastAPI may open and close a request's connection on different threads.
    conn = sqlite3.connect(
        os.getenv("UNDERCOVER_DB", "undercover.db"), check_same_thread=False
    )
    conn.row_factory = sqlite3.Row
    return conn


def init() -> None:
    """Create the tables, and seed them when empty or when UNDERCOVER_RESET is set."""
    with connect() as conn:
        conn.executescript(SCHEMA)
        empty = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 0
        if empty or os.getenv("UNDERCOVER_RESET"):
            seed(conn)
    conn.close()


def seed(conn: sqlite3.Connection) -> None:
    """Replace every table's rows with the records in data/, leaving out the evals."""
    for table in TABLES:
        conn.execute(f"DELETE FROM {table}")  # noqa: S608
    conn.executemany(
        "INSERT INTO claims VALUES (?, ?, 'waiting', ?)",
        [(c["claim_id"], i, json.dumps(c)) for i, c in enumerate(load("claims.json"))],
    )
    for table, key, name in [
        ("policies", "policy_id", "policies.json"),
        ("customers", "customer_id", "customers.json"),
        ("handlers", "handler_id", "handlers.json"),
    ]:
        conn.executemany(
            f"INSERT INTO {table} VALUES (?, ?)",  # noqa: S608
            [(r[key], json.dumps(r)) for r in load(name)],
        )
