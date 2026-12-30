"""The app's side of the Copilot: conversations, their turns and the new reads."""

import io
import json

import anyio.to_thread
import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from backend import copilot_service, db, main
from backend.main import app
from signins import AGENT, MARCUS, as_handler, record_decision, start_dispatch

DANA = as_handler()


@pytest.fixture
def copilot(monkeypatch):
    """The Copilot takes every turn and answer; lists the payloads."""
    sent = []
    monkeypatch.setattr(copilot_service, "send", sent.append)
    return sent


@pytest.fixture
def client():
    with TestClient(app, headers=DANA) as c:
        yield c


def start(client, message="What needs me?"):
    return client.post("/api/conversations", json={"message": message}).json()[
        "conversation_id"
    ]


def hold_for_sign_off(claim_id="CLM-1002", payout=1150.0):
    agent = TestClient(app, headers=AGENT)
    agent.post(f"/api/claims/{claim_id}/start")
    decision = {
        "decision": "approve",
        "payout": payout,
        "reason": "The suitcase is covered.",
        "policy_section": "5. Baggage",
    }
    record_decision(agent, claim_id, decision)


def test_a_message_starts_a_turn_with_the_sign_in(client, copilot):
    conversation = start(client)
    (payload,) = copilot
    assert payload == {
        "operation": "turn",
        "conversation_id": conversation,
        "message": "What needs me?",
        "token": DANA["Authorization"].removeprefix("Bearer "),
    }
    assert 33 <= len(conversation) <= 100
    found = client.get(f"/api/conversations/{conversation}").json()
    assert found["status"] == "working"
    assert [s["kind"] for s in found["steps"]] == ["message"]
    listed = client.get("/api/conversations").json()
    assert listed[0]["title"] == "What needs me?"


def test_the_sign_in_is_never_saved(client, copilot):
    conversation = start(client)
    token = DANA["Authorization"].removeprefix("Bearer ")
    with db.connect() as conn:
        for table in ("conversations", "copilot_steps"):
            dumped = json.dumps(
                [
                    dict(r)
                    for r in conn.exec_driver_sql(f"SELECT * FROM {table}").mappings()  # noqa: S608
                ]
            )
            assert token not in dumped
    assert conversation


def test_one_turn_at_a_time(client, copilot):
    conversation = start(client)
    again = client.post(
        f"/api/conversations/{conversation}/messages", json={"message": "And?"}
    )
    assert again.status_code == 409
    client.post(
        f"/api/conversations/{conversation}/finish",
        json={"answer": "Nothing.", "model_calls": 1, "cost": 0.001, "seconds": 2},
    )
    after = client.post(
        f"/api/conversations/{conversation}/messages", json={"message": "And?"}
    )
    assert after.status_code == 200
    assert len(copilot) == 2


def test_another_handler_is_refused_a_conversation(client, copilot):
    conversation = start(client)
    marcus = as_handler(MARCUS)
    assert (
        client.get(f"/api/conversations/{conversation}", headers=marcus).status_code
        == 403
    )
    sent = client.post(
        f"/api/conversations/{conversation}/messages",
        json={"message": "Hi"},
        headers=marcus,
    )
    assert sent.status_code == 403
    assert client.get("/api/conversations", headers=marcus).json() == []
    assert client.get("/api/conversations/nope").status_code == 404


def test_a_turn_working_for_20_minutes_shows_as_stopped(client, copilot):
    conversation = start(client)
    with db.connect() as conn:
        conn.exec_driver_sql(
            "UPDATE conversations SET turn_started_at = '2026-01-01T00:00:00+00:00'"
        )
    found = client.get(f"/api/conversations/{conversation}").json()
    assert found["status"] == "stopped"
    carried_on = client.post(
        f"/api/conversations/{conversation}/messages", json={"message": "Again"}
    )
    assert carried_on.status_code == 200


def test_a_failed_turn_then_a_message(client, copilot):
    conversation = start(client)
    client.post(f"/api/conversations/{conversation}/fail", json={"why": "It broke"})
    found = client.get(f"/api/conversations/{conversation}").json()
    assert found["status"] == "failed"
    assert found["steps"][-1] == {
        **found["steps"][-1],
        "kind": "error",
        "text": "It broke",
    }
    sent = client.post(
        f"/api/conversations/{conversation}/messages", json={"message": "Again"}
    )
    assert sent.status_code == 200


def test_a_copilot_that_isn_t_running_fails_the_turn(client):
    sent = client.post("/api/conversations", json={"message": "Hello"})
    assert sent.status_code == 503
    (listed,) = client.get("/api/conversations").json()
    found = client.get(f"/api/conversations/{listed['conversation_id']}").json()
    assert found["status"] == "failed"
    assert found["steps"][-1]["text"] == "The Copilot isn't running"


def test_steps_are_recorded_and_updated(client, copilot):
    conversation = start(client)
    path = f"/api/conversations/{conversation}/steps"
    step = {
        "kind": "tool",
        "text": "get_claim CLM-1001",
        "detail": {},
        "state": "working",
    }
    step_id = client.post(path, json=step).json()["step_id"]
    update = {
        "text": "get_claim CLM-1001",
        "detail": {"result": "{}"},
        "state": "done",
        "seconds": 0.4,
    }
    assert client.put(f"{path}/{step_id}", json=update).status_code == 200
    assert client.put(f"{path}/999", json=update).status_code == 404
    shown = client.get(f"/api/conversations/{conversation}").json()["steps"][-1]
    assert shown["state"] == "done"
    assert shown["seconds"] == 0.4


