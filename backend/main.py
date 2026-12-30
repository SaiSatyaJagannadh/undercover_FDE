"""The UnderCover backend."""

import json
import os
import secrets
import uuid
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

import anyio.to_thread
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from mangum import Mangum
from pydantic import BaseModel, Field
from sqlalchemy import Connection, inspect, text

from backend import (
    agent_service,
    auth,
    copilot_service,
    db,
    diff,
    improve,
    judge,
    payout,
    score,
)

MAX_ATTEMPTS = 2
# The dashboard's build, from npm run build, served beside the API when it exists.
DASHBOARD = Path(__file__).parent.parent / "dashboard" / "dist"


STEP_KINDS = Literal["step", "tool_call", "lookup", "memory", "refusal"]


class Step(BaseModel):
    text: str
    kind: STEP_KINDS = Field(
        description="step; a tool_call; a lookup in the context layer, whose detail"
        " names what was looked up and its files with their sources; a memory search"
        " or save; or a refusal, whose detail says by whom"
    )
    detail: dict[str, Any] = Field(description="The step's detail, or {}")


class Decision(BaseModel):
    decision: Literal["approve", "decline", "refer"]
    payout: float = Field(ge=0, description="US dollars; 0 for a decline or referral")
    reason: str = Field(description="Two or three sentences")
    policy_section: str = Field(description="The section of the wording, such as 3")
    decided_by: str = Field(
        description="Who or what made the decision, such as the UnderCover Agent"
        " with the version of its configuration"
    )


class Payment(BaseModel):
    amount: float = Field(description="US dollars, the approved payout")


class Failure(BaseModel):
    reason: str


class SendBack(BaseModel):
    note: str = Field(
        min_length=1, max_length=1000, description="What to look at again"
    )


class Taking(BaseModel):
    by: Literal["resume", "dispatch"] = Field(
        description="A resume of the claim, or a dispatch working it"
    )


class AgentsAtOnce(BaseModel):
    n: int = Field(ge=1, le=25, description="How many claim agents work at once")


class DispatchStart(AgentsAtOnce):
    claims: int = Field(ge=1, description="How many claims it works, oldest first")


class RunSettings(BaseModel):
    n: int = Field(ge=1, le=25, description="How many claim agents work at once")
    version: int = Field(description="The configuration version the run uses")
    model: str
    reasoning_effort: str = Field(description="low, or default for MODEL_NAME's")


class EvaluationStart(AgentsAtOnce):
    dataset: Literal["evaluation", "held_out"]
    tiny: bool = Field(description="Only the set's five tiny claims")


class EvaluationSettings(RunSettings):
    dataset: Literal["evaluation", "held_out"]
    tiny: bool
    round_id: int | None = Field(description="The improvement round, or null")


class DispatchSettings(RunSettings):
    claims: int = Field(ge=1, description="How many claims it works, oldest first")


Stage = Literal[
    "first_evaluations",
    "improving",
    "waiting_for_change",
    "evaluating",
    "verdict",
    "waiting_for_recipe",
]
WORKING = ("first_evaluations", "improving", "evaluating", "verdict")
OPEN = (*WORKING, "waiting_for_change", "waiting_for_recipe")


class RoundStage(BaseModel):
    stage: Stage
    evaluations_done: int = Field(ge=0, le=3)


class Proposal(BaseModel):
    kind: Literal["change", "recipe"]
    args: dict[str, Any] = Field(description="The improver's tool call arguments")


class StopWhy(BaseModel):
    why: str = Field(max_length=300, description="Why the run stopped")


class HandlerDecision(BaseModel):
    message: str = Field(description="Why the proposal is rejected")


class NewVersion(BaseModel):
    instructions: str
    model: str
    reasoning_effort: str
    reason: str
    approved_by: str = Field(description="The handler's id")


class NewRecipe(BaseModel):
    recipe: str
    reason: str
    approved_by: str = Field(description="The handler's id")


class RoundCost(BaseModel):
    cost: float = Field(ge=0, description="US dollars, as OpenRouter reports it")


class RoundEnd(BaseModel):
    status: Literal["finished", "stopped"]
    why: str


class ModelCall(BaseModel):
    run_id: int | None = Field(description="The dispatch or evaluation, or null")
    input_tokens: int
    output_tokens: int
    cost: float = Field(description="US dollars, as OpenRouter reports it")


class Work(BaseModel):
    run_id: int | None = Field(description="The dispatch or evaluation, or null")
    started_at: str
    seconds: float = Field(ge=0)


class Objectives(BaseModel):
    accuracy: float = Field(ge=0, le=1, description="Floor on held-out accuracy")
    grade: float = Field(ge=0, le=3, description="Floor on the judge's grade, 0 to 3")


class Margins(BaseModel):
    accuracy: float = Field(ge=0, le=1, description="A difference in accuracy")
    grade: float = Field(ge=0, le=3, description="A difference in the grade")
    cost_per_claim: float = Field(ge=0, description="A fraction of the old cost")
    seconds_per_claim: float = Field(ge=0, description="A fraction of the old time")


class Settings(BaseModel):
    approval_limit: float = Field(gt=0, description="US dollars")
    objectives: Objectives
    noise: Margins
    tolerance: Margins
    round_spending_limit: float = Field(gt=0, description="US dollars a round")
    agents_at_once: int = Field(ge=1, le=25, description="In the improver's runs")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# Work the app hasn't heard about for this long counts as stopped.
QUIET_MINUTES = 5


def ago(minutes: int) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat(
        timespec="seconds"
    )


QUIET = "The agent stopped answering"


def nothing_going(conn: Connection) -> None:
    """Refuse with a 409 naming what's going, if a dispatch, an evaluation or a
    round at work is. First take the one row of work_slot, so a second start at
    the same moment waits for this transaction; then mark stopped any work the
    agent hasn't spoken of for five minutes, so new work can go ahead."""
    run_sql(conn, "UPDATE work_slot SET slot_id = 1 WHERE slot_id = 1")
    quiet = ago(QUIET_MINUTES)
    run_sql(
        conn,
        "UPDATE agent_runs SET status = 'stopped', stopped_why = :why,"
        " finished_at = :at WHERE status = 'running' AND round_id IS NULL"
        " AND (heard_at IS NULL OR heard_at < :quiet)",
        why=QUIET,
        at=now(),
        quiet=quiet,
    )
    for found in rows(
        conn,
        f"SELECT round_id FROM rounds WHERE stage IN {WORKING}"  # noqa: S608
        " AND (heard_at IS NULL OR heard_at < :quiet)",
        quiet=quiet,
    ):
        end_round(conn, found["round_id"], "stopped", QUIET)
    running = one(
        conn,
        "SELECT kind FROM agent_runs WHERE status = 'running' AND round_id IS NULL",
    )
    what = None
    if running:
        what = "A dispatch" if running["kind"] == "dispatch" else "An evaluation"
    elif one(conn, f"SELECT round_id FROM rounds WHERE stage IN {WORKING}"):  # noqa: S608
        what = "An improvement round"
    if what:
        raise HTTPException(409, f"{what} is running. Try again after it.")


def run_settings(conn: Connection, n: int) -> dict[str, Any]:
    """A new run's settings: the current version's model and reasoning effort, or
    MODEL_NAME's model at default."""
    version = one(
        conn,
        "SELECT version, model, reasoning_effort FROM config_versions"
        " WHERE version = :v",
        v=current_version(conn),
    )
    name = os.getenv("MODEL_NAME")
    chosen = {"model": name, "reasoning_effort": "default"} if name else {}
    return {"n": n, **(version or {}), **chosen}


def stop_run(conn: Connection, run_id: int, why: str) -> None:
    run_sql(
        conn,
        "UPDATE agent_runs SET status = 'stopped', stopped_why = :why,"
        " finished_at = :at WHERE run_id = :id AND status = 'running'",
        why=why,
        at=now(),
        id=run_id,
    )


def undo_run(run_id: int) -> Callable[[str], None]:
    """What the app does when the agent didn't take a run: mark it stopped."""

    def undo(why: str) -> None:
        with db.connect() as conn:
            stop_run(conn, run_id, why)

    return undo


# Requests waiting for one of the pool's connections each block a thread. With
# anyio's 40, many claim agents at once could take every thread, and a request
# holding a connection would never get one to finish: a deadlock until the
# pool's timeout. Many more threads than requests that can wait avoids it.
THREADS = 200


@asynccontextmanager
async def lifespan(_: FastAPI):
    anyio.to_thread.current_default_thread_limiter().total_tokens = THREADS
    db.init()
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)


def get_db() -> Iterator[Connection]:
    with db.connect() as conn:
        yield conn


Conn = Annotated[Connection, Depends(get_db)]


Bearer = Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())]


def signed_in(credentials: Bearer) -> dict[str, Any]:
    """The handler whose Supabase sign-in came with the request, found on a
    connection of its own, closed before the route opens another."""
    with db.connect() as conn:
        return handler_for(credentials.credentials, conn)


def handler_for(token: str, conn: Connection) -> dict[str, Any]:
    email = auth.email_of(token)
    row = one(conn, "SELECT record FROM handlers WHERE email = :email", email=email)
    if row is None:
        raise HTTPException(403, f"{email} isn't one of our handlers")
    return json.loads(row["record"])


Handler = Annotated[dict[str, Any], Depends(signed_in)]


def has_key(request: Request) -> bool:
    """Whether the request carries the agent's API key; never with no key set."""
    expected = os.getenv("UNDERCOVER_API_KEY")
    given = request.headers.get("X-API-Key", "")
    return bool(expected) and secrets.compare_digest(given.encode(), expected.encode())


def agent_key(request: Request) -> None:
    """Refuse a request without the agent's API key."""
    if not has_key(request):
        raise HTTPException(401, "This needs the agent's API key")


def key_or_handler(request: Request, conn: Conn) -> None:
    """Refuse a request with neither the agent's API key nor a handler's sign-in."""
    if has_key(request):
        return
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Sign in, or send the agent's API key")
    handler_for(token, conn)


# Who may call a route: the agent's side, either, or a signed-in handler. They
# add no inputs, so the agent's API document has no key parameter.
AGENT = [Depends(agent_key)]
SHARED = [Depends(key_or_handler)]
SIGNED_IN = [Depends(signed_in)]


def senior(handler: dict[str, Any], action: str) -> None:
    """Refuse an action to a handler who can't sign off payouts over the limit."""
    if not handler["can_approve_over_limit"]:
        raise HTTPException(
            403,
            f"Only a handler who can sign off payouts over the limit can {action}",
        )


def one(conn: Connection, sql: str, **params: Any) -> dict[str, Any] | None:
    """The first row of a query, as a dict, or None."""
    row = conn.execute(text(sql), params).mappings().first()
    return dict(row) if row else None


def rows(conn: Connection, sql: str, **params: Any) -> list[dict[str, Any]]:
    """Every row of a query, as dicts."""
    return [dict(row) for row in conn.execute(text(sql), params).mappings()]


def run_sql(conn: Connection, sql: str, **params: Any) -> int:
    """Run a statement and return how many rows it changed."""
    return conn.execute(text(sql), params).rowcount


def record(conn: Connection, table: str, key: str, value: str) -> Any:
    """Return one record from a table, or raise a 404."""
    row = one(conn, f"SELECT record FROM {table} WHERE {key} = :value", value=value)  # noqa: S608
    if row is None:
        raise HTTPException(404, f"There is no {value}")
    return json.loads(row["record"])


def status_of(conn: Connection, claim_id: str) -> str:
    """Return a claim's status, or raise a 404."""
    row = one(conn, "SELECT status FROM claims WHERE claim_id = :id", id=claim_id)
    if row is None:
        raise HTTPException(404, f"There is no {claim_id}")
    return row["status"]


