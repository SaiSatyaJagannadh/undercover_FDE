"""The UnderCover database: SQLite, seeded from data/."""

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

DATA = Path(__file__).parent.parent / "data"

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY, position INTEGER, status TEXT, record TEXT,
    attempts INTEGER DEFAULT 0, started_at TEXT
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
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT, cap INTEGER, started_at TEXT,
    finished_at TEXT, summary TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS todos (
    run_id INTEGER, position INTEGER, claim_id TEXT, text TEXT, status TEXT
);
"""

TABLES = [
    "claims",
    "policies",
    "customers",
    "handlers",
    "decisions",
    "steps",
    "runs",
    "todos",
]


# Columns added since a table was first made, so older databases keep their data.
ADDED_COLUMNS = [
    ("claims", "attempts INTEGER DEFAULT 0"),
    ("claims", "started_at TEXT"),
    ("runs", "updated_at TEXT"),
]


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
    """Create the tables, and seed them when empty, or when UNDERCOVER_RESET is set."""
    with connect() as conn:
        if os.getenv("UNDERCOVER_RESET"):
            for table in TABLES:
                conn.execute(f"DROP TABLE IF EXISTS {table}")
        for table, column in ADDED_COLUMNS:
            columns = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
            if columns and column.split()[0] not in columns:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
        conn.executescript(SCHEMA)
        if conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 0:
            seed(conn)
    conn.close()


def seed(conn: sqlite3.Connection) -> None:
    """Fill the empty tables with the records in data/, leaving out the evals."""
    conn.executemany(
        "INSERT INTO claims VALUES (?, ?, 'waiting', ?, 0, NULL)",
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