def test_a_pause_shows_the_card_from_our_records(client, copilot):
    hold_for_sign_off()
    conversation = start(client, "Sign off CLM-1002")
    card = client.post(
        f"/api/conversations/{conversation}/pause", json={"claim_id": "CLM-1002"}
    ).json()
    claim = client.get("/api/claims/CLM-1002").json()
    customer = client.get(f"/api/customers/{claim['customer_id']}").json()
    assert card == {
        "claim_id": "CLM-1002",
        "customer": customer["name"],
        "customer_id": customer["customer_id"],
        "amount": 1150.0,
        "reason": "The suitcase is covered.",
    }
    found = client.get(f"/api/conversations/{conversation}").json()
    assert found["status"] == "waiting"
    with db.connect() as conn:
        conn.exec_driver_sql(
            "UPDATE conversations SET turn_started_at = '2026-01-01T00:00:00+00:00'"
        )
    assert (
        client.get(f"/api/conversations/{conversation}").json()["status"] == "waiting"
    )
    blocked = client.post(
        f"/api/conversations/{conversation}/messages", json={"message": "Hi"}
    )
    assert blocked.json()["detail"] == "Please answer the confirmation first"

    answered = client.post(
        f"/api/conversations/{conversation}/confirmation", json={"sign_off": False}
    )
    assert answered.status_code == 200
    assert copilot[-1]["operation"] == "answer"
    assert copilot[-1]["sign_off"] is False
    found = client.get(f"/api/conversations/{conversation}").json()
    assert found["status"] == "working"
    assert found["steps"][-1]["detail"]["answer"] == "cancel"
    again = client.post(
        f"/api/conversations/{conversation}/confirmation", json={"sign_off": True}
    )
    assert again.status_code == 409


def test_a_pause_needs_a_claim_waiting_for_sign_off(client, copilot):
    conversation = start(client)
    paused = client.post(
        f"/api/conversations/{conversation}/pause", json={"claim_id": "CLM-1001"}
    )
    assert paused.status_code == 409


def test_customers_by_name_and_in_full(client):
    found = client.get("/api/customers", params={"name": "maya PATEL"}).json()
    assert found == [{"customer_id": "CUS-3001", "name": "Maya Patel"}]
    maya = client.get("/api/customers/CUS-3001").json()
    assert maya["policies"][0]["policy_id"] == "POL-2001"
    assert maya["previous_claims"]
    assert all(c["claim_id"].startswith("CLM-") for c in maya["claims_in_queue"])
    assert maya["claims_in_queue"]


def test_a_dispatch_by_its_id(client):
    run = start_dispatch(client)
    found = client.get(f"/api/dispatches/{run['run_id']}").json()
    assert found["status"] == "running"
    assert found["summary"] is None
    evaluation = client.get(f"/api/dispatches/{run['run_id'] + 99}")
    assert evaluation.status_code == 404


def test_payouts_over_the_limit_none_yet_then_one_signed_off(client):
    none = client.get("/api/payouts/over-limit").json()
    assert none == {
        "approval_limit": 1000.0,
        "paid_over_limit": 0,
        "signed_off": 0,
        "claims": [],
    }
    hold_for_sign_off()
    client.post("/api/claims/CLM-1002/sign-off")
    one = client.get("/api/payouts/over-limit").json()
    assert (one["paid_over_limit"], one["signed_off"]) == (1, 1)


class Runtime:
    """boto3's client for Runtime, busy for the first calls."""

    def __init__(self, conflicts):
        self.conflicts, self.sessions = conflicts, []

    def invoke_agent_runtime(self, agentRuntimeArn, runtimeSessionId, payload):  # noqa: N803
        self.sessions.append(runtimeSessionId)
        if len(self.sessions) <= self.conflicts:
            error = {"Error": {"Code": "ConflictException", "Message": "busy"}}
            raise ClientError(error, "InvokeAgentRuntime")  # pyright: ignore[reportArgumentType]
        return {"response": io.BytesIO(b'{"accepted": true}')}


def test_runtime_gets_the_conversation_as_its_session_and_a_conflict_is_retried(
    monkeypatch,
):
    runtime = Runtime(conflicts=2)
    monkeypatch.setattr(copilot_service.boto3, "client", lambda *a, **k: runtime)
    monkeypatch.setattr(copilot_service, "CONFLICT_WAIT", 0)
    monkeypatch.setenv("UNDERCOVER_COPILOT_RUNTIME", "arn:copilot")
    copilot_service.send({"operation": "turn", "conversation_id": "c" * 36})
    assert runtime.sessions == ["c" * 36] * 3


def test_runtime_still_busy_is_not_taken(monkeypatch):
    runtime = Runtime(conflicts=9)
    monkeypatch.setattr(copilot_service.boto3, "client", lambda *a, **k: runtime)
    monkeypatch.setattr(copilot_service, "CONFLICT_WAIT", 0)
    monkeypatch.setenv("UNDERCOVER_COPILOT_RUNTIME", "arn:copilot")
    with pytest.raises(copilot_service.NotTaken):
        copilot_service.send({"operation": "turn", "conversation_id": "c" * 36})
    assert len(runtime.sessions) == copilot_service.CONFLICT_TRIES


def test_the_app_has_threads_for_many_requests_waiting_for_a_connection():
    with TestClient(main.app) as client:
        assert client.portal is not None
        limiter = client.portal.call(anyio.to_thread.current_default_thread_limiter)
        assert limiter.total_tokens == main.THREADS
