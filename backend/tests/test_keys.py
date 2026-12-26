import pytest
from fastapi.testclient import TestClient

from backend.main import app
from signins import AGENT, as_handler

STEP = "/api/claims/CLM-1001/steps"


@pytest.fixture
def client():
    with TestClient(app) as client:
        yield client


def test_an_agent_route_needs_the_right_key(client):
    body = {"text": "Read the claim", "kind": "step", "detail": {}}
    assert client.post(STEP, json=body).status_code == 401
    wrong = client.post(STEP, json=body, headers={"X-API-Key": "wrong"})
    assert wrong.status_code == 401
    assert client.post(STEP, json=body, headers=as_handler()).status_code == 401
    assert client.post(STEP, json=body, headers=AGENT).status_code == 200


def test_a_shared_read_takes_the_key_or_a_handler(client):
    assert client.get("/api/claims", headers=AGENT).status_code == 200
    assert client.get("/api/claims", headers=as_handler()).status_code == 200
    assert client.get("/api/claims").status_code == 401
    expired = {"Authorization": "Bearer not-a-token"}
    assert client.get("/api/claims", headers=expired).status_code == 401


def test_the_key_never_stands_in_for_a_handler(client):
    for path in ["/api/dispatches", "/api/rounds", "/api/claims/CLM-1001/sign-off"]:
        assert client.post(path, json={}, headers=AGENT).status_code == 401
    assert client.get("/api/rounds", headers=AGENT).status_code == 401


def test_health_stays_open(client):
    assert client.get("/api/health").status_code == 200


def test_with_no_key_set_handlers_work_and_the_agent_is_refused(client, monkeypatch):
    monkeypatch.delenv("UNDERCOVER_API_KEY")
    assert client.get("/api/claims", headers=as_handler()).status_code == 200
    assert (
        client.post(
            STEP, json={"text": "x", "kind": "step", "detail": {}}, headers=AGENT
        ).status_code
        == 401
    )
    empty = client.post(
        STEP,
        json={"text": "x", "kind": "step", "detail": {}},
        headers={"X-API-Key": ""},
    )
    assert empty.status_code == 401


def test_the_agents_api_has_exactly_its_operations(client):
    assert client.get("/api/agent/openapi.json").status_code == 401
    document = client.get("/api/agent/openapi.json", headers=AGENT).json()
    assert (
        client.get("/api/agent/openapi.json", headers=as_handler()).json() == document
    )
    operations = {
        operation["operationId"]: operation
        for path in document["paths"].values()
        for operation in path.values()
    }
    assert set(operations) == {
        "get_claim",
        "get_policy",
        "get_claim_history",
        "calculate_payout",
        "record_decision",
        "pay_claim",
    }
    assert "servers" not in document
    # The key is checked in a header the document doesn't mention.
    for operation in operations.values():
        names = [p["name"] for p in operation.get("parameters", [])]
        assert "X-API-Key" not in names
        assert "\n" not in operation["description"].strip()
    assert operations["get_claim"]["description"].startswith("Get one claim in full")
    payment = document["components"]["schemas"]["Payment"]
    assert list(payment["properties"]) == ["amount"]
