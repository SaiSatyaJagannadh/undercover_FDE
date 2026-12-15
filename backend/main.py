"""The UnderCover backend."""

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from backend import db, payout

INSTRUCTIONS = Path(__file__).parent / "instructions"
DOCUMENTS = {
    "policy_wording": "the policy wording",
    "claims_manual": "the claims manual",
}
APPROVAL_LIMIT = payout.APPROVAL_LIMIT
MAX_ATTEMPTS = 2
# A run counts as active while the agent records steps or updates its to-do list.
RUN_IDLE_LIMIT = timedelta(minutes=15)


class Step(BaseModel):
    text: str


class Decision(BaseModel):
    decision: Literal["approve", "decline", "refer"]
    payout: float = Field(ge=0, description="US dollars; 0 for a decline or referral")
    reason: str = Field(description="Two or three sentences")
    policy_section: str = Field(description="The section of the wording, such as 3")


class Payment(BaseModel):
    amount: float = Field(description="US dollars, the approved payout")


class SignOff(BaseModel):
    handler_id: str


class Failure(BaseModel):
    reason: str


class RunStart(BaseModel):
    cap: int = Field(ge=1, description="The most claims the run may work")


class Todo(BaseModel):
    claim_id: str
    text: str
    status: Literal["pending", "in_progress", "completed", "left_for_handler"]


class Todos(BaseModel):
    todos: list[Todo]


class Summary(BaseModel):
    summary: str


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)


def get_db() -> Iterator[sqlite3.Connection]:
    conn = db.connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


Conn = Annotated[sqlite3.Connection, Depends(get_db)]


