"""The UnderCover database: Supabase when DATABASE_URL is set, SQLite otherwise.

The handlers' decisions from data/evals/ are stored for the scoring only: no claim
operation reads them, and the agent never sees them.

Queries are SQLAlchemy Core text, written once for both. On Postgres our tables,
the agent's checkpoints included, live in the undercover schema, set as the
connection's search_path, so the queries need no schema name.
"""

import json
import os
from contextlib import AbstractContextManager
from functools import cache
from pathlib import Path
from typing import Any

from sqlalchemy import (
    Column,
    Connection,
    Double,
    Engine,
    Integer,
    MetaData,
    Table,
    Text,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.pool import NullPool

DATA = Path(__file__).parent.parent / "data"
SCHEMA = "undercover"
# The free plan allows 15 connections through the session pooler, across processes.
POOL_SIZE = 4
CHECKPOINT_TABLES = ["checkpoint_writes", "checkpoint_blobs", "checkpoints"]
# The queue agent's tables, before the dispatcher replaced it.
OLD_TABLES = ["todos", "runs"]

metadata = MetaData()
Table(
    "claims",
    metadata,
    Column("claim_id", Text, primary_key=True),
    Column("position", Integer),
    Column("status", Text),
    Column("record", Text),
    Column("attempts", Integer, server_default="0"),
    Column("started_at", Text),
    # Set on an evaluation's copy of a claim, which never shows in the queue.
    Column("evaluation_id", Integer),
)
for name, key in [("policies", "policy_id"), ("customers", "customer_id")]:
    Table(name, metadata, Column(key, Text, primary_key=True), Column("record", Text))
Table(
    "handlers",
    metadata,
    Column("handler_id", Text, primary_key=True),
    Column("record", Text),
    # A signed-in handler is found by the email on their token.
    Column("email", Text, unique=True),
)
Table(
    "decisions",
    metadata,
    Column("claim_id", Text, primary_key=True),
    Column("decision", Text),
    Column("payout", Double),
    Column("reason", Text),
    Column("policy_section", Text),
    Column("decided_at", Text),
    Column("signed_off_by", Text),
    Column("signed_off_at", Text),
    Column("paid_amount", Double),
    Column("paid_at", Text),
)
Table(
    "steps",
    metadata,
    Column("step_id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", Text),
    Column("at", Text),
    Column("text", Text),
)
Table(
    "agent_runs",
    metadata,
    Column("run_id", Integer, primary_key=True, autoincrement=True),
    Column("kind", Text),
    Column("n", Integer),
    Column("dataset", Text),
    Column("tiny", Integer),
    Column("model", Text),
    Column("reasoning_effort", Text),
    Column("status", Text),
    Column("started_at", Text),
    Column("finished_at", Text),
)
Table(
    "run_claims",
    metadata,
    Column("run_id", Integer),
    Column("position", Integer),
    Column("claim_id", Text),
)
Table(
    "model_calls",
    metadata,
    Column("call_id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", Text),
    Column("run_id", Integer),
    Column("at", Text),
    Column("input_tokens", Integer),
    Column("output_tokens", Integer),
    Column("cost", Double),
)
Table(
    "work_spans",
    metadata,
    Column("span_id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", Text),
    Column("run_id", Integer),
    Column("started_at", Text),
    Column("seconds", Double),
)

# The labelled sets, kept out of the queue, and the handlers' decisions on them,
# read only by the scoring.
Table(
    "eval_claims",
    metadata,
    Column("claim_id", Text, primary_key=True),
    Column("dataset", Text),
    Column("position", Integer),
    Column("tiny", Integer),
    Column("record", Text),
)
Table(
    "handler_decisions",
    metadata,
    Column("claim_id", Text, primary_key=True),
    Column("dataset", Text),
    Column("decision", Text),
    Column("payout", Double),
)

# Columns added since a table was first made, so older SQLite files keep their data.
ADDED_COLUMNS = [
    ("claims", "attempts INTEGER DEFAULT 0"),
    ("claims", "started_at TEXT"),
    ("claims", "evaluation_id INTEGER"),
    ("handlers", "email TEXT"),
]


def load(name: str) -> Any:
    """Read one of the JSON seed files."""
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def postgres_url() -> str | None:
    """DATABASE_URL for SQLAlchemy's psycopg driver, or None when it isn't set."""
    url = os.getenv("DATABASE_URL")
    if not url:
        return None
    return url.replace("postgresql://", "postgresql+psycopg://", 1).replace(
        "postgres://", "postgresql+psycopg://", 1
    )


@cache
def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        # FastAPI may open and close a request's connection on different threads.
        return create_engine(
            url, poolclass=NullPool, connect_args={"check_same_thread": False}
        )
    return create_engine(
        url,
        pool_size=POOL_SIZE,
        max_overflow=0,
        # Many claim agents at once wait for a connection rather than fail.
        pool_timeout=300,
        pool_pre_ping=True,
        connect_args={"options": f"-c search_path={SCHEMA}"},
    )


def engine() -> Engine:
    """Supabase when DATABASE_URL is set, else the SQLite file in UNDERCOVER_DB."""
    sqlite = f"sqlite:///{os.getenv('UNDERCOVER_DB', 'undercover.db')}"
    return make_engine(postgres_url() or sqlite)


def connect() -> AbstractContextManager[Connection]:
    """A connection in a transaction, committed when the block ends."""
    return engine().begin()


def init() -> None:
    """Create the tables, and seed them when empty, or when UNDERCOVER_RESET is set."""
    with connect() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
        if os.getenv("UNDERCOVER_RESET"):
            reset(conn)
        add_columns(conn)
        metadata.create_all(conn)
        if conn.execute(text("SELECT COUNT(*) FROM claims")).scalar() == 0:
            seed(conn)
        add_emails(conn)
        if conn.execute(text("SELECT COUNT(*) FROM eval_claims")).scalar() == 0:
            seed_evaluations(conn)


def reset(conn: Connection) -> None:
    """Drop our tables and the old ones, and clear the agent's checkpoints."""
    metadata.drop_all(conn)
    for table in OLD_TABLES:
        conn.execute(text(f"DROP TABLE IF EXISTS {table}"))
    existing = inspect(conn).get_table_names()
    for table in CHECKPOINT_TABLES:
        if table in existing:
            conn.execute(text(f"DELETE FROM {table}"))  # noqa: S608


def add_columns(conn: Connection) -> None:
    existing = inspect(conn)
    for table, column in ADDED_COLUMNS:
        if not existing.has_table(table):
            continue
        names = [c["name"] for c in existing.get_columns(table)]
        if column.split()[0] not in names:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column}"))


