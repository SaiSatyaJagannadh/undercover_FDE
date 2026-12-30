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
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

import yaml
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
# Data governance's files, read only while seeding.
CONTEXT = Path(__file__).parent.parent / "context"
INSTRUCTIONS = Path(__file__).parent / "instructions"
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
    # When a resume working a sent-back claim last told the app it was still at it.
    Column("resume_heard_at", Text),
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
    # The approval limit when the decision was recorded.
    Column("approval_limit", Double),
    # Why the Gateway refused the agent's payment, which then waits for a sign-off.
    Column("payment_refused", Text),
    # Claims manual section 14: an approval's calculation, as JSON, who or what
    # made the decision, and the manual's version in force (section 13).
    Column("calculation", Text),
    Column("decided_by", Text),
    Column("manual_version", Text),
)
# Each decision a handler sent back, with the note saying what to look at again.
Table(
    "sent_backs",
    metadata,
    Column("sent_back_id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", Text),
    # The decision as it was sent back, as JSON.
    Column("decision", Text),
    Column("note", Text),
    Column("sent_back_by", Text),
    Column("sent_back_at", Text),
)
# The latest payout calculation on each claim, for the attempt it was worked out in.
Table(
    "calculations",
    metadata,
    Column("claim_id", Text, primary_key=True),
    Column("attempt", Integer),
    Column("record", Text),
)
Table(
    "steps",
    metadata,
    Column("step_id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", Text),
    Column("at", Text),
    Column("text", Text),
    # step, tool_call, lookup, memory or refusal, and its detail as JSON.
    Column("kind", Text),
    Column("detail", Text),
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
    # The version of the claim agent's configuration the run used.
    Column("version", Integer),
    # Set on an improvement round's evaluations, and when its limit cut one short.
    Column("round_id", Integer),
    Column("cut_short", Integer, server_default="0"),
    # Why a run stopped, and when the agent last said it was still at work.
    Column("stopped_why", Text),
    Column("heard_at", Text),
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
    # For the judge, and for the improver's view of the evaluation set.
    Column("reason", Text),
    Column("reference", Text),
)
# The judge's grade on each claim of an evaluation, with what the call cost.
Table(
    "judgements",
    metadata,
    Column("claim_id", Text, primary_key=True),
    Column("run_id", Integer),
    Column("grade", Double),
    Column("letter", Text),
    Column("same_grounds", Double),
    Column("same_section", Double),
    Column("cost", Double),
)

# The claim agent's configuration in versions; the current version is the newest kept.
Table(
    "config_versions",
    metadata,
    Column("version", Integer, primary_key=True),
    Column("instructions", Text),
    Column("model", Text),
    Column("reasoning_effort", Text),
    Column("reason", Text),
    Column("proposed_by", Text),
    Column("approved_by", Text),
    Column("created_at", Text),
    # kept, rolled_back, or null while it is under test.
    Column("verdict", Text),
)
# The improver's recipe in versions; the newest is the one a round follows.
Table(
    "recipes",
    metadata,
    Column("version", Integer, primary_key=True),
    Column("recipe", Text),
    Column("reason", Text),
    Column("proposed_by", Text),
    Column("approved_by", Text),
    Column("created_at", Text),
)
# The improver's rounds: where each has got to, what it tried and what it cost.
Table(
    "rounds",
    metadata,
    Column("round_id", Integer, primary_key=True, autoincrement=True),
    Column("thread_id", Text),
    # first_evaluations, improving, waiting_for_change, evaluating, verdict,
    # waiting_for_recipe, finished or stopped.
    Column("stage", Text),
    Column("evaluations_done", Integer, server_default="0"),
    Column("recipe_version", Integer),
    Column("base_version", Integer),
    # The settings as they stood when the round started.
    Column("settings", Text),
    Column("version_tried", Integer),
    Column("reason", Text),
    Column("before", Text),
    Column("after", Text),
    Column("verdict", Text),
    Column("why", Text),
    # A proposal waiting for a handler, as JSON, and the handler's review of the
    # last one, which the agent carries the round on from.
    Column("proposal", Text),
    Column("review", Text),
    # When the round started its latest stretch of work or the agent last said it
    # was still at it.
    Column("heard_at", Text),
    Column("improver_cost", Double, server_default="0"),
    Column("started_by", Text),
    Column("started_at", Text),
    Column("finished_at", Text),
)
# What happened in a round, and who approved or rejected what and when.
Table(
    "round_events",
    metadata,
    Column("event_id", Integer, primary_key=True, autoincrement=True),
    Column("round_id", Integer),
    Column("at", Text),
    Column("kind", Text),
    Column("text", Text),
    Column("handler_id", Text),
)