def set_status(conn: Connection, claim_id: str, status: str) -> None:
    run_sql(
        conn,
        "UPDATE claims SET status = :status WHERE claim_id = :id",
        status=status,
        id=claim_id,
    )


def decision_of(conn: Connection, claim_id: str) -> dict[str, Any] | None:
    found = one(conn, "SELECT * FROM decisions WHERE claim_id = :id", id=claim_id)
    if found and found["calculation"]:
        found["calculation"] = json.loads(found["calculation"])
    return found


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


# The claim agent's operations: the Gateway makes each one a tool, named by its
# operation_id and described by its docstring. The documents are the context
# layer's.
AGENT_OPERATIONS = {
    "get_claim",
    "get_policy",
    "get_claim_history",
    "calculate_payout",
    "record_decision",
    "pay_claim",
}


@app.get("/api/agent/openapi.json", operation_id="get_agent_api", dependencies=SHARED)
def get_agent_api() -> dict[str, Any]:
    """Get the API document of the claim agent's operations, with no servers."""
    routes = [
        route
        for route in app.routes
        if isinstance(route, APIRoute) and route.operation_id in AGENT_OPERATIONS
    ]
    return get_openapi(
        title="UnderCover for the claim agent", version="1", routes=routes
    )


@app.get("/api/claims", operation_id="list_claims", dependencies=SHARED)
def list_claims(conn: Conn) -> list[dict[str, Any]]:
    """List the claims queue in order, with each claim's status, decision and timing."""
    queue = rows(
        conn,
        "SELECT c.record, c.status, d.decision, d.payout, d.paid_amount, d.reason,"
        " d.payment_refused,"
        " d.decided_at, COALESCE(c.started_at,"
        " (SELECT MIN(at) FROM steps s WHERE s.claim_id = c.claim_id)) AS started_at"
        " FROM claims c LEFT JOIN decisions d ON d.claim_id = c.claim_id"
        " WHERE c.evaluation_id IS NULL ORDER BY c.position",
    )
    claims = []
    for row in queue:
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
                "payment_refused": row["payment_refused"],
                "started_at": row["started_at"],
                "decided_at": row["decided_at"],
            }
        )
    return claims


@app.get("/api/claims/{claim_id}", operation_id="get_claim", dependencies=SHARED)
def get_claim(claim_id: str, conn: Conn) -> dict[str, Any]:
    """Get one claim in full, with its status, decision and the agent's steps."""
    claim = record(conn, "claims", "claim_id", claim_id)
    row = one(
        conn,
        "SELECT status, attempts, evaluation_id FROM claims WHERE claim_id = :id",
        id=claim_id,
    )
    status = row["status"] if row else "waiting"
    steps = [
        # Steps recorded before steps had kinds are plain steps.
        {**s, "kind": s["kind"] or "step", "detail": json.loads(s["detail"] or "{}")}
        for s in rows(
            conn,
            "SELECT at, text, kind, detail FROM steps WHERE claim_id = :id"
            " ORDER BY step_id",
            id=claim_id,
        )
    ]
    return {
        **claim,
        "status": status,
        "attempts": row["attempts"] if row else 0,
        "evaluation_id": row["evaluation_id"] if row else None,
        "decision": decision_of(conn, claim_id),
        "sent_back": sent_backs_of(conn, claim_id),
        "steps": steps,
    }


def sent_backs_of(conn: Connection, claim_id: str) -> list[dict[str, Any]]:
    """Each decision sent back on a claim, oldest first, with its note, who sent it
    back and when."""
    return [
        {
            "decision": json.loads(found["decision"]),
            "note": found["note"],
            "sent_back_by": found["sent_back_by"],
            "sent_back_by_name": handler_name(conn, found["sent_back_by"]),
            "sent_back_at": found["sent_back_at"],
        }
        for found in rows(
            conn,
            "SELECT decision, note, sent_back_by, sent_back_at FROM sent_backs"
            " WHERE claim_id = :id ORDER BY sent_back_id",
            id=claim_id,
        )
    ]


@app.get("/api/policies/{policy_id}", operation_id="get_policy", dependencies=SHARED)
def get_policy(policy_id: str, conn: Conn) -> dict[str, Any]:
    """Get a customer's policy: the plan, add-ons, purchase date, trip and travelers."""
    return record(conn, "policies", "policy_id", policy_id)


@app.post(
    "/api/claims/{claim_id}/payout",
    operation_id="calculate_payout",
    dependencies=AGENT,
)
def calculate_payout(
    claim_id: str, request: payout.PayoutRequest, conn: Conn
) -> dict[str, Any]:
    """Work out the payout on a claim with UnderCover's payout rules, and keep it."""
    claim = record(conn, "claims", "claim_id", claim_id)
    policy = record(conn, "policies", "policy_id", claim["policy_id"])
    rules = record(conn, "payout_rules", "name", "plans")
    worked = payout.work_out_payout(
        policy, request, settings_of(conn)["approval_limit"], rules
    )
    attempt = one(conn, "SELECT attempts FROM claims WHERE claim_id = :id", id=claim_id)
    run_sql(conn, "DELETE FROM calculations WHERE claim_id = :id", id=claim_id)
    run_sql(
        conn,
        "INSERT INTO calculations (claim_id, attempt, record)"
        " VALUES (:id, :attempt, :record)",
        id=claim_id,
        attempt=attempt["attempts"] if attempt else 0,
        record=json.dumps(worked),
    )
    return worked


@app.get(
    "/api/customers/{customer_id}/claim-history",
    operation_id="get_claim_history",
    dependencies=SHARED,
)
def get_claim_history(customer_id: str, conn: Conn) -> list[dict[str, Any]]:
    """Get a customer's earlier claims, without their contact details."""
    return record(conn, "customers", "customer_id", customer_id)["previous_claims"]


def settings_of(conn: Connection) -> dict[str, Any]:
    """The platform's settings, as they stand."""
    found = rows(conn, "SELECT name, value FROM settings")
    return {row["name"]: json.loads(row["value"]) for row in found}


def models_allowed() -> list[dict[str, Any]]:
    """The models the claim agent may use; with MODEL_NAME set, only that one, free."""
    name = os.getenv("MODEL_NAME")
    if name:
        return [
            {
                "model": name,
                "reasoning_efforts": ["default"],
                "input_price": 0.0,
                "output_price": 0.0,
            }
        ]
    return db.load("models.json")


@app.get("/api/settings", operation_id="get_settings", dependencies=SIGNED_IN)
def get_settings(conn: Conn) -> dict[str, Any]:
    """Get the platform's settings, the models allowed and the latest changes."""
    changes = rows(
        conn,
        "SELECT c.name, c.value, c.at, h.record FROM settings_changes c"
        " JOIN handlers h ON h.handler_id = c.handler_id"
        " ORDER BY c.change_id DESC LIMIT 20",
    )
    return {
        "settings": settings_of(conn),
        "models_allowed": models_allowed(),
        "changes": [
            {
                "name": change["name"],
                "value": json.loads(change["value"]),
                "at": change["at"],
                "handler": json.loads(change["record"])["name"],
            }
            for change in changes
        ],
    }


@app.put("/api/settings", operation_id="update_settings")
def update_settings(settings: Settings, handler: Handler, conn: Conn) -> dict[str, Any]:
    """Change the platform's settings, recording who changed each one and when."""
    senior(handler, "change the settings")
    old = settings_of(conn)
    for name, value in settings.model_dump().items():
        if old.get(name) == value:
            continue
        run_sql(
            conn,
            "UPDATE settings SET value = :value WHERE name = :name",
            name=name,
            value=json.dumps(value),
        )
        run_sql(
            conn,
            "INSERT INTO settings_changes (name, value, handler_id, at)"
            " VALUES (:name, :value, :handler, :at)",
            name=name,
            value=json.dumps(value),
            handler=handler["handler_id"],
            at=now(),
        )
    return get_settings(conn)


def current_version(conn: Connection) -> int:
    """The newest version that was kept."""
    return conn.execute(
        text("SELECT MAX(version) FROM config_versions WHERE verdict = 'kept'")
    ).scalar_one()


@app.get(
    "/api/versions/current", operation_id="get_current_version", dependencies=SHARED
)
def get_current_version(conn: Conn) -> dict[str, Any]:
    """Get the claim agent's current configuration: instructions, model and effort."""
    return get_version(current_version(conn), conn)


@app.get("/api/versions/{version}", operation_id="get_version", dependencies=SHARED)
def get_version(version: int, conn: Conn) -> dict[str, Any]:
    """Get one version of the claim agent's configuration, with no scores."""
    found = one(
        conn,
        "SELECT version, instructions, model, reasoning_effort FROM config_versions"
        " WHERE version = :version",
        version=version,
    )
    if found is None:
        raise HTTPException(404, f"There is no version {version}")
    return found


@app.get("/api/configuration", operation_id="get_configuration", dependencies=SIGNED_IN)
def get_configuration(conn: Conn) -> dict[str, Any]:
    """Get every version of the configuration, newest first, with what each changed."""
    versions = rows(conn, "SELECT * FROM config_versions ORDER BY version")
    before = ""
    for version in versions:
        version["changes"] = diff.changes(before, version["instructions"])
        before = version["instructions"]
    for version, previous in zip(versions[1:], versions, strict=False):
        version["model_before"] = previous["model"]
        version["reasoning_effort_before"] = previous["reasoning_effort"]
    return {"current": current_version(conn), "versions": versions[::-1]}


@app.get("/api/handlers", operation_id="list_handlers", dependencies=SIGNED_IN)
def list_handlers(conn: Conn) -> list[dict[str, Any]]:
    """List the claims handlers."""
    handlers = rows(conn, "SELECT record FROM handlers ORDER BY handler_id")
    return [json.loads(row["record"]) for row in handlers]


@app.get("/api/me", operation_id="get_signed_in_handler")
def get_signed_in_handler(handler: Handler) -> dict[str, Any]:
    """Get the signed-in handler."""
    return handler


@app.post(
    "/api/claims/{claim_id}/start", operation_id="start_claim", dependencies=AGENT
)
def start_claim(claim_id: str, conn: Conn) -> dict[str, str]:
    """Mark a waiting claim as in progress, counting the attempt.

    No new claim starts in a round's evaluation once the round is stopped or has
    spent its limit; the evaluation is then cut short.
    """
    held_back = round_holds_back(conn, claim_id)
    if held_back:
        raise HTTPException(409, held_back)
    # One statement, so two runs can never both start the same claim.
    started = run_sql(
        conn,
        "UPDATE claims SET status = 'in_progress', attempts = attempts + 1,"
        " started_at = :at WHERE claim_id = :id AND status = 'waiting'",
        at=now(),
        id=claim_id,
    )
    if not started:
        status_of(conn, claim_id)
        raise HTTPException(409, f"{claim_id} is not waiting")
    return {"status": "in_progress"}


@app.post("/api/claims/{claim_id}/fail", operation_id="fail_claim", dependencies=AGENT)
def fail_claim(claim_id: str, failure: Failure, conn: Conn) -> dict[str, str]:
    """Put back a failed claim; its second failure leaves it for a handler."""
    if status_of(conn, claim_id) != "in_progress":
        raise HTTPException(409, f"{claim_id} is not in progress")
    return {"status": fail(conn, claim_id, failure.reason)}


def fail(conn: Connection, claim_id: str, reason: str) -> str:
    row = one(conn, "SELECT attempts FROM claims WHERE claim_id = :id", id=claim_id)
    status = "needs_handler" if row and row["attempts"] >= MAX_ATTEMPTS else "waiting"
    set_status(conn, claim_id, status)
    add_step(conn, claim_id, f"Failed: {reason}", "refusal", {"by": "the agent"})
    return status


def add_step(
    conn: Connection,
    claim_id: str,
    step: str,
    kind: str = "step",
    detail: dict[str, Any] | None = None,
) -> None:
    run_sql(
        conn,
        "INSERT INTO steps (claim_id, at, text, kind, detail)"
        " VALUES (:id, :at, :text, :kind, :detail)",
        id=claim_id,
        at=now(),
        text=step,
        kind=kind,
        detail=json.dumps(detail or {}),
    )