def add_emails(conn: Connection) -> None:
    """Give handlers seeded before sign-in their email, for finding who signed in."""
    conn.execute(
        text(
            "UPDATE handlers SET email = :email, record = :record"
            " WHERE handler_id = :handler_id AND email IS NULL"
        ),
        [
            {
                "handler_id": h["handler_id"],
                "email": h["email"],
                "record": json.dumps(h),
            }
            for h in load("handlers.json")
        ],
    )


def seed_evaluations(conn: Connection) -> None:
    """Store the two labelled sets and the handlers' decisions on them.

    The evaluation set is the queue's 25 claims; the held-out set is 25 more.
    """
    for dataset, claims, decisions in [
        ("evaluation", "claims.json", "evals/decisions.json"),
        ("held_out", "evals/held_out_claims.json", "evals/held_out_decisions.json"),
    ]:
        labels = {d["claim_id"]: d for d in load(decisions)}
        conn.execute(
            text(
                "INSERT INTO eval_claims (claim_id, dataset, position, tiny, record)"
                " VALUES (:claim_id, :dataset, :position, :tiny, :record)"
            ),
            [
                {
                    "claim_id": c["claim_id"],
                    "dataset": dataset,
                    "position": i,
                    "tiny": int(labels[c["claim_id"]]["tiny"]),
                    "record": json.dumps(c),
                }
                for i, c in enumerate(load(claims))
            ],
        )
        conn.execute(
            text(
                "INSERT INTO handler_decisions (claim_id, dataset, decision, payout)"
                " VALUES (:claim_id, :dataset, :decision, :payout)"
            ),
            [
                {
                    "dataset": dataset,
                    **{k: d[k] for k in ("claim_id", "decision", "payout")},
                }
                for d in labels.values()
            ],
        )


def seed(conn: Connection) -> None:
    """Fill the empty tables with the records in data/."""
    conn.execute(
        text(
            "INSERT INTO claims (claim_id, position, status, record, attempts)"
            " VALUES (:claim_id, :position, 'waiting', :record, 0)"
        ),
        [
            {"claim_id": c["claim_id"], "position": i, "record": json.dumps(c)}
            for i, c in enumerate(load("claims.json"))
        ],
    )
    for table, key, name in [
        ("policies", "policy_id", "policies.json"),
        ("customers", "customer_id", "customers.json"),
    ]:
        conn.execute(
            text(f"INSERT INTO {table} VALUES (:key, :record)"),  # noqa: S608
            [{"key": r[key], "record": json.dumps(r)} for r in load(name)],
        )
    conn.execute(
        text(
            "INSERT INTO handlers (handler_id, record, email)"
            " VALUES (:handler_id, :record, :email)"
        ),
        [
            {
                "handler_id": h["handler_id"],
                "record": json.dumps(h),
                "email": h["email"],
            }
            for h in load("handlers.json")
        ],
    )


if __name__ == "__main__":
    # npm run seed: rebuild everything from data/.
    os.environ["UNDERCOVER_RESET"] = "1"
    init()
