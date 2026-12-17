from fastapi.testclient import TestClient

from agent import main, service
from agent.tests.conftest import script, stub


def test_a_resume_pays_the_signed_off_claim(api, monkeypatch):
    main.work_claim("CLM-1001", None, stub(*script(payout=1250.0)))
    api.post("/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-01"})
    monkeypatch.setattr(main, "model", stub)
    with TestClient(service.app) as agent:
        assert agent.get("/health").json() == {"status": "ok"}
        reply = agent.post("/claims/CLM-1001/resume")
    assert reply.json() == {"status": "resuming"}
    paid = api.get("/api/claims/CLM-1001").json()
    assert paid["status"] == "decided"
    assert paid["decision"]["paid_amount"] == 1250.0
