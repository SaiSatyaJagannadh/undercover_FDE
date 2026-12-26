from fastapi.testclient import TestClient

from backend import score
from backend.main import app
from signins import AGENT, as_handler, record_decision

HANDLERS = [
    {"claim_id": "CLM-1001", "decision": "approve", "payout": 420.0},
    {"claim_id": "CLM-1002", "decision": "decline", "payout": 0.0},
    {"claim_id": "CLM-1003", "decision": "refer", "payout": 0.0},
]


def test_score():
    agent = {
        "CLM-1001": {"decision": "approve", "payout": 420.5},
        "CLM-1002": {"decision": "approve", "payout": 100.0},
    }
    report = score.score(agent, HANDLERS)
    assert "CLM-1001  agrees" in report
    assert "CLM-1002  DIFFERS" in report
    assert "CLM-1003  not decided yet" in report
    assert report.endswith("Agreed on 1 of 3; 2 decided by the agent.")


def test_main_reads_the_database(capsys):
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
        client.post("/api/claims/CLM-1001/start")
        record_decision(
            client,
            "CLM-1001",
            {
                "decision": "approve",
                "payout": 1.0,
                "reason": "x",
                "policy_section": "3",
            },
        )
    score.main()
    assert "1 decided by the agent" in capsys.readouterr().out