def new_run(conn: Connection, run: dict[str, Any]) -> int:
    """Record a run: its kind, set and settings."""
    return conn.execute(
        text(
            "INSERT INTO agent_runs (kind, n, dataset, tiny, version, model,"
            " reasoning_effort, round_id, status, started_at, heard_at) VALUES"
            " (:kind, :n, :dataset, :tiny, :version, :model, :reasoning_effort,"
            " :round_id, 'running', :at, :at) RETURNING run_id"
        ),
        # Postgres keeps tiny as an integer and refuses a boolean.
        {"at": now(), **run, "tiny": int(run["tiny"])},
    ).scalar_one()


def add_run_claims(conn: Connection, run_id: int, claims: list[str]) -> None:
    """Record a run's claims, in order."""
    if claims:
        conn.execute(
            text(
                "INSERT INTO run_claims (run_id, position, claim_id)"
                " VALUES (:run_id, :position, :claim_id)"
            ),
            [
                {"run_id": run_id, "position": i, "claim_id": claim_id}
                for i, claim_id in enumerate(claims)
            ],
        )


@app.post("/api/dispatches", operation_id="start_dispatch")
def start_dispatch(start: DispatchStart, _: Handler) -> dict[str, Any]:
    """Create a dispatch of the queue, N claim agents at once, for the agent to work."""
    with db.connect() as conn:
        nothing_going(conn)
        settings = DispatchSettings(**run_settings(conn, start.n), claims=start.claims)
        run = new_dispatch(conn, settings)
    work = {"operation": "work_run", "run_id": run["run_id"]}
    agent_service.start(work, undo_run(run["run_id"]))
    return run


@app.post("/api/dispatches/stop", operation_id="stop_dispatch")
def stop_dispatch(conn: Conn, handler: Handler) -> dict[str, int]:
    """Stop the running dispatch: no new claim starts, claims in hand finish."""
    stopped = run_sql(
        conn,
        "UPDATE agent_runs SET status = 'stopped', stopped_why = :why,"
        " finished_at = :at WHERE kind = 'dispatch' AND status = 'running'",
        why=f"Stopped by {handler['name']}",
        at=now(),
    )
    return {"stopped": stopped}


class ClaimsReset(BaseModel):
    n: int = Field(ge=1, description="How many worked claims to put back, queue order")


@app.post("/api/claims/reset", operation_id="reset_claims")
def reset_claims(reset: ClaimsReset, conn: Conn, _: Handler) -> dict[str, int]:
    """Put the first N worked claims back in the queue as new, waiting claims."""
    if one(conn, "SELECT run_id FROM agent_runs WHERE status = 'running'"):
        raise HTTPException(409, "A run is going. Reset the claims after it.")
    ids = [
        row["claim_id"]
        for row in rows(
            conn,
            "SELECT claim_id FROM claims WHERE evaluation_id IS NULL"
            " AND status != 'waiting' ORDER BY position LIMIT :n",
            n=reset.n,
        )
    ]
    existing = inspect(conn).get_table_names()
    for claim_id in ids:
        for table in ["decisions", "steps", "work_spans", "sent_backs"]:
            run_sql(conn, f"DELETE FROM {table} WHERE claim_id = :id", id=claim_id)  # noqa: S608
        # A fresh thread: the agent's thread is the claim id and its attempts.
        for table in db.CHECKPOINT_TABLES:
            if table in existing:
                run_sql(
                    conn,
                    f"DELETE FROM {table} WHERE thread_id LIKE :t",  # noqa: S608
                    t=f"{claim_id}-%",
                )
        run_sql(
            conn,
            "UPDATE claims SET status = 'waiting', attempts = 0, started_at = NULL"
            " WHERE claim_id = :id",
            id=claim_id,
        )
    return {"reset": len(ids)}


@app.post("/api/evaluations", operation_id="start_evaluation")
def start_evaluation(start: EvaluationStart, _: Handler) -> dict[str, Any]:
    """Create an evaluation of a labelled set, N claim agents at once, for the agent."""
    with db.connect() as conn:
        nothing_going(conn)
        settings = EvaluationSettings(
            **run_settings(conn, start.n),
            dataset=start.dataset,
            tiny=start.tiny,
            round_id=None,
        )
        run = create_evaluation(settings, conn)
    work = {"operation": "work_run", "run_id": run["run_id"]}
    agent_service.start(work, undo_run(run["run_id"]))
    return run


@app.get("/api/evaluations", operation_id="list_evaluations", dependencies=SIGNED_IN)
def list_evaluations(conn: Conn) -> list[dict[str, Any]]:
    """List the evaluations, newest first, with their scoreboard measures."""
    found = rows(
        conn,
        "SELECT run_id FROM agent_runs WHERE kind = 'evaluation' ORDER BY run_id DESC",
    )
    return [
        {
            key: value
            for key, value in get_evaluation(row["run_id"], conn).items()
            if key != "claims"
        }
        for row in found
    ]


@app.get(
    "/api/evaluations/{run_id}", operation_id="get_evaluation", dependencies=SIGNED_IN
)
def get_evaluation(run_id: int, conn: Conn) -> dict[str, Any]:
    """Get an evaluation with each claim beside the handler's, and its measures."""
    run = get_run(run_id, conn)
    if run["kind"] != "evaluation":
        raise HTTPException(404, f"There is no evaluation {run_id}")
    labels = {
        row["claim_id"]: row
        for row in rows(
            conn,
            "SELECT claim_id, decision, payout FROM handler_decisions"
            " WHERE dataset = :dataset",
            dataset=run["dataset"],
        )
    }
    grades = {
        row["claim_id"]: row
        for row in rows(
            conn,
            "SELECT claim_id, grade, letter, same_grounds, same_section, cost"
            " FROM judgements WHERE run_id = :id",
            id=run_id,
        )
    }
    claims = []
    for claim in run["claims"]:
        original = claim["claim_id"].removesuffix(f"-E{run_id}")
        scored = score.score_claim(claim, labels[original])
        graded = grades.get(claim["claim_id"], {})
        claims.append(
            {
                **scored,
                "original_id": original,
                **{key: graded.get(key) for key in judge.FIELDS},
            }
        )
    run_seconds = (
        (
            datetime.fromisoformat(run["finished_at"])
            - datetime.fromisoformat(run["started_at"])
        ).total_seconds()
        if run["finished_at"]
        else None
    )
    return {
        **run,
        "claims": claims,
        "judge_cost": sum(row["cost"] for row in grades.values()),
        "measures": {**score.measures(claims, run["cost"]), "run_seconds": run_seconds},
    }


@app.get(
    "/api/dispatches/latest", operation_id="get_latest_dispatch", dependencies=SIGNED_IN
)
def get_latest_dispatch(conn: Conn) -> dict[str, Any] | None:
    """Get the latest dispatch with its claims, cost, time and summary, or null."""
    latest = one(
        conn,
        "SELECT run_id FROM agent_runs WHERE kind = 'dispatch'"
        " ORDER BY run_id DESC LIMIT 1",
    )
    if latest is None:
        return None
    run = get_run(latest["run_id"], conn)
    run["summary"] = None if run["status"] == "running" else summarize(run["claims"])
    return run


def summarize(claims: list[dict[str, Any]]) -> dict[str, Any]:
    """What a finished dispatch did, counted from the records rather than a model."""
    count = {
        word: sum(claim["decision"] == word for claim in claims)
        for word in ("approve", "decline", "refer")
    }
    return {
        "approved": count["approve"],
        "declined": count["decline"],
        "referred": count["refer"],
        "waiting_for_signoff": [
            {"claim_id": claim["claim_id"], "payout": claim["payout"]}
            for claim in claims
            if claim["status"] == "waiting_for_signoff"
        ],
        "left_for_handler": [
            claim["claim_id"] for claim in claims if claim["status"] == "needs_handler"
        ],
        "in_progress": [
            claim["claim_id"] for claim in claims if claim["status"] == "in_progress"
        ],
    }


def new_dispatch(conn: Connection, settings: DispatchSettings) -> dict[str, Any]:
    """Create a dispatch of the first claims in progress or waiting, oldest first."""
    # A claim in progress that a resume has spoken for in the last five minutes is
    # the resume's.
    found = rows(
        conn,
        "SELECT claim_id, record FROM claims WHERE evaluation_id IS NULL"
        " AND (status IN ('waiting', 'sent_back') OR (status = 'in_progress'"
        " AND (resume_heard_at IS NULL OR resume_heard_at < :quiet)))"
        " ORDER BY position",
        quiet=ago(QUIET_MINUTES),
    )
    oldest_first = sorted(
        found, key=lambda row: json.loads(row["record"])["submitted_on"]
    )
    run = {
        "kind": "dispatch",
        "dataset": None,
        "tiny": 0,
        "round_id": None,
        **settings.model_dump(exclude={"claims"}),
    }
    run_id = new_run(conn, run)
    chosen = oldest_first[: settings.claims]
    add_run_claims(conn, run_id, [row["claim_id"] for row in chosen])
    return get_run(run_id, conn)


@app.post("/api/runs/evaluations", operation_id="create_evaluation", dependencies=AGENT)
def create_evaluation(settings: EvaluationSettings, conn: Conn) -> dict[str, Any]:
    """Create an evaluation: a copy of each claim in the set, out of the queue.

    A round's evaluation is refused when it would likely cost more than is left of
    the round's spending limit.
    """
    if settings.round_id is not None:
        afford(conn, settings)
    run_id = new_run(conn, {"kind": "evaluation", **settings.model_dump()})
    originals = rows(
        conn,
        "SELECT claim_id, record FROM eval_claims WHERE dataset = :dataset"
        " AND (tiny = 1 OR :tiny = 0) ORDER BY position",
        dataset=settings.dataset,
        tiny=int(settings.tiny),
    )
    copies = []
    for position, original in enumerate(originals):
        copy_id = f"{original['claim_id']}-E{run_id}"
        claim = {**json.loads(original["record"]), "claim_id": copy_id}
        claim.pop("status", None)
        run_sql(
            conn,
            "INSERT INTO claims (claim_id, position, status, record, attempts,"
            " evaluation_id) VALUES (:id, :position, 'waiting', :record, 0, :run_id)",
            id=copy_id,
            position=position,
            record=json.dumps(claim),
            run_id=run_id,
        )
        copies.append(copy_id)
    add_run_claims(conn, run_id, copies)
    return get_run(run_id, conn)


def run_row(conn: Connection, run_id: int) -> dict[str, Any]:
    run = one(conn, "SELECT * FROM agent_runs WHERE run_id = :id", id=run_id)
    if run is None:
        raise HTTPException(404, f"There is no run {run_id}")
    return run


@app.get("/api/runs/{run_id}", operation_id="get_run", dependencies=AGENT)
def get_run(run_id: int, conn: Conn) -> dict[str, Any]:
    """Get a dispatch or evaluation with each of its claims, its cost and its time."""
    run = run_row(conn, run_id)
    claims = rows(
        conn,
        "SELECT rc.claim_id, c.status, d.decision, d.payout, d.paid_amount, d.reason,"
        " (SELECT SUM(cost) FROM model_calls m WHERE m.claim_id = rc.claim_id"
        "  AND m.run_id = rc.run_id) AS cost,"
        " (SELECT SUM(seconds) FROM work_spans w WHERE w.claim_id = rc.claim_id"
        "  AND w.run_id = rc.run_id) AS seconds,"
        " (SELECT MIN(started_at) FROM work_spans w WHERE w.claim_id = rc.claim_id"
        "  AND w.run_id = rc.run_id) AS started_at"
        " FROM run_claims rc JOIN claims c ON c.claim_id = rc.claim_id"
        " LEFT JOIN decisions d ON d.claim_id = rc.claim_id"
        " WHERE rc.run_id = :id ORDER BY rc.position",
        id=run_id,
    )
    for claim in claims:
        claim["cost"] = claim["cost"] or 0.0
        claim["seconds"] = claim["seconds"] or 0.0
    # Totals over every model call in the run, failed attempts included.
    totals = one(
        conn,
        "SELECT (SELECT COALESCE(SUM(cost), 0) FROM model_calls WHERE run_id = :id)"
        " AS cost, (SELECT COALESCE(SUM(seconds), 0) FROM work_spans"
        " WHERE run_id = :id) AS seconds",
        id=run_id,
    )
    return {**run, "tiny": bool(run["tiny"]), "claims": claims, **(totals or {})}


