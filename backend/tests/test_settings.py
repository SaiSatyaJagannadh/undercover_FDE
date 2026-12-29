import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend import db, diff
from backend.main import app
from signins import AGENT, MARCUS, as_handler, record_decision


@pytest.fixture
def client():
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
        yield client


def settings(client):
    return client.get("/api/settings").json()


def test_the_settings_start_from_the_lab(client):
    found = settings(client)
    assert found["settings"]["approval_limit"] == 1000.0
    assert found["settings"]["objectives"] == {"accuracy": 0.6, "grade": 1.0}
    assert found["settings"]["agents_at_once"] == 25
    assert found["settings"]["round_spending_limit"] == 0.5
    assert [m["model"] for m in found["models_allowed"]][0] == "openai/gpt-6-luna"
    assert found["changes"] == []


def test_a_senior_handler_changes_a_setting_and_it_is_recorded(client):
    new = {**settings(client)["settings"], "agents_at_once": 10}
    changed = client.put("/api/settings", json=new).json()
    assert changed["settings"]["agents_at_once"] == 10
    assert [(c["name"], c["value"], c["handler"]) for c in changed["changes"]] == [
        ("agents_at_once", 10, "Dana Whitfield")
    ]


def test_marcus_cant_change_a_setting(client):
    old = settings(client)["settings"]
    new = {**old, "round_spending_limit": 5.0}
    refused = client.put("/api/settings", json=new, headers=as_handler(MARCUS))
    assert refused.status_code == 403
    assert "change the settings" in refused.json()["detail"]
    assert settings(client)["settings"] == old
    assert settings(client)["changes"] == []
    with TestClient(app) as anonymous:
        assert anonymous.put("/api/settings", json=new).status_code == 401


def test_a_new_approval_limit_applies_to_the_next_decision(client):
    client.post("/api/claims/CLM-1001/start")
    decide = {"decision": "approve", "reason": "x", "policy_section": "3"}
    record_decision(client, "CLM-1001", {**decide, "payout": 1200})
    new = {**settings(client)["settings"], "approval_limit": 1500.0}
    client.put("/api/settings", json=new)
    # Decided under the old limit, the payout still waits for a sign-off.
    assert client.get("/api/claims/CLM-1001").json()["status"] == "waiting_for_signoff"
    paid = client.post("/api/claims/CLM-1001/payment", json={"amount": 1200})
    assert paid.status_code == 403
    assert "$1,000.00" in paid.json()["detail"]
    client.post("/api/claims/CLM-1002/start")
    decided = record_decision(client, "CLM-1002", {**decide, "payout": 1200})
    assert decided.json()["status"] == "decided"


@pytest.mark.parametrize("kind", ["dispatches", "evaluations"])
def test_a_run_records_the_current_version(client, kind, agent_takes):
    body = {"n": 3, "dataset": "evaluation", "tiny": True, "claims": 25}
    if kind == "evaluations":
        body.pop("claims")
    else:
        body = {"n": 3, "claims": 25}
    run = client.post(f"/api/{kind}", json=body).json()
    found = client.get(f"/api/runs/{run['run_id']}").json()
    assert (found["version"], found["model"], found["reasoning_effort"]) == (
        1,
        "openai/gpt-6-luna",
        "low",
    )


def test_the_configuration_shows_each_version_and_its_changes(client):
    with db.connect() as conn:
        conn.execute(
            text(
                "INSERT INTO config_versions (version, instructions, model,"
                " reasoning_effort, reason, proposed_by, approved_by, created_at,"
                " verdict) SELECT 2, instructions || :rule, 'openai/gpt-6-luna',"
                " 'medium', 'A rule for wild animals', 'Round 1', 'HND-01',"
                " created_at, 'kept' FROM config_versions WHERE version = 1"
            ),
            {"rule": "A wild animal's theft is an accidental loss."},
        )
    found = client.get("/api/configuration").json()
    assert found["current"] == 2
    newest = found["versions"][0]
    assert (newest["version"], newest["reasoning_effort_before"]) == (2, "low")
    assert [c for c in newest["changes"] if c["kind"] != "same"] == [
        {"kind": "added", "text": "A wild animal's theft is an accidental loss."}
    ]
    assert client.get("/api/versions/current").json()["reasoning_effort"] == "medium"


def test_a_diff_shows_added_removed_and_same_lines():
    assert diff.changes("a\nb", "a\nc") == [
        {"kind": "same", "text": "a"},
        {"kind": "removed", "text": "b"},
        {"kind": "added", "text": "c"},
    ]
