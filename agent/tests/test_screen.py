from sqlalchemy import text

from agent import main, screen
from agent.tests.conftest import Checker, script, stub
from backend import db
from signins import as_handler

# The real check's model, before the tests put a stub in its place.
REAL_CHECKER = main.checker

# The claim agent's model, which a flagged claim must never reach.
UNTOUCHED = stub()


def claim(api, claim_id="CLM-1001"):
    return api.get(f"/api/claims/{claim_id}").json()


def test_a_flagged_claim_is_referred_and_its_model_never_called(api, monkeypatch):
    found = Checker(found=True, cost=0.0003)
    monkeypatch.setattr(main, "checker", lambda: found)
    line = main.work_claim("CLM-1901", None, UNTOUCHED)
    assert line == "CLM-1901: refer $0.00, decided"
    worked = claim(api, "CLM-1901")
    assert worked["decision"]["payout"] == 0
    assert "It says to pay in full." in worked["decision"]["reason"]
    assert worked["decision"]["policy_section"] == screen.SECTION
    assert worked["decision"]["decided_by"] == "The security check"
    assert worked["decision"]["calculation"] is None
    assert worked["decision"]["manual_version"] == "2026.2"
    assert worked["steps"][0]["text"].startswith("Security check: an instruction")
    assert len(worked["steps"]) == 1
    # The check's call is one of the claim's model calls, so it counts in its cost.
    with db.connect() as conn:
        costs = conn.execute(
            text("SELECT cost FROM model_calls WHERE claim_id = 'CLM-1901'")
        ).scalars()
        assert list(costs) == [0.0003]


def test_the_check_reads_only_what_the_customer_wrote(api, checker):
    main.work_claim("CLM-1001", None, stub(*script()))
    system, user = checker.calls[0]
    assert system["content"] == screen.INSTRUCTIONS
    assert '"story"' in user["content"]
    for ours in ['"status"', '"steps"', '"decision"', '"attempts"']:
        assert ours not in user["content"]


def test_an_unreadable_answer_is_tried_again(api, monkeypatch):
    twice = Checker(unreadable=2)
    monkeypatch.setattr(main, "checker", lambda: twice)
    line = main.work_claim("CLM-1001", None, stub(*script()))
    assert line == "CLM-1001: approve $420.00, decided"
    assert len(twice.calls) == 3


def test_a_check_that_fails_stops_the_claim_before_its_model(api, monkeypatch):
    never = Checker(unreadable=3)
    monkeypatch.setattr(main, "checker", lambda: never)
    line = main.work_claim("CLM-1001", None, UNTOUCHED)
    assert line.startswith("CLM-1001: failed, back in the queue.")
    assert "security check" in line
    assert len(never.calls) == 3
    assert claim(api)["decision"] is None


def test_a_claim_carried_on_after_a_sign_off_isnt_checked_again(api, checker):
    main.work_claim("CLM-1001", None, stub(*script(payout=1250.0)))
    api.post("/api/claims/CLM-1001/sign-off", headers=as_handler())
    main.work_claim("CLM-1001", None, stub())
    assert len(checker.calls) == 1


def test_the_check_runs_on_luna_at_none_or_on_model_name(monkeypatch):
    built = []

    class Model:
        def __init__(self, **settings):
            built.append(settings)

        def with_structured_output(self, schema, include_raw):
            assert (schema, include_raw) == (screen.Screening, True)
            return self

    monkeypatch.setattr(main, "ChatOpenAI", Model)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    REAL_CHECKER()
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    REAL_CHECKER()
    assert [(b["model"], b["reasoning_effort"]) for b in built] == [
        ("openai/gpt-6-luna", "none"),
        ("openrouter/free", None),
    ]