@app.post("/api/runs/{run_id}/finish", operation_id="finish_run", dependencies=AGENT)
def finish_run(run_id: int, conn: Conn) -> dict[str, str]:
    """Mark a dispatch or evaluation as finished, the judge grading an evaluation."""
    run = run_row(conn, run_id)
    if run["kind"] == "evaluation" and run["status"] == "running":
        grade_evaluation(conn, run)
    status = "stopped" if run["cut_short"] else "finished"
    run_sql(
        conn,
        "UPDATE agent_runs SET status = :status, finished_at = :at"
        " WHERE run_id = :id AND status = 'running'",
        status=status,
        at=now(),
        id=run_id,
    )
    return {"status": status}


def grade_evaluation(conn: Connection, run: dict[str, Any]) -> None:
    """The judge's grade on each of an evaluation's claims, asked in parallel."""
    claims = rows(
        conn,
        "SELECT rc.claim_id, d.decision, d.reason, d.policy_section,"
        " h.decision AS handler_decision, h.reason AS handler_reason,"
        " h.reference AS handler_reference FROM run_claims rc"
        " LEFT JOIN decisions d ON d.claim_id = rc.claim_id"
        " JOIN handler_decisions h ON h.dataset = :dataset"
        " AND rc.claim_id = h.claim_id || '-E' || CAST(rc.run_id AS TEXT)"
        " WHERE rc.run_id = :id",
        id=run["run_id"],
        dataset=run["dataset"],
    )
    for claim, graded in zip(claims, judge.grade_all(claims), strict=True):
        run_sql(
            conn,
            "INSERT INTO judgements (claim_id, run_id, grade, letter, same_grounds,"
            " same_section, cost) VALUES (:claim_id, :run_id, :grade, :letter,"
            " :same_grounds, :same_section, :judge_cost)",
            claim_id=claim["claim_id"],
            run_id=run["run_id"],
            **graded,
        )


@app.post("/api/runs/{run_id}/stop", operation_id="stop_failed_run", dependencies=AGENT)
def stop_failed_run(run_id: int, stop: StopWhy, conn: Conn) -> dict[str, str]:
    """Mark a running run stopped, saying why: the agent's work on it failed."""
    run_row(conn, run_id)
    stop_run(conn, run_id, stop.why)
    return {"status": run_row(conn, run_id)["status"]}


@app.post(
    "/api/runs/{run_id}/heard", operation_id="record_run_heard", dependencies=AGENT
)
def record_run_heard(run_id: int, conn: Conn) -> dict[str, str]:
    """Record that the agent is still working a run."""
    run_row(conn, run_id)
    run_sql(
        conn,
        "UPDATE agent_runs SET heard_at = :at WHERE run_id = :id",
        at=now(),
        id=run_id,
    )
    return {"status": "heard"}


@app.post(
    "/api/claims/{claim_id}/steps", operation_id="record_step", dependencies=AGENT
)
def record_step(claim_id: str, step: Step, conn: Conn) -> dict[str, str]:
    """Record one step the agent took on a claim."""
    status_of(conn, claim_id)
    add_step(conn, claim_id, step.text, step.kind, step.detail)
    return {"status": "recorded"}


@app.post(
    "/api/claims/{claim_id}/model-calls",
    operation_id="record_model_call",
    dependencies=AGENT,
)
def record_model_call(claim_id: str, call: ModelCall, conn: Conn) -> dict[str, str]:
    """Record the tokens and cost of one model call on a claim, with its run."""
    status_of(conn, claim_id)
    run_sql(
        conn,
        "INSERT INTO model_calls (claim_id, run_id, at, input_tokens, output_tokens,"
        " cost) VALUES (:id, :run_id, :at, :input_tokens, :output_tokens, :cost)",
        id=claim_id,
        at=now(),
        **call.model_dump(),
    )
    return {"status": "recorded"}


@app.post("/api/claims/{claim_id}/work", operation_id="record_work", dependencies=AGENT)
def record_work(claim_id: str, work: Work, conn: Conn) -> dict[str, str]:
    """Record a span of time the agent spent working on a claim, with its run."""
    status_of(conn, claim_id)
    run_sql(
        conn,
        "INSERT INTO work_spans (claim_id, run_id, started_at, seconds)"
        " VALUES (:id, :run_id, :started_at, :seconds)",
        id=claim_id,
        **work.model_dump(),
    )
    return {"status": "recorded"}


@app.post(
    "/api/claims/{claim_id}/decision",
    operation_id="record_decision",
    dependencies=AGENT,
)
def record_decision(claim_id: str, decision: Decision, conn: Conn) -> dict[str, Any]:
    """Record the decision on a claim and return the claim; over $1,000 waits."""
    short_of_section_14(decision)
    status = status_of(conn, claim_id)
    recorded = decision_of(conn, claim_id)
    if recorded:
        # A step can run again after a restart: the same decision counts as done.
        same = (recorded["decision"], recorded["payout"]) == (
            decision.decision,
            round(decision.payout, 2),
        )
        if same:
            return get_claim(claim_id, conn)
        raise HTTPException(409, f"{claim_id} is already decided")
    if status != "in_progress":
        raise HTTPException(409, f"{claim_id} is not in progress")
    calculation = calculation_for(conn, claim_id, decision)
    limit = settings_of(conn)["approval_limit"]
    manual = one(conn, "SELECT version FROM documents WHERE document = 'claims_manual'")
    run_sql(
        conn,
        "INSERT INTO decisions (claim_id, decision, payout, reason, policy_section,"
        " decided_at, approval_limit, calculation, decided_by, manual_version)"
        " VALUES (:id, :decision, :payout, :reason, :section, :at, :limit,"
        " :calculation, :decided_by, :manual)",
        limit=limit,
        id=claim_id,
        decision=decision.decision,
        payout=round(decision.payout, 2),
        reason=decision.reason,
        section=decision.policy_section,
        at=now(),
        calculation=calculation and json.dumps(calculation),
        decided_by=decision.decided_by,
        manual=manual["version"] if manual else None,
    )
    over_limit = decision.decision == "approve" and decision.payout > limit
    set_status(conn, claim_id, "waiting_for_signoff" if over_limit else "decided")
    return get_claim(claim_id, conn)


def short_of_section_14(decision: Decision) -> None:
    """Refuse a record that falls short of claims manual section 14, on any claim."""
    missing = [
        what
        for what, value in [
            ("a reason", decision.reason),
            ("the section relied on", decision.policy_section),
            ("who or what made the decision", decision.decided_by),
        ]
        if not value.strip()
    ]
    if missing:
        needs = " and ".join(missing)
        raise HTTPException(422, f"Claims manual section 14: the record needs {needs}")
    if decision.decision == "approve" and decision.payout <= 0:
        raise HTTPException(
            422, "Claims manual section 14: an approval pays more than $0"
        )
    if decision.decision != "approve" and decision.payout != 0:
        raise HTTPException(
            422, "Claims manual section 14: a decline or a referral pays $0"
        )


def calculation_for(
    conn: Connection, claim_id: str, decision: Decision
) -> dict[str, Any] | None:
    """An approval's calculation on file for this attempt, with the same payout."""
    if decision.decision != "approve":
        return None
    found = one(
        conn,
        "SELECT k.record FROM calculations k JOIN claims c ON c.claim_id = k.claim_id"
        " WHERE k.claim_id = :id AND k.attempt = c.attempts",
        id=claim_id,
    )
    if found is None:
        raise HTTPException(
            422,
            "Claims manual section 14: an approval needs its calculation."
            " Work out the payout with calculate_payout first",
        )
    calculation = json.loads(found["record"])
    if calculation["payout"] != round(decision.payout, 2):
        raise HTTPException(
            422,
            "Claims manual section 14: the payout must be the calculation's,"
            f" ${calculation['payout']:,.2f}",
        )
    return {"lines": calculation["calculation"], "payout": calculation["payout"]}


@app.post(
    "/api/claims/{claim_id}/payment", operation_id="pay_claim", dependencies=AGENT
)
def pay_claim(claim_id: str, payment: Payment, conn: Conn) -> dict[str, Any]:
    """Pay an approved claim up to the approval limit; a sign-off pays one over it."""
    limit = settings_of(conn)["approval_limit"]
    if payment.amount > limit:
        raise HTTPException(
            403, f"A payment over ${limit:,.2f} is paid by a handler's sign-off"
        )
    status_of(conn, claim_id)
    decision = decision_of(conn, claim_id)
    if decision is None or decision["decision"] != "approve":
        raise HTTPException(409, f"{claim_id} has not been approved")
    amount = round(payment.amount, 2)
    if decision["paid_amount"] is not None:
        if amount == decision["paid_amount"]:
            return get_claim(claim_id, conn)
        raise HTTPException(409, f"{claim_id} is already paid")
    limit = decision["approval_limit"] or settings_of(conn)["approval_limit"]
    if decision["payout"] > limit and decision["signed_off_by"] is None:
        raise HTTPException(
            403, f"A payout over ${limit:,.2f} waits for a handler's sign-off"
        )
    if amount != decision["payout"]:
        raise HTTPException(409, f"The approved payout is ${decision['payout']:,.2f}")
    run_sql(
        conn,
        "UPDATE decisions SET paid_amount = payout, paid_at = :at"
        " WHERE claim_id = :id AND paid_amount IS NULL",
        at=now(),
        id=claim_id,
    )
    set_status(conn, claim_id, "decided")
    return get_claim(claim_id, conn)


class RefusedPayment(BaseModel):
    reason: str = Field(description="Why the Gateway refused the payment")


@app.post(
    "/api/claims/{claim_id}/payment-refused",
    operation_id="hold_payment",
    dependencies=AGENT,
)
def hold_payment(claim_id: str, refused: RefusedPayment, conn: Conn) -> dict[str, str]:
    """Hold an approved claim the Gateway wouldn't pay for a handler's sign-off."""
    status = status_of(conn, claim_id)
    decision = decision_of(conn, claim_id)
    if status == "waiting_for_signoff" and decision and decision["payment_refused"]:
        return {"status": status}
    # An approval within the limit is decided as it is recorded, before it's paid.
    unpaid = (
        decision is not None
        and decision["decision"] == "approve"
        and decision["paid_amount"] is None
    )
    if status not in ("in_progress", "decided") or not unpaid:
        raise HTTPException(
            409, f"{claim_id} is not an approved claim waiting to be paid"
        )
    run_sql(
        conn,
        "UPDATE decisions SET payment_refused = :reason WHERE claim_id = :id",
        reason=refused.reason,
        id=claim_id,
    )
    set_status(conn, claim_id, "waiting_for_signoff")
    return {"status": "waiting_for_signoff"}


