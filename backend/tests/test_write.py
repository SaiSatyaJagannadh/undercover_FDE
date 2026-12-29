import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend import agent_service, db
from backend.main import app
from signins import AGENT, DANA, MARCUS, as_handler, record_decision

CLAIM = "/api/claims/CLM-1001"


@pytest.fixture
def client():
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
        yield client


def decide(client, decision="approve", payout=420.0):
    client.post(f"{CLAIM}/start")
    return record_decision(
        client,
        CLAIM.removeprefix("/api/claims/"),
        {
            "decision": decision,
            "payout": payout,
            "reason": "Covered.",
            "policy_section": "3",
        },
    )


def pay(client, amount):
    return client.post(f"{CLAIM}/payment", json={"amount": amount})


def sign_off(client, email=DANA):
    return client.post(f"{CLAIM}/sign-off", headers=as_handler(email))


def claim(client):
    return client.get(CLAIM).json()


def test_start_and_steps(client):
    assert client.post(f"{CLAIM}/start").json() == {"status": "in_progress"}
    client.post(
        f"{CLAIM}/steps", json={"text": "Read the claim", "kind": "step", "detail": {}}
    )
    assert [step["text"] for step in claim(client)["steps"]] == ["Read the claim"]
    assert (
        client.post(
            "/api/claims/CLM-9999/steps",
            json={"text": "x", "kind": "step", "detail": {}},
        ).status_code
        == 404
    )


def test_approve_under_the_limit_and_pay(client):
    assert decide(client).json()["status"] == "decided"
    paid = pay(client, 420.0).json()
    assert paid["status"] == "decided"
    assert paid["decision"]["paid_amount"] == 420.0
    assert paid["decision"]["paid_at"]


def test_a_repeated_payment_counts_as_done(client):
    decide(client)
    first = pay(client, 420.0).json()["decision"]
    again = pay(client, 420.0)
    assert again.status_code == 200
    assert again.json()["decision"]["paid_at"] == first["paid_at"]
    assert pay(client, 400.0).status_code == 409


def test_a_repeated_decision_counts_as_done(client):
    first = decide(client).json()
    assert decide(client).json()["decision"] == first["decision"]
    assert decide(client, payout=421.0).status_code == 409
    assert decide(client, "decline", 0).status_code == 409


def test_over_the_limit_waits_for_sign_off_which_pays_it(client, monkeypatch):
    calls = []
    monkeypatch.setattr(
        agent_service.httpx,
        "post",
        lambda url, json, **_: (
            calls.append((url, json)) or httpx.Response(200, json={"accepted": True})
        ),
    )
    assert decide(client, payout=1250.0).json()["status"] == "waiting_for_signoff"
    assert pay(client, 1250.0).status_code == 403
    assert claim(client)["decision"]["paid_amount"] is None
    answered = sign_off(client).json()
    assert answered["status"] == "decided"
    signed = claim(client)
    assert signed["status"] == "decided"
    assert signed["decision"]["signed_off_by"] == "HND-01"
    assert signed["decision"]["signed_off_at"]
    assert signed["decision"]["paid_amount"] == 1250.0
    assert signed["steps"][-1]["text"] == (
        "Signed off by Dana Whitfield and paid $1,250.00"
    )
    # The agent is asked once to carry on; a second sign-off is refused.
    assert calls == [
        (
            "http://127.0.0.1:1/invocations",
            {"operation": "resume_claim", "claim_id": "CLM-1001"},
        )
    ]
    assert sign_off(client).status_code == 409
    assert len(calls) == 1


def test_a_sign_off_stands_when_the_agent_can_t_be_reached(client, caplog):
    decide(client, payout=1250.0)
    assert sign_off(client).json()["status"] == "decided"
    assert "The agent didn't take resume_claim" in caplog.text


def test_a_payment_over_the_limit_is_refused_on_any_claim(client):
    refused = client.post("/api/claims/CLM-1005/payment", json={"amount": 1000.01})
    assert refused.status_code == 403
    assert "$1,000.00" in refused.json()["detail"]
    unknown = client.post("/api/claims/CLM-9999/payment", json={"amount": 5000})
    assert unknown.status_code == 403


def test_no_sign_off_no_payment_over_the_limit(client):
    decide(client, payout=1250.0)
    with db.connect() as conn:
        conn.execute(text("UPDATE claims SET status = 'in_progress'"))
    assert pay(client, 1250.0).status_code == 403


def test_exactly_the_limit_needs_no_sign_off(client):
    assert decide(client, payout=1000.0).json()["status"] == "decided"


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_decline_and_refer(client, decision):
    assert decide(client, decision, 0).json()["status"] == "decided"
    assert pay(client, 0).status_code == 409


def test_refusals(client):
    assert decide(client, "decline", 50).status_code == 422
    assert decide(client).status_code == 200
    assert pay(client, 400.0).status_code == 409
    assert sign_off(client).status_code == 409


def test_sign_off_needs_a_handler_who_can(client):
    decide(client, payout=1250.0)
    assert sign_off(client, "someone@example.com").status_code == 403
    refused = sign_off(client, MARCUS)
    assert refused.status_code == 403
    assert "over the limit" in refused.json()["detail"]
    assert claim(client)["decision"]["signed_off_by"] is None


def test_every_handler_action_needs_a_sign_in():
    expired = {"Authorization": "Bearer not-a-token"}
    wrong_audience = as_handler(audience="anon")
    with TestClient(app) as client:
        for path in [
            "/api/dispatches",
            "/api/evaluations",
            f"{CLAIM}/sign-off",
        ]:
            assert client.post(path, json={}).status_code == 401
            assert client.post(path, json={}, headers=expired).status_code == 401
            assert client.post(path, headers=wrong_audience).status_code == 401
        assert client.get("/api/me").status_code == 401
        me = client.get("/api/me", headers=as_handler(MARCUS)).json()
        assert (me["name"], me["can_approve_over_limit"]) == ("Marcus Oyelaran", False)


def test_queue_shows_the_decision(client):
    decide(client)
    first = client.get("/api/claims").json()[0]
    assert (first["status"], first["decision"], first["payout"]) == (
        "decided",
        "approve",
        420.0,
    )


def test_reset_claims(client):
    decide(client)
    client.post("/api/claims/CLM-1002/start")
    reset = client.post("/api/claims/reset", json={"n": 1})
    assert reset.json() == {"reset": 1}
    assert claim(client)["status"] == "waiting"
    assert claim(client)["steps"] == []
    assert client.get("/api/claims/CLM-1002").json()["status"] == "in_progress"
    assert client.post("/api/claims/reset", json={"n": 25}).json() == {"reset": 1}
    assert client.post("/api/claims/reset", json={"n": 0}).status_code == 422