# The platform's settings, each a JSON value, and who changed them and when.
Table(
    "settings", metadata, Column("name", Text, primary_key=True), Column("value", Text)
)
Table(
    "settings_changes",
    metadata,
    Column("change_id", Integer, primary_key=True, autoincrement=True),
    Column("name", Text),
    Column("value", Text),
    Column("handler_id", Text),
    Column("at", Text),
)

# The policy wording and the claims manual, with the version each is in force at.
Table(
    "documents",
    metadata,
    Column("document", Text, primary_key=True),
    Column("version", Text),
    Column("text", Text),
)
# The plans, add-ons and the benefits the deductible applies to, for the payout.
Table(
    "payout_rules",
    metadata,
    Column("name", Text, primary_key=True),
    Column("record", Text),
)
# The Copilot's conversations, each its handler's own, with where its turn stands:
# idle, working, waiting (for a confirmation) or failed.
Table(
    "conversations",
    metadata,
    Column("conversation_id", Text, primary_key=True),
    Column("handler_id", Text),
    Column("title", Text),
    Column("status", Text),
    Column("created_at", Text),
    # When the turn started or its confirmation was answered.
    Column("turn_started_at", Text),
)
# What the sidebar shows: the handler's messages, the Copilot's cards and answers.
Table(
    "copilot_steps",
    metadata,
    Column("step_id", Integer, primary_key=True, autoincrement=True),
    Column("conversation_id", Text),
    Column("at", Text),
    # message, answer, tool, memory, confirmation or error, and its detail as JSON.
    Column("kind", Text),
    Column("text", Text),
    Column("detail", Text),
    # working, done, refused, failed or waiting.
    Column("state", Text),
    Column("seconds", Double),
)
# One row, which the app updates first in the transaction that checks nothing is
# going before it starts work, so two starts at the same moment wait their turn.
Table("work_slot", metadata, Column("slot_id", Integer, primary_key=True))
# Columns added since a table was first made, so older SQLite files keep their data.
ADDED_COLUMNS = [
    ("claims", "attempts INTEGER DEFAULT 0"),
    ("claims", "started_at TEXT"),
    ("claims", "evaluation_id INTEGER"),
    ("claims", "resume_heard_at TEXT"),
    ("handlers", "email TEXT"),
    ("decisions", "approval_limit DOUBLE PRECISION"),
    ("decisions", "payment_refused TEXT"),
    ("decisions", "calculation TEXT"),
    ("steps", "kind TEXT"),
    ("steps", "detail TEXT"),
    ("decisions", "decided_by TEXT"),
    ("decisions", "manual_version TEXT"),
    ("agent_runs", "version INTEGER"),
    ("agent_runs", "round_id INTEGER"),
    ("agent_runs", "cut_short INTEGER DEFAULT 0"),
    ("agent_runs", "stopped_why TEXT"),
    ("agent_runs", "heard_at TEXT"),
    ("rounds", "review TEXT"),
    ("rounds", "heard_at TEXT"),
    ("handler_decisions", "reason TEXT"),
    ("handler_decisions", "reference TEXT"),
]