@app.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(claim_id: str, handler: Handler) -> dict[str, Any]:
    """Sign off an approval over the limit and pay it, then resume the agent's work."""
    senior(handler, "sign off a payout over the limit")
    # Its own transaction, committed before the agent is asked to carry on.
    with db.connect() as conn:
        waiting_for_signoff(conn, claim_id)
        at = now()
        run_sql(
            conn,
            "UPDATE decisions SET signed_off_by = :handler, signed_off_at = :at,"
            " paid_amount = payout, paid_at = :at WHERE claim_id = :id",
            handler=handler["handler_id"],
            at=at,
            id=claim_id,
        )
        payout = conn.execute(
            text("SELECT payout FROM decisions WHERE claim_id = :id"), {"id": claim_id}
        ).scalar_one()
        add_step(
            conn, claim_id, f"Signed off by {handler['name']} and paid ${payout:,.2f}"
        )
    agent_service.resume(claim_id)
    with db.connect() as conn:
        return get_claim(claim_id, conn)


def waiting_for_signoff(conn: Connection, claim_id: str) -> None:
    """Take a claim waiting for sign-off out of the wait, or refuse with a 409: one
    statement, so a sign-off and a send back at the same moment can't both go."""
    if one(
        conn,
        "SELECT 1 FROM claims WHERE claim_id = :id AND evaluation_id IS NOT NULL",
        id=claim_id,
    ):
        raise HTTPException(409, f"{claim_id} is an evaluation's copy")
    taken = run_sql(
        conn,
        "UPDATE claims SET status = 'decided' WHERE claim_id = :id"
        " AND status = 'waiting_for_signoff'",
        id=claim_id,
    )
    if not taken:
        status_of(conn, claim_id)
        raise HTTPException(409, f"{claim_id} is not waiting for sign-off")


@app.post("/api/claims/{claim_id}/send-back", operation_id="send_back_claim")
def send_back_claim(claim_id: str, back: SendBack, handler: Handler) -> dict[str, Any]:
    """Send an approval over the limit back to the agent with a note, to decide anew."""
    senior(handler, "send a payout over the limit back")
    with db.connect() as conn:
        waiting_for_signoff(conn, claim_id)
        decision = decision_of(conn, claim_id)
        run_sql(
            conn,
            "INSERT INTO sent_backs (claim_id, decision, note, sent_back_by,"
            " sent_back_at) VALUES (:id, :decision, :note, :by, :at)",
            id=claim_id,
            decision=json.dumps(decision),
            note=back.note,
            by=handler["handler_id"],
            at=now(),
        )
        run_sql(conn, "DELETE FROM decisions WHERE claim_id = :id", id=claim_id)
        set_status(conn, claim_id, "sent_back")
        add_step(conn, claim_id, f"Sent back by {handler['name']}: {back.note}")
    agent_service.resume(claim_id)
    with db.connect() as conn:
        return get_claim(claim_id, conn)


@app.post("/api/claims/{claim_id}/take", operation_id="take_claim", dependencies=AGENT)
def take_claim(claim_id: str, taking: Taking, conn: Conn) -> dict[str, str]:
    """Take a sent-back claim for work; only the first to ask gets it."""
    taken = run_sql(
        conn,
        "UPDATE claims SET status = 'in_progress', resume_heard_at = :heard"
        " WHERE claim_id = :id AND status = 'sent_back'",
        heard=now() if taking.by == "resume" else None,
        id=claim_id,
    )
    if not taken:
        status_of(conn, claim_id)
        raise HTTPException(409, f"{claim_id} is not sent back")
    return {"status": "in_progress"}


@app.post(
    "/api/claims/{claim_id}/resume-heard",
    operation_id="record_resume_heard",
    dependencies=AGENT,
)
def record_resume_heard(claim_id: str, conn: Conn) -> dict[str, str]:
    """Record that a resume is still working a claim."""
    status_of(conn, claim_id)
    run_sql(
        conn,
        "UPDATE claims SET resume_heard_at = :at WHERE claim_id = :id",
        at=now(),
        id=claim_id,
    )
    return {"status": "heard"}


# The improver's rounds. The agent's service works a round and records it here;
# handlers start, stop, approve and reject from the dashboard.

ROUND_JSON = ("settings", "before", "after", "proposal", "review")


def round_row(conn: Connection, round_id: int) -> dict[str, Any]:
    """A round as recorded, or a 404."""
    found = one(conn, "SELECT * FROM rounds WHERE round_id = :id", id=round_id)
    if found is None:
        raise HTTPException(404, f"There is no round {round_id}")
    for key in ROUND_JSON:
        found[key] = json.loads(found[key]) if found[key] else None
    return found


def open_round(conn: Connection, round_id: int) -> dict[str, Any]:
    """A round still open, or a 409: a stopped round records nothing more."""
    found = round_row(conn, round_id)
    if found["stage"] not in OPEN:
        raise HTTPException(409, f"Round {round_id} is {found['stage']}")
    return found


def round_spent(conn: Connection, round_id: int) -> dict[str, float]:
    """What a round has spent: the improver, its evaluations and the judge."""
    spent = one(
        conn,
        "SELECT (SELECT improver_cost FROM rounds WHERE round_id = :id) AS improver,"
        " (SELECT COALESCE(SUM(m.cost), 0) FROM model_calls m JOIN agent_runs r"
        "  ON r.run_id = m.run_id WHERE r.round_id = :id) AS evaluations,"
        " (SELECT COALESCE(SUM(j.cost), 0) FROM judgements j JOIN agent_runs r"
        "  ON r.run_id = j.run_id WHERE r.round_id = :id) AS judge",
        id=round_id,
    ) or {"improver": 0.0, "evaluations": 0.0, "judge": 0.0}
    return {**spent, "total": sum(spent.values())}


def left_to_spend(conn: Connection, found: dict[str, Any]) -> float:
    limit = found["settings"]["round_spending_limit"]
    return limit - round_spent(conn, found["round_id"])["total"]


def afford(conn: Connection, settings: EvaluationSettings) -> None:
    """Refuse a round's evaluation likely to cost more than the round has left."""
    found = open_round(conn, settings.round_id or 0)
    claims = conn.execute(
        text("SELECT COUNT(*) FROM eval_claims WHERE dataset = :dataset"),
        {"dataset": settings.dataset},
    ).scalar_one()
    runs = rows(
        conn,
        "SELECT r.model, (SELECT COALESCE(SUM(cost), 0) FROM model_calls"
        " WHERE run_id = r.run_id) AS cost, (SELECT COUNT(*) FROM run_claims"
        " WHERE run_id = r.run_id) AS claims FROM agent_runs r"
        " WHERE r.kind = 'evaluation' AND r.status <> 'running'",
    )
    highest: dict[str, float] = {}
    for run in runs:
        if run["claims"]:
            per_claim = run["cost"] / run["claims"]
            highest[run["model"]] = max(highest.get(run["model"], 0.0), per_claim)
    base = get_version(found["base_version"], conn)["model"]
    likely = improve.estimate(claims, settings.model, highest, base, models_allowed())
    left = left_to_spend(conn, found)
    if likely > left or left <= 0:
        raise HTTPException(
            409,
            f"Refused: the evaluation could cost about ${likely:.2f} and"
            f" ${max(left, 0):.2f} of the round's spending limit is left",
        )


def round_holds_back(conn: Connection, claim_id: str) -> str | None:
    """Why a round's evaluation starts no new claim, or None."""
    found = one(
        conn,
        "SELECT r.run_id, r.round_id FROM claims c JOIN agent_runs r"
        " ON r.run_id = c.evaluation_id WHERE c.claim_id = :id"
        " AND r.round_id IS NOT NULL",
        id=claim_id,
    )
    if found is None:
        return None
    the_round = round_row(conn, found["round_id"])
    if the_round["stage"] == "stopped":
        why = f"Round {found['round_id']} was stopped"
    elif left_to_spend(conn, the_round) <= 0:
        why = f"Round {found['round_id']} has spent its limit"
    else:
        return None
    # Its own transaction, since the refusal rolls this request's back.
    with db.connect() as other:
        other.execute(
            text("UPDATE agent_runs SET cut_short = 1 WHERE run_id = :id"),
            {"id": found["run_id"]},
        )
    return why


def round_evaluations(
    conn: Connection, version: int, dataset: str
) -> list[dict[str, Any]]:
    """The whole-set evaluations that rounds ran on a version, oldest first."""
    found = rows(
        conn,
        "SELECT run_id FROM agent_runs WHERE kind = 'evaluation' AND version = :v"
        " AND dataset = :dataset AND tiny = 0 AND round_id IS NOT NULL"
        " AND status = 'finished' ORDER BY run_id",
        v=version,
        dataset=dataset,
    )
    return [get_evaluation(run["run_id"], conn) for run in found]


def scores_of(conn: Connection, version: int) -> dict[str, Any]:
    """A version's scores on both sets: the averages of its rounds' evaluations."""
    return {
        dataset: improve.average(
            [run["measures"] for run in round_evaluations(conn, version, dataset)]
        )
        for dataset in ("evaluation", "held_out")
    }


def add_event(
    conn: Connection, round_id: int, kind: str, words: str, handler_id: str | None
) -> None:
    run_sql(
        conn,
        "INSERT INTO round_events (round_id, at, kind, text, handler_id)"
        " VALUES (:id, :at, :kind, :text, :handler)",
        id=round_id,
        at=now(),
        kind=kind,
        text=words,
        handler=handler_id,
    )


def end_round(conn: Connection, round_id: int, status: str, why: str) -> None:
    """Finish or stop a round. Stopped before its verdict, the version it was
    trying is rolled back and the current version stays as it was."""
    found = round_row(conn, round_id)
    if found["version_tried"] and found["verdict"] is None:
        run_sql(
            conn,
            "UPDATE config_versions SET verdict = 'rolled_back' WHERE version = :v",
            v=found["version_tried"],
        )
        run_sql(
            conn,
            "UPDATE rounds SET verdict = 'rolled_back', why = :why"
            " WHERE round_id = :id",
            why=f"the round ended before its verdict: {why}",
            id=round_id,
        )
    run_sql(
        conn,
        "UPDATE rounds SET stage = :status, proposal = NULL, finished_at = :at"
        " WHERE round_id = :id",
        status=status,
        at=now(),
        id=round_id,
    )
    if status == "stopped":
        run_sql(
            conn,
            "UPDATE agent_runs SET status = 'stopped', stopped_why = :why,"
            " finished_at = :at WHERE round_id = :id AND status = 'running'",
            why=f"Round {round_id} stopped: {why}"[:300],
            at=now(),
            id=round_id,
        )
    add_event(conn, round_id, status, why, None)


def handler_name(conn: Connection, handler_id: str | None) -> str | None:
    if handler_id is None:
        return None
    return record(conn, "handlers", "handler_id", handler_id)["name"]


def view_claim(conn: Connection, claim: dict[str, Any]) -> dict[str, Any]:
    """One claim of the evaluation set as the improver sees it, beside the handler's."""
    label = one(
        conn,
        "SELECT h.reason, h.reference, e.record FROM handler_decisions h"
        " JOIN eval_claims e ON e.claim_id = h.claim_id WHERE h.claim_id = :id",
        id=claim["original_id"],
    ) or {"reason": "", "reference": "", "record": "{}"}
    section = one(
        conn,
        "SELECT policy_section FROM decisions WHERE claim_id = :id",
        id=claim["claim_id"],
    )
    return {
        "claim_id": claim["original_id"],
        "summary": json.loads(label["record"]).get("summary"),
        "agent": {
            "decision": claim["decision"],
            "payout": claim["payout"],
            "rationale": claim["reason"],
            "section": section["policy_section"] if section else None,
        },
        "handler": {
            "decision": claim["handler_decision"],
            "payout": claim["handler_payout"],
            "reason": label["reason"],
            "reference": label["reference"],
        },
        "judge": {
            "grade": claim["grade"],
            "letter": claim["letter"],
            "same_grounds": judge.yes_no(claim["same_grounds"]),
            "same_section": judge.yes_no(claim["same_section"]),
        },
    }


