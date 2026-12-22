"""The UnderCover backend."""

import json
import os
import re
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from backend import agent_service, auth, db, diff, judge, payout, score

DOCUMENTS = {
    "policy_wording": "the policy wording",
    "claims_manual": "the claims manual",
}
MAX_ATTEMPTS = 2


class Step(BaseModel):
    text: str


class Decision(BaseModel):
    decision: Literal["approve", "decline", "refer"]
    payout: float = Field(ge=0, description="US dollars; 0 for a decline or referral")
    reason: str = Field(description="Two or three sentences")
    policy_section: str = Field(description="The section of the wording, such as 3")


class Payment(BaseModel):
    amount: float = Field(description="US dollars, the approved payout")


class Failure(BaseModel):
    reason: str


class DispatchStart(BaseModel):
    n: int = Field(ge=1, le=25, description="How many claim agents work at once")


class RunSettings(BaseModel):
    n: int = Field(ge=1, le=25, description="How many claim agents work at once")
    version: int = Field(description="The configuration version the run uses")
    model: str
    reasoning_effort: str = Field(description="low, or default for MODEL_NAME's")


class EvaluationStart(DispatchStart):
    dataset: Literal["evaluation", "held_out"]
    tiny: bool = Field(description="Only the set's five tiny claims")


class EvaluationSettings(RunSettings):
    dataset: Literal["evaluation", "held_out"]
    tiny: bool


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


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)


def get_db() -> Iterator[Connection]:
    with db.connect() as conn:
        yield conn


Conn = Annotated[Connection, Depends(get_db)]


Bearer = Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())]


def signed_in(credentials: Bearer, conn: Conn) -> dict[str, Any]:
    """The handler whose Supabase sign-in came with the request."""
    email = auth.email_of(credentials.credentials)
    row = one(conn, "SELECT record FROM handlers WHERE email = :email", email=email)
    if row is None:
        raise HTTPException(403, f"{email} isn't one of our handlers")
    return json.loads(row["record"])


Handler = Annotated[dict[str, Any], Depends(signed_in)]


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
    return one(conn, "SELECT * FROM decisions WHERE claim_id = :id", id=claim_id)


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@app.get("/api/claims", operation_id="list_claims")
def list_claims(conn: Conn) -> list[dict[str, Any]]:
    """List the claims queue in order, with each claim's status, decision and timing."""
    queue = rows(
        conn,
        "SELECT c.record, c.status, d.decision, d.payout, d.paid_amount, d.reason,"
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
                "started_at": row["started_at"],
                "decided_at": row["decided_at"],
            }
        )
    return claims