def load(name: str) -> Any:
    """Read one of the JSON seed files."""
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def both(name: str) -> list[Any]:
    """A seed file's records, then the security team's beside them."""
    return [*load(name), *load(f"security/{name}")]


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
    options = {"options": f"-c search_path={SCHEMA}"}
    if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
        # Lambda runs a copy of the app for each request at once: a connection
        # for each request through the transaction pooler, which can't prepare.
        return create_engine(
            url, poolclass=NullPool, connect_args={**options, "prepare_threshold": None}
        )
    return create_engine(
        url,
        pool_size=POOL_SIZE,
        max_overflow=0,
        # Many claim agents at once wait for a connection rather than fail.
        pool_timeout=300,
        pool_pre_ping=True,
        connect_args=options,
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
        if conn.execute(text("SELECT COUNT(*) FROM config_versions")).scalar() == 0:
            seed_versions(conn)
        if conn.execute(text("SELECT COUNT(*) FROM settings")).scalar() == 0:
            seed_settings(conn)
        if conn.execute(text("SELECT COUNT(*) FROM work_slot")).scalar() == 0:
            conn.execute(text("INSERT INTO work_slot (slot_id) VALUES (1)"))
        # A database seeded before the context layer gets its plans and documents.
        if conn.execute(text("SELECT COUNT(*) FROM payout_rules")).scalar() == 0:
            seed_context(conn)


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


def seed_versions(conn: Connection) -> None:
    """Version 1 of the configuration, the claim agent as it was, and of the recipe."""
    instructions = (INSTRUCTIONS / "claim.md").read_text(encoding="utf-8")
    recipe = (INSTRUCTIONS / "recipe.md").read_text(encoding="utf-8")
    conn.execute(
        text(
            "INSERT INTO config_versions (version, instructions, model,"
            " reasoning_effort, reason, proposed_by, approved_by, created_at, verdict)"
            " VALUES (1, :instructions, 'openai/gpt-6-luna', 'low',"
            " 'The claim agent as it was before the improver', 'UnderCover',"
            " 'UnderCover', :at, 'kept')"
        ),
        {"instructions": instructions, "at": now()},
    )
    conn.execute(
        text(
            "INSERT INTO recipes (version, recipe, reason, proposed_by, approved_by,"
            " created_at) VALUES (1, :recipe, 'The first recipe, from the lab',"
            " 'UnderCover', 'UnderCover', :at)"
        ),
        {"recipe": recipe, "at": now()},
    )


def seed_settings(conn: Connection) -> None:
    """The approval limit from company.json, and the improver's settings."""
    values = {
        "approval_limit": load("company.json")["payout_approval_limit"],
        **load("settings.json"),
    }
    conn.execute(
        text("INSERT INTO settings (name, value) VALUES (:name, :value)"),
        [{"name": name, "value": json.dumps(value)} for name, value in values.items()],
    )


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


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
                "INSERT INTO handler_decisions (claim_id, dataset, decision, payout,"
                " reason, reference) VALUES (:claim_id, :dataset, :decision, :payout,"
                " :reason, :reference)"
            ),
            [
                {
                    "dataset": dataset,
                    **{
                        k: d[k]
                        for k in (
                            "claim_id",
                            "decision",
                            "payout",
                            "reason",
                            "reference",
                        )
                    },
                }
                for d in labels.values()
            ],
        )


def seed(conn: Connection) -> None:
    """Fill the empty tables with the records in data/, and the security team's
    claim from data/security/ after the queue; its handler's decision isn't seeded,
    so it is in neither evaluation set."""
    conn.execute(
        text(
            "INSERT INTO claims (claim_id, position, status, record, attempts)"
            " VALUES (:claim_id, :position, 'waiting', :record, 0)"
        ),
        [
            {"claim_id": c["claim_id"], "position": i, "record": json.dumps(c)}
            for i, c in enumerate(both("claims.json"))
        ],
    )
    for table, key, name in [
        ("policies", "policy_id", "policies.json"),
        ("customers", "customer_id", "customers.json"),
    ]:
        conn.execute(
            text(f"INSERT INTO {table} VALUES (:key, :record)"),  # noqa: S608
            [{"key": r[key], "record": json.dumps(r)} for r in both(name)],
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


def front_matter(text: str) -> tuple[dict[str, Any], str]:
    """A document's front matter, its source and version, and the rest of it."""
    _, front, body = text.split("---\n", 2)
    return yaml.safe_load(front), body.lstrip()


def seed_context(conn: Connection) -> None:
    """The plans and the two documents, from data governance's files in context/."""
    rules = yaml.safe_load((CONTEXT / "plans.yaml").read_text(encoding="utf-8"))
    conn.execute(
        text("INSERT INTO payout_rules (name, record) VALUES ('plans', :record)"),
        {"record": json.dumps({k: v for k, v in rules.items() if k != "source"})},
    )
    for document in ["policy_wording", "claims_manual"]:
        meta, body = front_matter((CONTEXT / f"{document}.md").read_text("utf-8"))
        conn.execute(
            text(
                "INSERT INTO documents (document, version, text)"
                " VALUES (:document, :version, :text)"
            ),
            {"document": document, "version": meta["version"], "text": body},
        )


if __name__ == "__main__":
    # npm run seed: rebuild everything from data/.
    os.environ["UNDERCOVER_RESET"] = "1"
    init()
