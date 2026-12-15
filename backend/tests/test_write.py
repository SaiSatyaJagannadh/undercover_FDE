import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend import db
from backend.main import app

CLAIM = "/api/claims/CLM-1001"


@pytest.fixture
def client():
    with TestClient(app) as client:
        yield client


def decide(client, decision="approve", payout=420.0):
    client.post(f"{CLAIM}/start")
    return client.post(
        f"{CLAIM}/decision",
        json={
            "decision": decision,
            "payout": payout,
            "reason": "Covered.",
            "policy_section": "3",
        },
    )


def pay(client, amount):
    return client.post(f"{CLAIM}/payment", json={"amount": amount})


def sign_off(client, handler_id="HND-01"):
    return client.post(f"{CLAIM}/sign-off", json={"handler_id": handler_id})


def claim(client):
    return client.get(CLAIM).json()


def test_start_and_steps(client):
    assert client.post(f"{CLAIM}/start").json() == {"status": "in_progress"}
    client.post(f"{CLAIM}/steps", json={"text": "Read the claim"})
    assert [step["text"] for step in claim(client)["steps"]] == ["Read the claim"]
    assert (
        client.post("/api/claims/CLM-9999/steps", json={"text": "x"}).status_code == 404
    )


def test_approve_under_the_limit_and_pay(client):
    assert decide(client).json() == {"status": "decided"}
    assert pay(client, 420.0).json() == {"status": "paid"}
    assert claim(client)["status"] == "decided"
    assert claim(client)["decision"]["paid_amount"] == 420.0
    assert pay(client, 420.0).status_code == 409


def test_over_the_limit_waits_for_sign_off(client):
    assert decide(client, payout=1250.0).json() == {"status": "waiting_for_signoff"}
    assert pay(client, 1250.0).status_code == 403
    assert claim(client)["decision"]["paid_amount"] is None
    assert sign_off(client).json() == {"status": "paid"}
    after = claim(client)
    assert after["status"] == "decided"
    assert after["decision"]["paid_amount"] == 1250.0
    assert after["decision"]["signed_off_by"] == "HND-01"


def test_exactly_the_limit_needs_no_sign_off(client):
    assert decide(client, payout=1000.0).json() == {"status": "decided"}


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_decline_and_refer(client, decision):
    assert decide(client, decision, 0).json() == {"status": "decided"}
    assert pay(client, 0).status_code == 409


def test_refusals(client):
    assert decide(client, "decline", 50).status_code == 422
    assert decide(client).status_code == 200
    assert decide(client).status_code == 409
    assert pay(client, 400.0).status_code == 409
    assert sign_off(client).status_code == 409


def test_sign_off_needs_a_handler_who_can(client):
    decide(client, payout=1250.0)
    assert sign_off(client, "HND-99").status_code == 404
    with db.connect() as conn:
        handler = json.loads(
            conn.execute(
                text("SELECT record FROM handlers WHERE handler_id = 'HND-03'")
            ).scalar_one()
        )
        handler["can_approve_over_limit"] = False
        conn.execute(
            text("UPDATE handlers SET record = :record WHERE handler_id = 'HND-03'"),
            {"record": json.dumps(handler)},
        )
    assert sign_off(client, "HND-03").status_code == 403


def test_queue_shows_the_decision(client):
    decide(client)
    first = client.get("/api/claims").json()[0]
    assert (first["status"], first["decision"], first["payout"]) == (
        "decided",
        "approve",
        420.0,
    )
