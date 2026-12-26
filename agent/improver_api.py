"""The improver's own client for the backend: its view of the results and its
round's records. The claim agent's client in agent/api.py has no way to these, so
the claim agent never reaches the scores or the handlers' decisions."""

import os
from typing import Any

import httpx

BACKEND_URL = "http://localhost:8000"


class Refused(Exception):
    """The backend refused: a stopped round records nothing more, for one."""


def backend() -> httpx.Client:
    """A client for the UnderCover backend."""
    return httpx.Client(base_url=os.getenv("UNDERCOVER_API") or BACKEND_URL, timeout=30)


def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """Call the backend and return its reply, or raise its refusal."""
    with backend() as client:
        response = client.request(
            method,
            path,
            json=body,
            headers={"X-API-Key": os.getenv("UNDERCOVER_API_KEY", "")},
        )
    if not response.is_success:
        raise Refused(response.json().get("detail", response.text))
    return response.json()


def create_round(thread_id: str, handler_id: str) -> dict[str, Any]:
    body = {"thread_id": thread_id, "started_by": handler_id}
    return call("POST", "/api/runs/rounds", body)


def round_state(round_id: int) -> dict[str, Any]:
    return call("GET", f"/api/runs/rounds/{round_id}")


def set_stage(round_id: int, stage: str, done: int = 0) -> None:
    body = {"stage": stage, "evaluations_done": done}
    call("POST", f"/api/runs/rounds/{round_id}/stage", body)


def view(round_id: int) -> dict[str, Any]:
    """What the improver reads: nothing from the held-out set but its scores."""
    return call("GET", f"/api/runs/rounds/{round_id}/view")


def record_proposal(round_id: int, kind: str, args: dict[str, Any]) -> None:
    call("POST", f"/api/runs/rounds/{round_id}/proposal", {"kind": kind, "args": args})


def record_decision(round_id: int, decision: str, message: str, handler: str) -> None:
    body = {"decision": decision, "message": message, "handler_id": handler}
    call("POST", f"/api/runs/rounds/{round_id}/decision", body)


def create_version(round_id: int, change: dict[str, Any]) -> dict[str, Any]:
    return call("POST", f"/api/runs/rounds/{round_id}/versions", change)


def verdict(round_id: int) -> dict[str, Any]:
    return call("POST", f"/api/runs/rounds/{round_id}/verdict")


def create_recipe(round_id: int, recipe: dict[str, Any]) -> dict[str, Any]:
    return call("POST", f"/api/runs/rounds/{round_id}/recipes", recipe)


def record_cost(round_id: int, cost: float) -> float:
    """Record a model call's cost; returns what is left of the round's limit."""
    left = call("POST", f"/api/runs/rounds/{round_id}/cost", {"cost": cost})
    return left["spending_left"]


def finish(round_id: int, status: str, why: str) -> None:
    call("POST", f"/api/runs/rounds/{round_id}/finish", {"status": status, "why": why})