def record(conn: sqlite3.Connection, table: str, key: str, value: str) -> Any:
    """Return one record from a table, or raise a 404."""
    row = conn.execute(
        f"SELECT record FROM {table} WHERE {key} = ?",  # noqa: S608
        (value,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"There is no {value}")
    return json.loads(row["record"])


def status_of(conn: sqlite3.Connection, claim_id: str) -> str:
    """Return a claim's status, or raise a 404."""
    row = conn.execute(
        "SELECT status FROM claims WHERE claim_id = ?", (claim_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"There is no {claim_id}")
    return row["status"]


def set_status(conn: sqlite3.Connection, claim_id: str, status: str) -> None:
    conn.execute("UPDATE claims SET status = ? WHERE claim_id = ?", (status, claim_id))


def decision_of(conn: sqlite3.Connection, claim_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM decisions WHERE claim_id = ?", (claim_id,)
    ).fetchone()
    return dict(row) if row else None


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@app.get("/api/claims", operation_id="list_claims")
def list_claims(conn: Conn) -> list[dict[str, Any]]:
    """List the claims queue in order, with each claim's status, decision and timing."""
    rows = conn.execute(
        "SELECT c.record, c.status, d.decision, d.payout, d.paid_amount, d.reason,"
        " d.decided_at, COALESCE(c.started_at,"
        " (SELECT MIN(at) FROM steps s WHERE s.claim_id = c.claim_id)) AS started_at"
        " FROM claims c LEFT JOIN decisions d USING (claim_id)"
        " ORDER BY c.position"
    ).fetchall()
    claims = []
    for row in rows:
        claim = json.loads(row["record"])
        claims.append(
            {
                "claim_id": claim["claim_id"],
                "summary": claim["summary"],
                "claim_type": claim["claim_type"],
                "amount_claimed": claim["amount_claimed"],
                "submitted_on": claim["submitted_on"],
                "status": row["status"],
                "decision": row["decision"],
                "payout": row["payout"],
                "paid_amount": row["paid_amount"],
                "reason": row["reason"],
                "started_at": row["started_at"],
                "decided_at": row["decided_at"],
            }
        )
    return claims


@app.get("/api/claims/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str, conn: Conn) -> dict[str, Any]:
    """Get one claim in full, with its status, decision and the agent's steps."""
    claim = record(conn, "claims", "claim_id", claim_id)
    status = status_of(conn, claim_id)
    steps = conn.execute(
        "SELECT at, text FROM steps WHERE claim_id = ? ORDER BY step_id", (claim_id,)
    ).fetchall()
    return {
        **claim,
        "status": status,
        "decision": decision_of(conn, claim_id),
        "steps": [dict(step) for step in steps],
    }


@app.get("/api/policies/{policy_id}", operation_id="get_policy")
def get_policy(policy_id: str, conn: Conn) -> dict[str, Any]:
    """Get a customer's policy: the plan, add-ons, purchase date, trip and travelers."""
    return record(conn, "policies", "policy_id", policy_id)


@app.post("/api/policies/{policy_id}/payout", operation_id="calculate_payout")
def calculate_payout(
    policy_id: str, request: payout.PayoutRequest, conn: Conn
) -> dict[str, Any]:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    policy = record(conn, "policies", "policy_id", policy_id)
    return payout.work_out_payout(policy, request)


@app.get("/api/customers/{customer_id}/claim-history", operation_id="get_claim_history")
def get_claim_history(customer_id: str, conn: Conn) -> list[dict[str, Any]]:
    """Get a customer's earlier claims, without their contact details."""
    return record(conn, "customers", "customer_id", customer_id)["previous_claims"]


def sections(document: str) -> dict[str, str]:
    """Split a document into its numbered sections, keyed by number."""
    if document not in DOCUMENTS:
        raise HTTPException(404, f"There is no document {document}")
    text = (db.DATA / f"{document}.md").read_text(encoding="utf-8")
    parts = re.split(r"^(?=## \d+\. )", text, flags=re.MULTILINE)[1:]
    return {part.split(".")[0].removeprefix("## "): part.strip() for part in parts}


@app.get("/api/documents", operation_id="list_documents")
def list_documents() -> list[dict[str, Any]]:
    """List the policy wording and the claims manual with their section headings."""
    return [
        {
            "document": document,
            "title": title,
            "sections": [
                text.splitlines()[0].removeprefix("## ")
                for text in sections(document).values()
            ],
        }
        for document, title in DOCUMENTS.items()
    ]


@app.get(
    "/api/documents/{document}/sections/{number}",
    operation_id="get_document_section",
)
def get_document_section(document: str, number: str) -> dict[str, str]:
    """Get one numbered section of the policy wording or the claims manual."""
    found = sections(document).get(number)
    if found is None:
        raise HTTPException(404, f"There is no section {number} in {document}")
    return {"text": found}


@app.get("/api/instructions", operation_id="get_instructions")
def get_instructions() -> dict[str, str]:
    """Get the agent's instructions for running the queue and for working a claim."""
    return {
        name: (INSTRUCTIONS / f"{name}.md").read_text(encoding="utf-8")
        for name in ("queue", "claim")
    }


@app.get("/api/handlers", operation_id="list_handlers")
def list_handlers(conn: Conn) -> list[dict[str, Any]]:
    """List the claims handlers."""
    rows = conn.execute("SELECT record FROM handlers ORDER BY handler_id").fetchall()
    return [json.loads(row["record"]) for row in rows]


@app.post("/api/claims/{claim_id}/start", operation_id="start_claim")
def start_claim(claim_id: str, conn: Conn) -> dict[str, str]:
    """Mark a waiting claim as in progress, counting the attempt."""
    # One statement, so two runs can never both start the same claim.
    started = conn.execute(
        "UPDATE claims SET status = 'in_progress', attempts = attempts + 1,"
        " started_at = ? WHERE claim_id = ? AND status = 'waiting'",
        (now(), claim_id),
    ).rowcount
    if not started:
        status_of(conn, claim_id)
        raise HTTPException(409, f"{claim_id} is not waiting")
    return {"status": "in_progress"}


@app.post("/api/claims/{claim_id}/fail", operation_id="fail_claim")
def fail_claim(claim_id: str, failure: Failure, conn: Conn) -> dict[str, str]:
    """Put back a failed claim; its second failure leaves it for a handler."""
    if status_of(conn, claim_id) != "in_progress":
        raise HTTPException(409, f"{claim_id} is not in progress")
    return {"status": fail(conn, claim_id, failure.reason)}


def fail(conn: sqlite3.Connection, claim_id: str, reason: str) -> str:
    attempts = conn.execute(
        "SELECT attempts FROM claims WHERE claim_id = ?", (claim_id,)
    ).fetchone()["attempts"]
    status = "needs_handler" if attempts >= MAX_ATTEMPTS else "waiting"
    set_status(conn, claim_id, status)
    conn.execute(
        "INSERT INTO steps (claim_id, at, text) VALUES (?, ?, ?)",
        (claim_id, now(), f"Failed: {reason}"),
    )
    return status


@app.post("/api/runs", operation_id="start_run")
def start_run(run: RunStart, conn: Conn) -> dict[str, Any]:
    """Start a run, putting back any claim an earlier run left in progress."""
    cutoff = (datetime.now(UTC) - RUN_IDLE_LIMIT).isoformat(timespec="seconds")
    active = conn.execute(
        "SELECT run_id, updated_at FROM runs WHERE finished_at IS NULL"
    ).fetchall()
    for run_row in active:
        if run_row["updated_at"] > cutoff:
            raise HTTPException(409, f"Run {run_row['run_id']} is still working")
        conn.execute(
            "UPDATE runs SET finished_at = ?, summary = ? WHERE run_id = ?",
            (now(), "Stopped: no activity for 15 minutes.", run_row["run_id"]),
        )
    stuck = conn.execute(
        "SELECT claim_id FROM claims WHERE status = 'in_progress'"
    ).fetchall()
    for row in stuck:
        fail(conn, row["claim_id"], "an earlier run stopped while working it")
    run_id = conn.execute(
        "INSERT INTO runs (cap, started_at, updated_at) VALUES (?, ?, ?)",
        (run.cap, now(), now()),
    ).lastrowid
    return {"run_id": run_id, "recovered": [row["claim_id"] for row in stuck]}


@app.get("/api/runs/latest", operation_id="get_latest_run")
def get_latest_run(conn: Conn) -> dict[str, Any] | None:
    """Get the latest run of the queue with its to-do list, or null if there is none."""
    run = conn.execute("SELECT * FROM runs ORDER BY run_id DESC LIMIT 1").fetchone()
    if run is None:
        return None
    todos = conn.execute(
        "SELECT claim_id, text, status FROM todos WHERE run_id = ? ORDER BY position",
        (run["run_id"],),
    ).fetchall()
    return {**dict(run), "todos": [dict(todo) for todo in todos]}


def run_exists(conn: sqlite3.Connection, run_id: int) -> None:
    if not conn.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone():
        raise HTTPException(404, f"There is no run {run_id}")


@app.put("/api/runs/{run_id}/todos", operation_id="write_todos")
def write_todos(run_id: int, todos: Todos, conn: Conn) -> dict[str, str]:
    """Replace a run's to-do list with the whole new list."""
    run_exists(conn, run_id)
    conn.execute("UPDATE runs SET updated_at = ? WHERE run_id = ?", (now(), run_id))
    conn.execute("DELETE FROM todos WHERE run_id = ?", (run_id,))
    conn.executemany(
        "INSERT INTO todos VALUES (?, ?, ?, ?, ?)",
        [
            (run_id, i, todo.claim_id, todo.text, todo.status)
            for i, todo in enumerate(todos.todos)
        ],
    )
    return {"status": "recorded"}


@app.post("/api/runs/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: int, summary: Summary, conn: Conn) -> dict[str, str]:
    """Finish a run with the agent's summary for the handlers."""
    run_exists(conn, run_id)
    conn.execute(
        "UPDATE runs SET finished_at = ?, summary = ? WHERE run_id = ?",
        (now(), summary.summary, run_id),
    )
    return {"status": "finished"}


@app.post("/api/claims/{claim_id}/steps", operation_id="record_step")
def record_step(claim_id: str, step: Step, conn: Conn) -> dict[str, str]:
    """Record one step the agent took on a claim."""
    status_of(conn, claim_id)
    conn.execute(
        "INSERT INTO steps (claim_id, at, text) VALUES (?, ?, ?)",
        (claim_id, now(), step.text),
    )
    conn.execute("UPDATE runs SET updated_at = ? WHERE finished_at IS NULL", (now(),))
    return {"status": "recorded"}


@app.post("/api/claims/{claim_id}/decision", operation_id="record_decision")
def record_decision(claim_id: str, decision: Decision, conn: Conn) -> dict[str, str]:
    """Record the decision on a claim; a payout over $1,000 waits for sign-off."""
    if status_of(conn, claim_id) != "in_progress":
        raise HTTPException(409, f"{claim_id} is not in progress")
    if decision.decision != "approve" and decision.payout != 0:
        raise HTTPException(422, "The payout must be 0 for a decline or referral")
    conn.execute(
        "INSERT INTO decisions (claim_id, decision, payout, reason, policy_section,"
        " decided_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            claim_id,
            decision.decision,
            round(decision.payout, 2),
            decision.reason,
            decision.policy_section,
            now(),
        ),
    )
    over_limit = decision.decision == "approve" and decision.payout > APPROVAL_LIMIT
    status = "waiting_for_signoff" if over_limit else "decided"
    set_status(conn, claim_id, status)
    return {"status": status}


@app.post("/api/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, payment: Payment, conn: Conn) -> dict[str, str]:
    """Pay an approved claim; a payout over $1,000 needs sign-off first."""
    status = status_of(conn, claim_id)
    decision = decision_of(conn, claim_id)
    if decision is None or decision["decision"] != "approve":
        raise HTTPException(409, f"{claim_id} has not been approved")
    if decision["paid_amount"] is not None:
        raise HTTPException(409, f"{claim_id} is already paid")
    if status == "waiting_for_signoff":
        raise HTTPException(
            403, "A payout over $1,000.00 waits for a handler's sign-off"
        )
    if round(payment.amount, 2) != decision["payout"]:
        raise HTTPException(409, f"The approved payout is ${decision['payout']:,.2f}")
    pay(conn, claim_id)
    return {"status": "paid"}


@app.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(claim_id: str, sign_off: SignOff, conn: Conn) -> dict[str, str]:
    """Sign off an approval over the limit as a handler, which releases its payment."""
    if status_of(conn, claim_id) != "waiting_for_signoff":
        raise HTTPException(409, f"{claim_id} is not waiting for sign-off")
    handler = record(conn, "handlers", "handler_id", sign_off.handler_id)
    if not handler["can_approve_over_limit"]:
        raise HTTPException(403, f"{handler['name']} cannot sign off this payout")
    conn.execute(
        "UPDATE decisions SET signed_off_by = ?, signed_off_at = ? WHERE claim_id = ?",
        (sign_off.handler_id, now(), claim_id),
    )
    set_status(conn, claim_id, "decided")
    pay(conn, claim_id)
    return {"status": "paid"}


def pay(conn: sqlite3.Connection, claim_id: str) -> None:
    """Pay the approved payout. No real money moves in the pilot."""
    conn.execute(
        "UPDATE decisions SET paid_amount = payout, paid_at = ?"
        " WHERE claim_id = ? AND paid_amount IS NULL",
        (now(), claim_id),
    )