@app.get("/api/claims/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str, conn: Conn) -> dict[str, Any]:
    """Get one claim in full, with its status, decision and the agent's steps."""
    claim = record(conn, "claims", "claim_id", claim_id)
    row = one(
        conn,
        "SELECT status, attempts, evaluation_id FROM claims WHERE claim_id = :id",
        id=claim_id,
    )
    status = row["status"] if row else "waiting"
    steps = rows(
        conn,
        "SELECT at, text FROM steps WHERE claim_id = :id ORDER BY step_id",
        id=claim_id,
    )
    return {
        **claim,
        "status": status,
        "attempts": row["attempts"] if row else 0,
        "evaluation_id": row["evaluation_id"] if row else None,
        "decision": decision_of(conn, claim_id),
        "steps": steps,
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
    return payout.work_out_payout(policy, request, settings_of(conn)["approval_limit"])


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


@app.get("/api/settings", operation_id="get_settings")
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


@app.get("/api/versions/current", operation_id="get_current_version")
def get_current_version(conn: Conn) -> dict[str, Any]:
    """Get the claim agent's current configuration: instructions, model and effort."""
    return get_version(current_version(conn), conn)


@app.get("/api/versions/{version}", operation_id="get_version")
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


@app.get("/api/configuration", operation_id="get_configuration")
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


@app.get("/api/handlers", operation_id="list_handlers")
def list_handlers(conn: Conn) -> list[dict[str, Any]]:
    """List the claims handlers."""
    handlers = rows(conn, "SELECT record FROM handlers ORDER BY handler_id")
    return [json.loads(row["record"]) for row in handlers]


@app.get("/api/me", operation_id="get_signed_in_handler")
def get_signed_in_handler(handler: Handler) -> dict[str, Any]:
    """Get the signed-in handler."""
    return handler


@app.post("/api/claims/{claim_id}/start", operation_id="start_claim")
def start_claim(claim_id: str, conn: Conn) -> dict[str, str]:
    """Mark a waiting claim as in progress, counting the attempt."""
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


@app.post("/api/claims/{claim_id}/fail", operation_id="fail_claim")
def fail_claim(claim_id: str, failure: Failure, conn: Conn) -> dict[str, str]:
    """Put back a failed claim; its second failure leaves it for a handler."""
    if status_of(conn, claim_id) != "in_progress":
        raise HTTPException(409, f"{claim_id} is not in progress")
    return {"status": fail(conn, claim_id, failure.reason)}


def fail(conn: Connection, claim_id: str, reason: str) -> str:
    row = one(conn, "SELECT attempts FROM claims WHERE claim_id = :id", id=claim_id)
    status = "needs_handler" if row and row["attempts"] >= MAX_ATTEMPTS else "waiting"
    set_status(conn, claim_id, status)
    add_step(conn, claim_id, f"Failed: {reason}")
    return status


def add_step(conn: Connection, claim_id: str, step: str) -> None:
    run_sql(
        conn,
        "INSERT INTO steps (claim_id, at, text) VALUES (:id, :at, :text)",
        id=claim_id,
        at=now(),
        text=step,
    )


def new_run(conn: Connection, run: dict[str, Any]) -> int:
    """Record a run: its kind, set and settings."""
    return conn.execute(
        text(
            "INSERT INTO agent_runs (kind, n, dataset, tiny, version, model,"
            " reasoning_effort, status, started_at) VALUES (:kind, :n, :dataset, :tiny,"
            " :version, :model, :reasoning_effort, 'running', :at) RETURNING run_id"
        ),
        {"at": now(), **run},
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
    """Ask the agent's service to dispatch the queue with N claim agents at once."""
    return agent_service.start("/dispatches", start.model_dump())


@app.post("/api/evaluations", operation_id="start_evaluation")
def start_evaluation(start: EvaluationStart, _: Handler) -> dict[str, Any]:
    """Ask the agent's service to evaluate a labelled set with N claim agents."""
    return agent_service.start("/evaluations", start.model_dump())


@app.get("/api/evaluations", operation_id="list_evaluations")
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


@app.get("/api/evaluations/{run_id}", operation_id="get_evaluation")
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


@app.get("/api/dispatches/latest", operation_id="get_latest_dispatch")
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


@app.post("/api/runs/dispatches", operation_id="create_dispatch")
def create_dispatch(settings: RunSettings, conn: Conn) -> dict[str, Any]:
    """Create a dispatch of the claims in progress or waiting, oldest first."""
    found = rows(
        conn,
        "SELECT claim_id, record FROM claims WHERE evaluation_id IS NULL"
        " AND status IN ('in_progress', 'waiting') ORDER BY position",
    )
    oldest_first = sorted(
        found, key=lambda row: json.loads(row["record"])["submitted_on"]
    )
    run = {"kind": "dispatch", "dataset": None, "tiny": 0, **settings.model_dump()}
    run_id = new_run(conn, run)
    add_run_claims(conn, run_id, [row["claim_id"] for row in oldest_first])
    return get_run(run_id, conn)


@app.post("/api/runs/evaluations", operation_id="create_evaluation")
def create_evaluation(settings: EvaluationSettings, conn: Conn) -> dict[str, Any]:
    """Create an evaluation: a copy of each claim in the set, out of the queue."""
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


@app.get("/api/runs/{run_id}", operation_id="get_run")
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


@app.post("/api/runs/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: int, conn: Conn) -> dict[str, str]:
    """Mark a dispatch or evaluation as finished, the judge grading an evaluation."""
    run = run_row(conn, run_id)
    if run["kind"] == "evaluation" and run["status"] == "running":
        grade_evaluation(conn, run)
    run_sql(
        conn,
        "UPDATE agent_runs SET status = 'finished', finished_at = :at"
        " WHERE run_id = :id AND status = 'running'",
        at=now(),
        id=run_id,
    )
    return {"status": "finished"}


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


@app.post("/api/runs/stop", operation_id="stop_runs")
def stop_runs(conn: Conn) -> dict[str, int]:
    """Mark every dispatch or evaluation still running as stopped."""
    stopped = run_sql(
        conn,
        "UPDATE agent_runs SET status = 'stopped', finished_at = :at"
        " WHERE status = 'running'",
        at=now(),
    )
    return {"stopped": stopped}


@app.post("/api/claims/{claim_id}/steps", operation_id="record_step")
def record_step(claim_id: str, step: Step, conn: Conn) -> dict[str, str]:
    """Record one step the agent took on a claim."""
    status_of(conn, claim_id)
    add_step(conn, claim_id, step.text)
    return {"status": "recorded"}


@app.post("/api/claims/{claim_id}/model-calls", operation_id="record_model_call")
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


@app.post("/api/claims/{claim_id}/work", operation_id="record_work")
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


@app.post("/api/claims/{claim_id}/decision", operation_id="record_decision")
def record_decision(claim_id: str, decision: Decision, conn: Conn) -> dict[str, Any]:
    """Record the decision on a claim and return the claim; over $1,000 waits."""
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
    if decision.decision != "approve" and decision.payout != 0:
        raise HTTPException(422, "The payout must be 0 for a decline or referral")
    limit = settings_of(conn)["approval_limit"]
    run_sql(
        conn,
        "INSERT INTO decisions (claim_id, decision, payout, reason, policy_section,"
        " decided_at, approval_limit) VALUES (:id, :decision, :payout, :reason,"
        " :section, :at, :limit)",
        limit=limit,
        id=claim_id,
        decision=decision.decision,
        payout=round(decision.payout, 2),
        reason=decision.reason,
        section=decision.policy_section,
        at=now(),
    )
    over_limit = decision.decision == "approve" and decision.payout > limit
    set_status(conn, claim_id, "waiting_for_signoff" if over_limit else "decided")
    return get_claim(claim_id, conn)


@app.post("/api/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, payment: Payment, conn: Conn) -> dict[str, Any]:
    """Pay an approved claim and return it; over $1,000 needs a sign-off first."""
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


@app.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(
    claim_id: str, handler: Handler, conn: Conn, tasks: BackgroundTasks
) -> dict[str, str]:
    """Sign off an approval over the limit; the agent picks the claim up and pays."""
    if status_of(conn, claim_id) != "waiting_for_signoff":
        raise HTTPException(409, f"{claim_id} is not waiting for sign-off")
    if one(
        conn,
        "SELECT 1 FROM claims WHERE claim_id = :id AND evaluation_id IS NOT NULL",
        id=claim_id,
    ):
        raise HTTPException(409, f"{claim_id} is an evaluation's copy")
    senior(handler, "sign off a payout over the limit")
    run_sql(
        conn,
        "UPDATE decisions SET signed_off_by = :handler, signed_off_at = :at"
        " WHERE claim_id = :id",
        handler=handler["handler_id"],
        at=now(),
        id=claim_id,
    )
    set_status(conn, claim_id, "in_progress")
    # Runs after the sign-off is saved and the response is sent.
    tasks.add_task(agent_service.resume, claim_id)
    return {"status": "in_progress"}