def earlier_rounds(conn: Connection, before: int) -> list[dict[str, Any]]:
    """What each earlier round tried and how it went, for the improver."""
    found = rows(
        conn,
        "SELECT round_id FROM rounds WHERE round_id < :id ORDER BY round_id",
        id=before,
    )
    summaries = []
    for row in found:
        past = round_row(conn, row["round_id"])
        tried = past["version_tried"]
        version = get_version(tried, conn) if tried else None
        summaries.append(
            {
                "round": past["round_id"],
                "recipe_version": past["recipe_version"],
                "version_tried": tried,
                "model": version and version["model"],
                "reasoning_effort": version and version["reasoning_effort"],
                "reason": past["reason"],
                "verdict": past["verdict"],
                "why": past["why"],
                "held_out_before": past["before"],
                "held_out_after": past["after"],
                "ended": past["stage"],
            }
        )
    return summaries


@app.get(
    "/api/runs/rounds/{round_id}/view",
    operation_id="get_improver_view",
    dependencies=AGENT,
)
def get_improver_view(round_id: int, conn: Conn) -> dict[str, Any]:
    """Get what the improver reads: no claim or reason from the held-out set."""
    found = open_round(conn, round_id)
    current = current_version(conn)
    latest = round_evaluations(conn, current, "evaluation")[-1:]
    claims = latest[0]["claims"] if latest else []
    right = [claim for claim in claims if claim["right"]]
    weakest = sorted(right, key=lambda c: (c["grade"] is None, c["grade"] or 0))[:5]
    settings = found["settings"]
    return {
        "current_version": get_version(current, conn),
        "scores": scores_of(conn, current),
        "evaluation_set": {
            "wrong": [view_claim(conn, c) for c in claims if not c["right"]],
            "explained_least_well": [view_claim(conn, c) for c in weakest],
        },
        "earlier_rounds": earlier_rounds(conn, round_id),
        "objectives_on_the_held_out_set": settings["objectives"],
        "noise": settings["noise"],
        "tolerance": settings["tolerance"],
        "rule": improve.RULE,
        "spending_left": round(left_to_spend(conn, found), 4),
        "models_allowed": models_allowed(),
    }


def new_round(conn: Connection, started_by: str) -> dict[str, Any]:
    """Create a round, working to the settings and recipe as they stand now, on a
    new thread, so a reseed never meets an old round's saves."""
    still_open = one(
        conn,
        f"SELECT round_id FROM rounds WHERE stage IN {OPEN}",  # noqa: S608
    )
    if still_open:
        raise HTTPException(409, f"Round {still_open['round_id']} is still open")
    recipe = conn.execute(text("SELECT MAX(version) FROM recipes")).scalar_one()
    round_id = conn.execute(
        text(
            "INSERT INTO rounds (thread_id, stage, evaluations_done, recipe_version,"
            " base_version, settings, improver_cost, started_by, started_at,"
            " heard_at) VALUES (:thread, 'first_evaluations', 0, :recipe, :base,"
            " :settings, 0, :by, :at, :at) RETURNING round_id"
        ),
        {
            "thread": f"round-{uuid.uuid4().hex}",
            "recipe": recipe,
            "base": current_version(conn),
            "settings": json.dumps(settings_of(conn)),
            "by": started_by,
            "at": now(),
        },
    ).scalar_one()
    add_event(conn, round_id, "started", "Started the round", started_by)
    return get_round_state(round_id, conn)


@app.get(
    "/api/runs/rounds/{round_id}", operation_id="get_round_state", dependencies=AGENT
)
def get_round_state(round_id: int, conn: Conn) -> dict[str, Any]:
    """Get a round's state for the agent's service, with what it has left to spend."""
    found = round_row(conn, round_id)
    scores = scores_of(conn, found["base_version"])
    recipe = conn.execute(
        text("SELECT recipe FROM recipes WHERE version = :v"),
        {"v": found["recipe_version"]},
    ).scalar_one()
    return {
        **found,
        "recipe": recipe,
        # How many whole-set evaluations rounds have run on the current version.
        "base_runs": {
            dataset: (scores[dataset] or {"runs": 0})["runs"]
            for dataset in ("evaluation", "held_out")
        },
        "spending_left": left_to_spend(conn, found),
    }


@app.post(
    "/api/runs/rounds/{round_id}/stage",
    operation_id="update_round_stage",
    dependencies=AGENT,
)
def update_round_stage(round_id: int, stage: RoundStage, conn: Conn) -> dict[str, Any]:
    """Record where an open round has got to."""
    open_round(conn, round_id)
    run_sql(
        conn,
        "UPDATE rounds SET stage = :stage, evaluations_done = :done"
        " WHERE round_id = :id",
        stage=stage.stage,
        done=stage.evaluations_done,
        id=round_id,
    )
    return get_round_state(round_id, conn)


@app.post(
    "/api/runs/rounds/{round_id}/proposal",
    operation_id="record_proposal",
    dependencies=AGENT,
)
def record_proposal(round_id: int, proposal: Proposal, conn: Conn) -> dict[str, Any]:
    """Record a proposal from the improver, which waits for a handler."""
    open_round(conn, round_id)
    stage = "waiting_for_change" if proposal.kind == "change" else "waiting_for_recipe"
    made = conn.execute(
        text(
            "SELECT COUNT(*) FROM round_events WHERE round_id = :id"
            " AND kind = 'proposed'"
        ),
        {"id": round_id},
    ).scalar_one()
    run_sql(
        conn,
        "UPDATE rounds SET stage = :stage, proposal = :proposal WHERE round_id = :id",
        stage=stage,
        proposal=json.dumps({**proposal.model_dump(), "proposal_id": made + 1}),
        id=round_id,
    )
    what = "a change" if proposal.kind == "change" else "a new recipe"
    add_event(conn, round_id, "proposed", f"The improver proposed {what}", None)
    return get_round_state(round_id, conn)


def record_review(
    conn: Connection, round_id: int, decision: str, message: str, handler_id: str
) -> int:
    """Record a handler's approval or rejection of the proposal waiting, which the
    agent carries the round on from; returns the proposal's id."""
    found = open_round(conn, round_id)
    proposal = found["proposal"]
    if proposal is None:
        raise HTTPException(409, f"Round {round_id} has no proposal waiting")
    kind = "change" if proposal["kind"] == "change" else "recipe"
    words = f"Approved the {kind}"
    if decision == "reject":
        words = f"Rejected the {kind}: {message}"
    review = {
        "proposal_id": proposal["proposal_id"],
        "decision": decision,
        "message": message,
        "handler_id": handler_id,
        "proposal": proposal,
    }
    run_sql(
        conn,
        "UPDATE rounds SET stage = 'improving', proposal = NULL, review = :review,"
        " heard_at = :at WHERE round_id = :id AND proposal IS NOT NULL",
        review=json.dumps(review),
        at=now(),
        id=round_id,
    )
    add_event(conn, round_id, decision, words, handler_id)
    return proposal["proposal_id"]


def undo_review(round_id: int) -> Callable[[str], None]:
    """What the app does when the agent didn't take a review: clear it, so the
    proposal waits for a review again."""

    def undo(_: str) -> None:
        with db.connect() as conn:
            found = round_row(conn, round_id)
            review = found["review"]
            if found["stage"] != "improving" or review is None:
                return
            proposal = review["proposal"]
            stage = "waiting_for_change"
            if proposal["kind"] != "change":
                stage = "waiting_for_recipe"
            run_sql(
                conn,
                "UPDATE rounds SET stage = :stage, proposal = :proposal,"
                " review = NULL WHERE round_id = :id",
                stage=stage,
                proposal=json.dumps(proposal),
                id=round_id,
            )
            run_sql(
                conn,
                "DELETE FROM round_events WHERE event_id = (SELECT MAX(event_id)"
                " FROM round_events WHERE round_id = :id)",
                id=round_id,
            )

    return undo


@app.post(
    "/api/runs/rounds/{round_id}/heard",
    operation_id="record_round_heard",
    dependencies=AGENT,
)
def record_round_heard(round_id: int, conn: Conn) -> dict[str, str]:
    """Record that the agent is still working a round and its evaluation."""
    round_row(conn, round_id)
    run_sql(
        conn,
        "UPDATE rounds SET heard_at = :at WHERE round_id = :id",
        at=now(),
        id=round_id,
    )
    return {"status": "heard"}


@app.post(
    "/api/runs/rounds/{round_id}/versions",
    operation_id="create_version",
    dependencies=AGENT,
)
def create_version(round_id: int, new: NewVersion, conn: Conn) -> dict[str, Any]:
    """Save an approved change as a new version, under test until its verdict."""
    open_round(conn, round_id)
    version = conn.execute(
        text("SELECT MAX(version) FROM config_versions")
    ).scalar_one()
    run_sql(
        conn,
        "INSERT INTO config_versions (version, instructions, model, reasoning_effort,"
        " reason, proposed_by, approved_by, created_at) VALUES (:version,"
        " :instructions, :model, :reasoning_effort, :reason, :by, :approved_by, :at)",
        version=version + 1,
        by=f"Round {round_id}",
        at=now(),
        **{**new.model_dump(), "approved_by": handler_name(conn, new.approved_by)},
    )
    run_sql(
        conn,
        "UPDATE rounds SET version_tried = :version, reason = :reason"
        " WHERE round_id = :id",
        version=version + 1,
        reason=new.reason,
        id=round_id,
    )
    return get_version(version + 1, conn)


@app.post(
    "/api/runs/rounds/{round_id}/verdict",
    operation_id="decide_version",
    dependencies=AGENT,
)
def decide_version(round_id: int, conn: Conn) -> dict[str, Any]:
    """Keep the version under test or roll it back by the rule, on held-out runs."""
    found = open_round(conn, round_id)
    tried = found["version_tried"]
    if tried is None:
        raise HTTPException(409, f"Round {round_id} has no version under test")
    before = scores_of(conn, found["base_version"])["held_out"]
    runs = round_evaluations(conn, tried, "held_out")
    stopped = one(
        conn,
        "SELECT 1 FROM agent_runs WHERE round_id = :id AND version = :v"
        " AND status = 'stopped'",
        id=round_id,
        v=tried,
    )
    after = improve.average([run["measures"] for run in runs])
    if stopped or after is None or before is None or len(runs) < 2:  # noqa: PLR2004
        keep = False
        why = "its evaluations were stopped, or the round couldn't afford them"
    else:
        keep, why = improve.keep_or_roll_back(after, before, found["settings"])
    verdict = "kept" if keep else "rolled_back"
    run_sql(
        conn,
        "UPDATE config_versions SET verdict = :verdict WHERE version = :v",
        verdict=verdict,
        v=tried,
    )
    run_sql(
        conn,
        "UPDATE rounds SET stage = 'verdict', verdict = :verdict, why = :why,"
        " before = :before, after = :after WHERE round_id = :id",
        verdict=verdict,
        why=why,
        before=json.dumps(before),
        after=json.dumps(after),
        id=round_id,
    )
    word = "Kept" if keep else "Rolled back"
    add_event(conn, round_id, verdict, f"{word} version {tried}: {why}", None)
    return {
        "verdict": verdict,
        "why": why,
        "held_out_before": before,
        "held_out_after": after,
        "evaluation_after": scores_of(conn, tried)["evaluation"],
        "current_version": current_version(conn),
    }


@app.post(
    "/api/runs/rounds/{round_id}/recipes",
    operation_id="create_recipe",
    dependencies=AGENT,
)
def create_recipe(round_id: int, new: NewRecipe, conn: Conn) -> dict[str, Any]:
    """Save an approved recipe as the recipe's next version."""
    open_round(conn, round_id)
    version = conn.execute(text("SELECT MAX(version) FROM recipes")).scalar_one() + 1
    run_sql(
        conn,
        "INSERT INTO recipes (version, recipe, reason, proposed_by, approved_by,"
        " created_at) VALUES (:version, :recipe, :reason, :by, :approved_by, :at)",
        version=version,
        recipe=new.recipe,
        reason=new.reason,
        by=f"Round {round_id}",
        approved_by=handler_name(conn, new.approved_by),
        at=now(),
    )
    return {"version": version}


