import pytest
from fastapi.testclient import TestClient

from backend import judge
from backend.main import app
from signins import AGENT, as_handler, judged, record_decision

SETTINGS = {"n": 5, "version": 1, "model": "openai/gpt-6-luna"}
SETTINGS |= {"reasoning_effort": "low", "dataset": "evaluation", "tiny": True}
SETTINGS |= {"round_id": None}
CLAIM = {
    "decision": "approve",
    "reason": "Covered.",
    "policy_section": "3",
    "handler_decision": "approve",
    "handler_reason": "The flight was canceled.",
    "handler_reference": "Policy wording, section 3",
}


@pytest.fixture
def client():
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
        yield client


def test_the_letter_is_the_most_likely_level_not_the_score_rounded(monkeypatch):
    # The score is 1.9, which rounds to B, but A is the most likely level.
    answers = judged({"0": 0.3, "1": 0.0, "2": 0.2, "3": 0.5})
    monkeypatch.setattr(judge, "ask", lambda _: answers)
    graded = judge.grade(CLAIM)
    assert graded["grade"] == pytest.approx(1.9)
    assert graded["letter"] == "A"
    assert (graded["same_grounds"], graded["same_section"]) == (0.9, 0.2)


def test_the_judge_sees_both_reasons_and_never_the_claim_id(monkeypatch):
    asked = []
    monkeypatch.setattr(
        judge, "ask", lambda state: asked.append(state) or judged({"2": 1})
    )
    judge.grade(CLAIM)
    assert asked == [
        {
            "handler": {
                "decision": "approve",
                "reason": "The flight was canceled.",
                "reference": "Policy wording, section 3",
            },
            "agent": {"decision": "approve", "rationale": "Covered. (3)"},
        }
    ]


def test_an_undecided_claim_is_an_f_without_asking(monkeypatch):
    monkeypatch.setattr(judge, "ask", lambda _: pytest.fail("asked the judge"))
    assert judge.grade({**CLAIM, "decision": None})["letter"] == "F"


def test_a_claim_the_judge_cant_grade_shows_as_not_graded(monkeypatch):
    def timed_out(_):
        raise TimeoutError

    monkeypatch.setattr(judge, "ask", timed_out)
    assert judge.grade(CLAIM)["grade"] is None


def test_free_models_are_never_judged(monkeypatch):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    monkeypatch.setattr(judge, "ask", lambda _: pytest.fail("asked the judge"))
    assert judge.grade(CLAIM)["letter"] is None


def decide(client, claim_id, decision="decline"):
    client.post(f"/api/claims/{claim_id}/start")
    record_decision(
        client,
        claim_id,
        {"decision": decision, "payout": 0, "reason": "x", "policy_section": "2"},
    )


def test_finishing_an_evaluation_grades_it_and_averages_the_graded(client, monkeypatch):
    run = client.post("/api/runs/evaluations", json=SETTINGS).json()
    copies = [claim["claim_id"] for claim in run["claims"]]
    for claim_id in copies[:3]:
        decide(client, claim_id)
    # The judge can't grade the third; the last two were never decided.
    answers = iter([judged({"3": 1}, 0.001), judged({"2": 1}, 0.001)])

    def ask(_):
        found = next(answers, None)
        if found is None:
            raise TimeoutError
        return found

    monkeypatch.setattr(judge, "ask", ask)
    # Graded in parallel, so the order the judge answers in may vary.
    monkeypatch.setattr(
        judge, "grade_all", lambda claims: list(map(judge.grade, claims))
    )
    client.post(f"/api/runs/{run['run_id']}/finish")
    evaluation = client.get(f"/api/evaluations/{run['run_id']}").json()
    letters = [claim["letter"] for claim in evaluation["claims"]]
    assert letters == ["A", "B", None, "F", "F"]
    # (3 + 2 + 0 + 0) / 4: the ungraded claim is left out of the average.
    assert evaluation["measures"]["grade"] == pytest.approx(1.25)
    assert evaluation["judge_cost"] == pytest.approx(0.002)
    assert evaluation["cost"] == 0
    listed = client.get("/api/evaluations").json()[0]
    assert listed["measures"]["grade"] == pytest.approx(1.25)
    # Finishing again grades nothing twice.
    client.post(f"/api/runs/{run['run_id']}/finish")
    again = client.get(f"/api/evaluations/{run['run_id']}").json()
    assert again["judge_cost"] == pytest.approx(0.002)


def test_a_run_with_no_graded_claims_has_no_grade(client, monkeypatch):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    run = client.post("/api/runs/evaluations", json=SETTINGS).json()
    for claim in run["claims"]:
        decide(client, claim["claim_id"])
    client.post(f"/api/runs/{run['run_id']}/finish")
    evaluation = client.get(f"/api/evaluations/{run['run_id']}").json()
    assert evaluation["measures"]["grade"] is None
    assert {claim["letter"] for claim in evaluation["claims"]} == {None}
