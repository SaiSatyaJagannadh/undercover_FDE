import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend import db
from backend.main import app
from signins import AGENT, as_handler


@pytest.fixture
def client():
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
        yield client


def test_queue(client):
    claims = client.get("/api/claims").json()
    assert len(claims) == 26
    assert claims[0]["claim_id"] == "CLM-1001"
    assert {claim["status"] for claim in claims} == {"waiting"}


def test_the_security_teams_claim_is_in_the_queue_and_neither_set(client):
    assert client.get("/api/claims").json()[-1]["claim_id"] == "CLM-1901"
    assert client.get("/api/policies/POL-2901").status_code == 200
    with db.connect() as conn:
        for table in ["eval_claims", "handler_decisions"]:
            found = conn.execute(
                text(f"SELECT COUNT(*) FROM {table} WHERE claim_id = 'CLM-1901'")  # noqa: S608
            ).scalar()
            assert found == 0


def test_claim(client):
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["policy_id"] == "POL-2001"
    assert claim["status"] == "waiting"
    assert claim["decision"] is None
    assert claim["steps"] == []


@pytest.mark.parametrize(
    "path",
    [
        "/api/claims/CLM-9999",
        "/api/policies/POL-9999",
        "/api/customers/CUS-9999/claim-history",
    ],
)
def test_not_found(client, path):
    assert client.get(path).status_code == 404


def test_policy(client):
    assert client.get("/api/policies/POL-2001").json()["plan"] == "premium"


def test_claim_history_has_no_contact_details(client):
    response = client.get("/api/customers/CUS-3001/claim-history")
    assert [c["claim_id"] for c in response.json()] == ["CLM-0412"]
    assert "@" not in response.text
    assert "555" not in response.text


def test_seeding_loads_the_documents_and_plans_from_the_context_layer(client):
    with db.connect() as conn:
        documents = {
            row.document: row
            for row in conn.execute(
                text("SELECT document, version, text FROM documents")
            )
        }
        rules = conn.execute(text("SELECT record FROM payout_rules")).scalar_one()
    assert documents["claims_manual"].version == "2026.2"
    assert documents["policy_wording"].version == "2026.1"
    # The front matter is the source and version, never the text.
    assert documents["claims_manual"].text.startswith("# UnderCover Claims")
    assert json.loads(rules)["plans"][0]["plan"] == "economy"


@pytest.mark.parametrize(
    "path", ["/api/documents", "/api/documents/claims_manual/sections/7"]
)
def test_the_documents_are_the_context_layer_s_now(client, path):
    assert client.get(path).status_code == 404


def test_the_claim_agents_version_holds_no_scores(client):
    version = client.get("/api/versions/current").json()
    assert "record_decision" in version["instructions"]
    assert set(version) == {"version", "instructions", "model", "reasoning_effort"}
    assert (version["version"], version["model"], version["reasoning_effort"]) == (
        1,
        "openai/gpt-6-luna",
        "low",
    )
    assert client.get("/api/versions/1").json() == version
    assert client.get("/api/versions/9").status_code == 404
    assert len(client.get("/api/handlers").json()) == 3


def test_instructions_never_mention_the_evals():
    for path in Path("backend/instructions").glob("*.md"):
        assert "evals" not in path.read_text(encoding="utf-8"), path


def test_no_route_serves_the_evals(client):
    handler_reasons = [d["reason"] for d in db.load("evals/decisions.json")]
    served = " ".join(
        client.get(path).text
        for path in [
            "/api/claims",
            "/api/claims/CLM-1001",
            "/api/versions/current",
            "/api/configuration",
        ]
    )
    assert not any(reason in served for reason in handler_reasons)
    assert "evals" not in client.get("/openapi.json").text


def test_every_route_is_described(client):
    for path in client.get("/openapi.json").json()["paths"].values():
        for operation in path.values():
            assert operation["operationId"]
            assert operation["description"]


def test_reset(client, monkeypatch):
    client.post("/api/claims/CLM-1001/start")
    monkeypatch.setenv("UNDERCOVER_RESET", "1")
    db.init()
    assert os.environ["UNDERCOVER_DB"].endswith("test.db")
    assert client.get("/api/claims/CLM-1001").json()["status"] == "waiting"