@app.post(
    "/api/runs/rounds/{round_id}/cost",
    operation_id="record_round_cost",
    dependencies=AGENT,
)
def record_round_cost(round_id: int, cost: RoundCost, conn: Conn) -> dict[str, Any]:
    """Record the cost of one of the improver's model calls with its round."""
    open_round(conn, round_id)
    run_sql(
        conn,
        "UPDATE rounds SET improver_cost = improver_cost + :cost WHERE round_id = :id",
        cost=cost.cost,
        id=round_id,
    )
    return {"spending_left": left_to_spend(conn, round_row(conn, round_id))}


@app.post(
    "/api/runs/rounds/{round_id}/finish",
    operation_id="finish_round",
    dependencies=AGENT,
)
def finish_round(round_id: int, end: RoundEnd, conn: Conn) -> dict[str, Any]:
    """Finish an open round, or mark it stopped."""
    open_round(conn, round_id)
    end_round(conn, round_id, end.status, end.why)
    return round_row(conn, round_id)


def round_evaluation(conn: Connection, run_id: int) -> dict[str, Any]:
    """One of a round's evaluations, with its measures once it has finished."""
    run = get_evaluation(run_id, conn)
    return {
        **{key: run[key] for key in ("run_id", "dataset", "version", "status")},
        "claims": len(run["claims"]),
        "measures": run["measures"] if run["status"] == "finished" else None,
    }


def round_detail(conn: Connection, round_id: int) -> dict[str, Any]:
    """A round as the Improvement page shows it."""
    found = round_row(conn, round_id)
    events = rows(
        conn,
        "SELECT at, kind, text, handler_id FROM round_events WHERE round_id = :id"
        " ORDER BY event_id",
        id=round_id,
    )
    for event in events:
        event["handler"] = handler_name(conn, event.pop("handler_id"))
    runs = [
        round_evaluation(conn, run["run_id"])
        for run in rows(
            conn,
            "SELECT run_id FROM agent_runs WHERE round_id = :id ORDER BY run_id",
            id=round_id,
        )
    ]
    proposal = found["proposal"]
    if proposal:
        proposal = {**proposal, **proposed_changes(conn, found, proposal)}
    tried = found["version_tried"]
    return {
        **found,
        "proposal": proposal,
        "started_by": handler_name(conn, found["started_by"]),
        "events": events,
        "evaluations": runs,
        "spent": round_spent(conn, round_id),
        "version": get_version(tried, conn) if tried else None,
    }


def proposed_changes(
    conn: Connection, found: dict[str, Any], proposal: dict[str, Any]
) -> dict[str, Any]:
    """What a proposal would change, beside what is in place now."""
    args = proposal["args"]
    if proposal["kind"] == "recipe":
        recipe = conn.execute(
            text("SELECT recipe FROM recipes ORDER BY version DESC LIMIT 1")
        ).scalar_one()
        return {"changes": diff.changes(recipe, args.get("recipe", ""))}
    current = get_version(found["base_version"], conn)
    return {
        "changes": diff.changes(current["instructions"], args.get("instructions", "")),
        "model_before": current["model"],
        "reasoning_effort_before": current["reasoning_effort"],
    }


@app.get("/api/rounds", operation_id="list_rounds", dependencies=SIGNED_IN)
def list_rounds(conn: Conn) -> dict[str, Any]:
    """List the rounds, newest first, the held-out scores of each version tried, and
    the current version, which the next round builds on."""
    found = rows(conn, "SELECT round_id FROM rounds ORDER BY round_id DESC")
    rounds = [round_detail(conn, row["round_id"]) for row in found]
    tried = sorted(
        {1, *(r["version_tried"] for r in rounds if r["version_tried"])},
    )
    held_out_runs = [
        run
        for found_round in rounds[::-1]
        for run in found_round["evaluations"]
        if run["dataset"] == "held_out" and run["measures"]
    ]
    chart = []
    for version in tried:
        held_out = improve.average(
            [run["measures"] for run in held_out_runs if run["version"] == version]
        )
        if held_out:
            chart.append(
                {
                    "version": version,
                    "model": get_version(version, conn)["model"],
                    "accuracy": held_out["accuracy"],
                    "grade": held_out["grade"],
                    "verdict": get_verdict(conn, version),
                }
            )
    still_open = next((r["round_id"] for r in rounds if r["stage"] in OPEN), None)
    return {
        "rounds": rounds,
        "open": still_open,
        "chart": chart,
        "current": current_version(conn),
    }


def get_verdict(conn: Connection, version: int) -> str | None:
    return conn.execute(
        text("SELECT verdict FROM config_versions WHERE version = :v"), {"v": version}
    ).scalar_one()


@app.get("/api/recipes", operation_id="list_recipes", dependencies=SIGNED_IN)
def list_recipes(conn: Conn) -> list[dict[str, Any]]:
    """List the improver's recipe in versions, newest first, with what each changed."""
    recipes = rows(conn, "SELECT * FROM recipes ORDER BY version")
    before = ""
    for recipe in recipes:
        recipe["changes"] = diff.changes(before, recipe["recipe"])
        before = recipe["recipe"]
    return recipes[::-1]


@app.post("/api/rounds", operation_id="start_round")
def start_round(handler: Handler) -> dict[str, Any]:
    """Create an improvement round for the agent to work."""
    senior(handler, "start a round")
    with db.connect() as conn:
        nothing_going(conn)
        created = new_round(conn, handler["handler_id"])
    round_id = created["round_id"]

    def undo(why: str) -> None:
        with db.connect() as conn:
            end_round(conn, round_id, "stopped", why)

    agent_service.start({"operation": "work_round", "round_id": round_id}, undo)
    return created


@app.post("/api/rounds/{round_id}/stop", operation_id="stop_round")
def stop_round(round_id: int, handler: Handler, conn: Conn) -> dict[str, Any]:
    """Stop an open round; the agent records nothing more for it."""
    senior(handler, "stop a round")
    open_round(conn, round_id)
    end_round(conn, round_id, "stopped", f"Stopped by {handler['name']}")
    return round_row(conn, round_id)


def decide(
    round_id: int, handler: dict[str, Any], decision: str, message: str
) -> dict[str, Any]:
    """Record a handler's review of the proposal waiting, for the agent to carry
    the round on from."""
    senior(handler, "approve or reject the improver's proposals")
    with db.connect() as conn:
        nothing_going(conn)
        proposal_id = record_review(
            conn, round_id, decision, message, handler["handler_id"]
        )
    carry_on = {
        "operation": "carry_round_on",
        "round_id": round_id,
        "proposal_id": proposal_id,
    }
    agent_service.start(carry_on, undo_review(round_id))
    with db.connect() as conn:
        return get_round_state(round_id, conn)


@app.post("/api/rounds/{round_id}/approve", operation_id="approve_proposal")
def approve_proposal(round_id: int, handler: Handler) -> dict[str, Any]:
    """Approve the improver's proposal waiting in a round."""
    return decide(round_id, handler, "approve", "")


@app.post("/api/rounds/{round_id}/reject", operation_id="reject_proposal")
def reject_proposal(
    round_id: int, rejection: HandlerDecision, handler: Handler
) -> dict[str, Any]:
    """Reject the improver's proposal, with a reason the improver reads."""
    if not rejection.message.strip():
        raise HTTPException(422, "Say why, so the improver can do better")
    return decide(round_id, handler, "reject", rejection.message)


# The reads the Copilot needs that the dashboard didn't have, for a signed-in handler.


@app.get("/api/customers", operation_id="find_customers", dependencies=SIGNED_IN)
def find_customers(name: str, conn: Conn) -> list[dict[str, str]]:
    """Find customers whose name contains the words given, any case."""
    words = name.lower().split()
    found = [
        json.loads(row["record"]) for row in rows(conn, "SELECT record FROM customers")
    ]
    return [
        {"customer_id": c["customer_id"], "name": c["name"]}
        for c in found
        if all(word in c["name"].lower() for word in words)
    ]


@app.get(
    "/api/customers/{customer_id}", operation_id="get_customer", dependencies=SIGNED_IN
)
def get_customer(customer_id: str, conn: Conn) -> dict[str, Any]:
    """Get a customer with their policies, earlier claims and claims in our queue."""
    customer = record(conn, "customers", "customer_id", customer_id)
    policies = [
        policy
        for policy in (
            json.loads(row["record"])
            for row in rows(conn, "SELECT record FROM policies")
        )
        if policy["customer_id"] == customer_id
    ]
    queue = [
        claim
        for claim in list_claims(conn)
        if record(conn, "claims", "claim_id", claim["claim_id"])["customer_id"]
        == customer_id
    ]
    return {**customer, "policies": policies, "claims_in_queue": queue}


@app.get(
    "/api/dispatches/{run_id}", operation_id="get_dispatch", dependencies=SIGNED_IN
)
def get_dispatch(run_id: int, conn: Conn) -> dict[str, Any]:
    """Get one dispatch with its claims, cost, time and, once it ends, its summary."""
    run = get_run(run_id, conn)
    if run["kind"] != "dispatch":
        raise HTTPException(404, f"There is no dispatch {run_id}")
    run["summary"] = None if run["status"] == "running" else summarize(run["claims"])
    return run


@app.get(
    "/api/evaluations/{run_id}/measures",
    operation_id="get_evaluation_measures",
    dependencies=SIGNED_IN,
)
def get_evaluation_measures(run_id: int, conn: Conn) -> dict[str, Any]:
    """Get an evaluation's status and measures, without its claims."""
    found = get_evaluation(run_id, conn)
    return {key: value for key, value in found.items() if key != "claims"}


@app.get(
    "/api/payouts/over-limit",
    operation_id="get_over_limit_payouts",
    dependencies=SIGNED_IN,
)
def get_over_limit_payouts(conn: Conn) -> dict[str, Any]:
    """Count the queue's claims paid over the approval limit, and those signed off."""
    limit = settings_of(conn)["approval_limit"]
    paid = rows(
        conn,
        "SELECT d.claim_id, d.signed_off_by FROM decisions d"
        " JOIN claims c ON c.claim_id = d.claim_id"
        " WHERE c.evaluation_id IS NULL AND d.paid_amount > :limit"
        " ORDER BY d.claim_id",
        limit=limit,
    )
    return {
        "approval_limit": limit,
        "paid_over_limit": len(paid),
        "signed_off": sum(row["signed_off_by"] is not None for row in paid),
        "claims": [row["claim_id"] for row in paid],
    }


# The Copilot's conversations. The dashboard sends each message and each answer to a
# confirmation with the handler's sign-in, which the app passes to the Copilot and
# never saves; the Copilot reports its steps back with the same sign-in.

# A turn still working this long after it started, or was answered, is stopped.
TURN_MINUTES = 20


