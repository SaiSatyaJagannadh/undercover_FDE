"""A senior handler sends an approval over the limit back to the agent with a note."""

from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend import agent_service, db
from backend.main import app
from backend.tests.test_write import CLAIM, claim, decide, sign_off
from signins import AGENT, DANA, MARCUS, as_handler, start_dispatch

NOTE = {"note": "The airline paid $350 already. Check it was taken off."}
SETTINGS = {
    "n": 1,
    "version": 1,
    "model": "openai/gpt-6-luna",
    "reasoning_effort": "low",
    "claims": 25,
}


@pytest.fixture
def client():
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
        yield client


def send_back(client, body=NOTE, email=DANA):
    return client.post(f"{CLAIM}/send-back", json=body, headers=as_handler(email))


def test_a_send_back_keeps_the_decision_with_its_note(client, monkeypatch):
    calls = []
    monkeypatch.setattr(
        agent_service.httpx,
        "post",
        lambda url, json, **_: (
            calls.append((url, json)) or httpx.Response(200, json={"accepted": True})
        ),
    )
    decide(client, payout=1250.0)
    answered = send_back(client).json()
    assert answered["status"] == "sent_back"
    assert answered["decision"] is None
    (back,) = answered["sent_back"]
    assert back["decision"]["payout"] == 1250.0
    assert back["decision"]["decision"] == "approve"
    assert back["note"] == NOTE["note"]
    assert back["sent_back_by"] == "HND-01"
    assert back["sent_back_by_name"] == "Dana Whitfield"
    assert back["sent_back_at"]
    assert (
        answered["steps"][-1]["text"] == f"Sent back by Dana Whitfield: {NOTE['note']}"
    )
    assert calls == [
        (
            "http://127.0.0.1:1/invocations",
            {"operation": "resume_claim", "claim_id": "CLM-1001"},
        )
    ]


def test_the_send_back_s_refusals(client):
    assert send_back(client).status_code == 409
    decide(client, payout=1250.0)
    assert send_back(client, {"note": ""}).status_code == 422
    assert send_back(client, {"note": "x" * 1001}).status_code == 422
    refused = send_back(client, email=MARCUS)
    assert refused.status_code == 403
    no_one = client.post(f"{CLAIM}/send-back", json=NOTE, headers={"Authorization": ""})
    assert no_one.status_code == 401
    assert send_back(client).status_code == 200
    # Sent back once: it no longer waits for sign-off.
    assert send_back(client).status_code == 409
    assert sign_off(client).status_code == 409


def test_an_evaluation_s_copy_can_t_be_sent_back(client):
    run = client.post(
        "/api/runs/evaluations",
        json={
            **{k: v for k, v in SETTINGS.items() if k != "claims"},
            "dataset": "evaluation",
            "tiny": True,
            "round_id": None,
        },
    ).json()
    copy_id = run["claims"][0]["claim_id"]
    with db.connect() as conn:
        conn.execute(
            text(
                "UPDATE claims SET status = 'waiting_for_signoff' WHERE claim_id = :id"
            ),
            {"id": copy_id},
        )
    refused = client.post(
        f"/api/claims/{copy_id}/send-back", json=NOTE, headers=as_handler()
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == f"{copy_id} is an evaluation's copy"


def test_a_sign_off_and_a_send_back_at_the_same_moment(client):
    decide(client, payout=1250.0)
    with ThreadPoolExecutor(2) as pool:
        signed = pool.submit(sign_off, client)
        sent = pool.submit(send_back, client)
    codes = sorted([signed.result().status_code, sent.result().status_code])
    assert codes == [200, 409]
    assert claim(client)["status"] in ("decided", "sent_back")


def test_a_sent_back_claim_is_taken_once(client):
    decide(client, payout=1250.0)
    send_back(client)
    take = {"by": "resume"}
    assert client.post(f"{CLAIM}/take", json=take).json() == {"status": "in_progress"}
    refused = client.post(f"{CLAIM}/take", json={"by": "dispatch"})
    assert refused.status_code == 409
    assert refused.json()["detail"] == "CLM-1001 is not sent back"
    assert (
        client.post(f"{CLAIM}/take", json=take, headers={"X-API-Key": ""}).status_code
        == 401
    )


def dispatched(client):
    run = start_dispatch(client)
    client.post(f"/api/runs/{run['run_id']}/finish")
    return [found["claim_id"] for found in run["claims"]]


def test_a_dispatch_takes_sent_back_claims_and_leaves_a_resume_s_alone(client):
    decide(client, payout=1250.0)
    send_back(client)
    assert "CLM-1001" in dispatched(client)
    client.post(f"{CLAIM}/take", json={"by": "resume"})
    assert "CLM-1001" not in dispatched(client)
    assert client.post(f"{CLAIM}/resume-heard").json() == {"status": "heard"}
    assert "CLM-1001" not in dispatched(client)
    # Five quiet minutes: the resume stopped answering, so a dispatch carries it on.
    with db.connect() as conn:
        conn.execute(
            text("UPDATE claims SET resume_heard_at = '2026-01-01T00:00:00+00:00'")
        )
    assert "CLM-1001" in dispatched(client)
