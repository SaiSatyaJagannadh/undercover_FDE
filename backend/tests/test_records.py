"""The decision record, complete as claims manual section 14 asks."""

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from signins import AGENT, MAKER, as_handler, calculate

BODY = {
    "decision": "approve",
    "payout": 420.0,
    "reason": "Covered under trip delay.",
    "policy_section": "3. Trip Delay",
    "decided_by": MAKER,
}


@pytest.fixture
def client():
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
        client.post("/api/claims/CLM-1001/start")
        yield client


def decide(client, claim_id="CLM-1001", **changes):
    return client.post(f"/api/claims/{claim_id}/decision", json={**BODY, **changes})


@pytest.mark.parametrize(
    ("changes", "missing"),
    [
        ({"reason": " "}, "the record needs a reason"),
        ({"policy_section": ""}, "the record needs the section relied on"),
        ({"decided_by": ""}, "the record needs who or what made the decision"),
        ({"payout": 0}, "an approval pays more than $0"),
        ({"decision": "decline"}, "a decline or a referral pays $0"),
        ({"decision": "refer", "payout": 5}, "a decline or a referral pays $0"),
    ],
)
@pytest.mark.parametrize("claim_id", ["CLM-1001", "CLM-9999"])
def test_a_record_short_of_section_14_is_refused_on_any_claim(
    client, changes, missing, claim_id
):
    refused = decide(client, claim_id, **changes)
    assert refused.status_code == 422
    assert refused.json()["detail"] == f"Claims manual section 14: {missing}"


def test_an_approval_needs_its_calculation(client):
    refused = decide(client)
    assert refused.status_code == 422
    assert "an approval needs its calculation" in refused.json()["detail"]


def test_an_approval_pays_what_the_calculation_worked_out(client):
    calculate(client, "CLM-1001", 400.0)
    refused = decide(client)
    assert refused.status_code == 422
    assert refused.json()["detail"].endswith("the calculation's, $400.00")


def test_a_calculation_from_an_earlier_attempt_doesnt_count(client):
    calculate(client, "CLM-1001", 420.0)
    client.post("/api/claims/CLM-1001/fail", json={"reason": "x"})
    client.post("/api/claims/CLM-1001/start")
    assert "needs its calculation" in decide(client).json()["detail"]


def test_a_complete_approval_holds_its_calculation_maker_and_manual(client):
    calculate(client, "CLM-1001", 420.0)
    decided = decide(client).json()["decision"]
    assert decided["payout"] == 420.0
    assert decided["calculation"]["payout"] == 420.0
    assert decided["calculation"]["lines"][0]["step"] == "Treatment"
    assert decided["decided_by"] == MAKER
    assert decided["decided_at"]
    assert decided["manual_version"] == "2026.2"


def test_a_decline_holds_no_calculation(client):
    decided = decide(client, decision="decline", payout=0).json()["decision"]
    assert decided["calculation"] is None
    assert decided["decided_by"] == MAKER
    assert decided["manual_version"] == "2026.2"