class CopilotMessage(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ConfirmationAnswer(BaseModel):
    sign_off: bool = Field(description="Sign off and pay, or cancel")


COPILOT_KINDS = Literal["message", "answer", "tool", "memory", "confirmation", "error"]
STEP_STATES = Literal["working", "done", "refused", "failed", "waiting"]


class CopilotStep(BaseModel):
    kind: COPILOT_KINDS
    text: str = Field(description="What the card or message says")
    detail: dict[str, Any] = Field(description="The step's detail, or {}")
    state: STEP_STATES


class CopilotStepUpdate(BaseModel):
    text: str
    detail: dict[str, Any]
    state: STEP_STATES
    seconds: float = Field(ge=0)


class PauseFor(BaseModel):
    claim_id: str = Field(description="The claim the handler is asked to sign off")


class TurnEnd(BaseModel):
    answer: str
    model_calls: int = Field(ge=0)
    cost: float = Field(ge=0, description="US dollars, as OpenRouter reports it")
    seconds: float = Field(ge=0)


class TurnFailure(BaseModel):
    why: str = Field(max_length=500)


def own_conversation(
    conn: Connection, conversation_id: str, handler: dict[str, Any]
) -> dict[str, Any]:
    """A conversation of the signed-in handler's, or a 404 or 403."""
    found = one(
        conn,
        "SELECT * FROM conversations WHERE conversation_id = :id",
        id=conversation_id,
    )
    if found is None:
        raise HTTPException(404, f"There is no conversation {conversation_id}")
    if found["handler_id"] != handler["handler_id"]:
        raise HTTPException(403, "This conversation is another handler's")
    return found


def turn_status(conversation: dict[str, Any]) -> str:
    """Where the turn stands: a turn working for too long has stopped."""
    working = conversation["status"] == "working"
    if working and conversation["turn_started_at"] < ago(TURN_MINUTES):
        return "stopped"
    return conversation["status"]


def add_copilot_step(conn: Connection, conversation_id: str, step: CopilotStep) -> int:
    return conn.execute(
        text(
            "INSERT INTO copilot_steps (conversation_id, at, kind, text, detail, state)"
            " VALUES (:id, :at, :kind, :text, :detail, :state) RETURNING step_id"
        ),
        {
            "id": conversation_id,
            "at": now(),
            "kind": step.kind,
            "text": step.text,
            "detail": json.dumps(step.detail),
            "state": step.state,
        },
    ).scalar_one()


def set_turn(conn: Connection, conversation_id: str, status: str) -> None:
    run_sql(
        conn,
        "UPDATE conversations SET status = :status, turn_started_at = :at"
        " WHERE conversation_id = :id",
        status=status,
        at=now(),
        id=conversation_id,
    )


def hand_to_copilot(conversation_id: str, payload: dict[str, Any]) -> None:
    """Pass a turn or an answer to the Copilot; when it isn't taken, the turn fails
    with the reason."""
    try:
        copilot_service.send(payload)
    except agent_service.NotTaken as error:
        with db.connect() as conn:
            fail_turn_with(conn, conversation_id, error.reason)
        raise HTTPException(503, error.reason) from error
    except agent_service.MaybeTaken as error:
        raise HTTPException(504, agent_service.UNSURE) from error


def fail_turn_with(conn: Connection, conversation_id: str, why: str) -> None:
    add_copilot_step(
        conn,
        conversation_id,
        CopilotStep(kind="error", text=why, detail={}, state="failed"),
    )
    run_sql(
        conn,
        "UPDATE conversations SET status = 'failed' WHERE conversation_id = :id",
        id=conversation_id,
    )


def take_turn(credentials: Bearer, conversation_id: str, message: str) -> None:
    """Record the handler's message, start the turn, and pass it to the Copilot."""
    with db.connect() as conn:
        handler = handler_for(credentials.credentials, conn)
        found = own_conversation(conn, conversation_id, handler)
        status = turn_status(found)
        if status == "working":
            raise HTTPException(
                409, "The Copilot is still working on your last message"
            )
        if status == "waiting":
            raise HTTPException(409, "Please answer the confirmation first")
        add_copilot_step(
            conn,
            conversation_id,
            CopilotStep(kind="message", text=message, detail={}, state="done"),
        )
        set_turn(conn, conversation_id, "working")
    payload = {
        "operation": "turn",
        "conversation_id": conversation_id,
        "message": message,
        "token": credentials.credentials,
    }
    hand_to_copilot(conversation_id, payload)


@app.get("/api/conversations", operation_id="list_conversations")
def list_conversations(handler: Handler, conn: Conn) -> list[dict[str, Any]]:
    """List the signed-in handler's conversations, newest first."""
    return rows(
        conn,
        "SELECT conversation_id, title, created_at FROM conversations"
        " WHERE handler_id = :handler ORDER BY created_at DESC, conversation_id",
        handler=handler["handler_id"],
    )


@app.post("/api/conversations", operation_id="start_conversation")
def start_conversation(start: CopilotMessage, credentials: Bearer) -> dict[str, Any]:
    """Start a conversation with the Copilot with the handler's first message."""
    conversation_id = str(uuid.uuid4())
    with db.connect() as conn:
        handler = handler_for(credentials.credentials, conn)
        run_sql(
            conn,
            "INSERT INTO conversations (conversation_id, handler_id, title, status,"
            " created_at, turn_started_at) VALUES (:id, :handler, :title, 'idle',"
            " :at, :at)",
            id=conversation_id,
            handler=handler["handler_id"],
            title=start.message[:80],
            at=now(),
        )
    take_turn(credentials, conversation_id, start.message)
    return {"conversation_id": conversation_id}


@app.post("/api/conversations/{conversation_id}/messages", operation_id="send_message")
def send_message(
    conversation_id: str, sent: CopilotMessage, credentials: Bearer
) -> dict[str, str]:
    """Send the Copilot the handler's next message in a conversation."""
    take_turn(credentials, conversation_id, sent.message)
    return {"status": "working"}


@app.get("/api/conversations/{conversation_id}", operation_id="get_conversation")
def get_conversation(
    conversation_id: str, handler: Handler, conn: Conn
) -> dict[str, Any]:
    """Get a conversation with its steps and where its turn stands."""
    found = own_conversation(conn, conversation_id, handler)
    steps = rows(
        conn,
        "SELECT step_id, at, kind, text, detail, state, seconds FROM copilot_steps"
        " WHERE conversation_id = :id ORDER BY step_id",
        id=conversation_id,
    )
    for step in steps:
        step["detail"] = json.loads(step["detail"])
    return {
        "conversation_id": conversation_id,
        "title": found["title"],
        "status": turn_status(found),
        "turn_started_at": found["turn_started_at"],
        "steps": steps,
    }


@app.post(
    "/api/conversations/{conversation_id}/confirmation",
    operation_id="answer_confirmation",
)
def answer_confirmation(
    conversation_id: str, answer: ConfirmationAnswer, credentials: Bearer
) -> dict[str, str]:
    """Answer the confirmation waiting: sign off and pay, or cancel."""
    with db.connect() as conn:
        handler = handler_for(credentials.credentials, conn)
        found = own_conversation(conn, conversation_id, handler)
        if found["status"] != "waiting":
            raise HTTPException(409, "No confirmation is waiting")
        waiting = one(
            conn,
            "SELECT step_id, detail FROM copilot_steps WHERE conversation_id = :id"
            " AND kind = 'confirmation' AND state = 'waiting'",
            id=conversation_id,
        )
        if waiting:
            detail = {
                **json.loads(waiting["detail"]),
                "answer": "sign_off" if answer.sign_off else "cancel",
            }
            run_sql(
                conn,
                "UPDATE copilot_steps SET state = :state, detail = :detail"
                " WHERE step_id = :step",
                state="done" if answer.sign_off else "refused",
                detail=json.dumps(detail),
                step=waiting["step_id"],
            )
        set_turn(conn, conversation_id, "working")
    payload = {
        "operation": "answer",
        "conversation_id": conversation_id,
        "sign_off": answer.sign_off,
        "token": credentials.credentials,
    }
    hand_to_copilot(conversation_id, payload)
    return {"status": "working"}


@app.post(
    "/api/conversations/{conversation_id}/steps", operation_id="record_copilot_step"
)
def record_copilot_step(
    conversation_id: str, step: CopilotStep, handler: Handler, conn: Conn
) -> dict[str, int]:
    """Record one of the Copilot's steps in a conversation, as it takes it."""
    own_conversation(conn, conversation_id, handler)
    step_id = add_copilot_step(conn, conversation_id, step)
    return {"step_id": step_id}


@app.put(
    "/api/conversations/{conversation_id}/steps/{step_id}",
    operation_id="update_copilot_step",
)
def update_copilot_step(
    conversation_id: str,
    step_id: int,
    update: CopilotStepUpdate,
    handler: Handler,
    conn: Conn,
) -> dict[str, int]:
    """Update one of the Copilot's steps: done, refused or failed, and how long."""
    own_conversation(conn, conversation_id, handler)
    changed = run_sql(
        conn,
        "UPDATE copilot_steps SET text = :text, detail = :detail, state = :state,"
        " seconds = :seconds WHERE step_id = :step AND conversation_id = :id",
        text=update.text,
        detail=json.dumps(update.detail),
        state=update.state,
        seconds=update.seconds,
        step=step_id,
        id=conversation_id,
    )
    if not changed:
        raise HTTPException(404, f"There is no step {step_id}")
    return {"step_id": step_id}


@app.post("/api/conversations/{conversation_id}/pause", operation_id="pause_turn")
def pause_turn(
    conversation_id: str, pause: PauseFor, handler: Handler, conn: Conn
) -> dict[str, Any]:
    """Pause the turn for the handler to confirm a sign-off, with the card read from
    our records: the claim, the customer, the amount and the agent's reason."""
    own_conversation(conn, conversation_id, handler)
    claim = get_claim(pause.claim_id, conn)
    decision = claim["decision"]
    if claim["status"] != "waiting_for_signoff" or decision is None:
        raise HTTPException(409, f"{pause.claim_id} is not waiting for sign-off")
    customer = record(conn, "customers", "customer_id", claim["customer_id"])
    card = {
        "claim_id": pause.claim_id,
        "customer": customer["name"],
        "customer_id": customer["customer_id"],
        "amount": decision["payout"],
        "reason": decision["reason"],
    }
    question = f"Sign off {pause.claim_id} and pay ${decision['payout']:,.2f}?"
    add_copilot_step(
        conn,
        conversation_id,
        CopilotStep(kind="confirmation", text=question, detail=card, state="waiting"),
    )
    run_sql(
        conn,
        "UPDATE conversations SET status = 'waiting' WHERE conversation_id = :id",
        id=conversation_id,
    )
    return card


@app.post("/api/conversations/{conversation_id}/finish", operation_id="finish_turn")
def finish_turn(
    conversation_id: str, end: TurnEnd, handler: Handler, conn: Conn
) -> dict[str, str]:
    """End the turn with the Copilot's answer, its model calls, their cost and time."""
    own_conversation(conn, conversation_id, handler)
    detail = {"model_calls": end.model_calls, "cost": end.cost, "seconds": end.seconds}
    add_copilot_step(
        conn,
        conversation_id,
        CopilotStep(kind="answer", text=end.answer, detail=detail, state="done"),
    )
    run_sql(
        conn,
        "UPDATE conversations SET status = 'idle' WHERE conversation_id = :id",
        id=conversation_id,
    )
    return {"status": "idle"}


@app.post("/api/conversations/{conversation_id}/fail", operation_id="fail_turn")
def fail_turn(
    conversation_id: str, failure: TurnFailure, handler: Handler, conn: Conn
) -> dict[str, str]:
    """End the turn as failed, with a short message saying what went wrong."""
    own_conversation(conn, conversation_id, handler)
    fail_turn_with(conn, conversation_id, failure.why)
    return {"status": "failed"}


# Last, so every API route matches first.
@app.api_route(
    "/{path:path}",
    methods=["GET", "HEAD", "POST", "PUT", "DELETE"],
    operation_id="get_dashboard",
    include_in_schema=False,
)
def get_dashboard(path: str, request: Request) -> FileResponse:
    """Serve the dashboard's build: its files, and index.html for its pages."""
    api = path.partition("/")[0] == "api"
    if api or request.method not in ("GET", "HEAD") or not DASHBOARD.is_dir():
        raise HTTPException(404, "Not Found")
    found = (DASHBOARD / path).resolve()
    if path and found.is_file() and found.is_relative_to(DASHBOARD.resolve()):
        return FileResponse(found)
    return FileResponse(DASHBOARD / "index.html")


# AWS Lambda's entry point. Nothing seeds the database on Lambda.
handler = Mangum(app, lifespan="off")
