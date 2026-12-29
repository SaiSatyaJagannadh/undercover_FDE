import threading
import time
from collections import Counter
from typing import ClassVar

import pytest
from langchain_core.exceptions import ModelRateLimitError
from langgraph.types import RetryPolicy
from sqlalchemy import bindparam, text

from agent import dispatcher, main
from agent.tests.conftest import ClaimModel, dispatch, started
from backend import db
from signins import as_handler


@pytest.fixture
def quick(api, monkeypatch):
    """Retries without the waits, and the claim agents on a stub model."""
    monkeypatch.setattr(
        dispatcher,
        "RETRY",
        RetryPolicy(
            retry_on=dispatcher.RETRY.retry_on,
            max_attempts=3,
            initial_interval=0.01,
            jitter=False,
        ),
    )
    monkeypatch.setattr(main, "model", lambda _: ClaimModel())
    return api


def only(*claim_ids):
    """Leave just these claims in the queue, so a dispatch works only them."""
    with db.connect() as conn:
        conn.execute(
            text(
                "UPDATE claims SET status = 'decided' WHERE claim_id NOT IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": list(claim_ids)},
        )


def claim(api, claim_id):
    return api.get(f"/api/claims/{claim_id}").json()


def test_never_more_than_n_at_once(api, monkeypatch):
    now, most, worked = 0, 0, []
    lock = threading.Lock()

    def counting(claim_id, run_id):
        nonlocal now, most
        with lock:
            now += 1
            most = max(most, now)
        time.sleep(0.05)
        with lock:
            now -= 1
            worked.append(claim_id)
        return f"{claim_id}: worked"

    monkeypatch.setattr(main, "work_claim", counting)
    monkeypatch.setattr(main, "read_claim", lambda claim_id: {"status": "decided"})
    only("CLM-1001", "CLM-1002", "CLM-1003", "CLM-1004", "CLM-1005", "CLM-1006")
    run_id = dispatch(api, 2)
    assert most == 2
    assert sorted(worked) == [f"CLM-100{n}" for n in range(1, 7)]
    run = api.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "finished"
    assert run["n"] == 2


class RateLimitedOnce(ClaimModel):
    calls: ClassVar[Counter] = Counter()

    def fail(self, claim_id, call):
        if claim_id == "CLM-1001" and call == 2:
            self.calls[claim_id] += 1
            if self.calls[claim_id] == 1:
                raise ModelRateLimitError("429 Too Many Requests")


def test_a_rate_limit_carries_on_as_the_same_attempt(quick, monkeypatch):
    monkeypatch.setattr(main, "model", lambda _: RateLimitedOnce())
    only("CLM-1001")
    dispatch(quick, 3)
    worked = claim(quick, "CLM-1001")
    assert worked["status"] == "decided"
    assert worked["attempts"] == 1
    steps = [step["text"] for step in worked["steps"]]
    assert steps.count("get_claim()") == 1
    assert steps.count("Paid $420.00") == 1
    assert RateLimitedOnce.calls["CLM-1001"] == 2  # refused once, then answered


class AlwaysRateLimited(ClaimModel):
    def fail(self, claim_id, call):
        if claim_id == "CLM-1001":
            raise ModelRateLimitError("429 Too Many Requests")


def test_a_claim_still_rate_limited_stays_in_progress(quick, monkeypatch):
    monkeypatch.setattr(main, "model", lambda _: AlwaysRateLimited())
    only("CLM-1001", "CLM-1002")
    run_id = dispatch(quick, 2)
    stuck = claim(quick, "CLM-1001")
    assert stuck["status"] == "in_progress"
    assert stuck["attempts"] == 1
    assert claim(quick, "CLM-1002")["status"] == "decided"
    assert quick.get(f"/api/runs/{run_id}").json()["status"] == "finished"
    # The next dispatch carries it on, as the same attempt.
    monkeypatch.setattr(main, "model", lambda _: ClaimModel())
    dispatch(quick, 2)
    assert claim(quick, "CLM-1001")["status"] == "decided"
    assert claim(quick, "CLM-1001")["attempts"] == 1


class BrokenFirstTime(ClaimModel):
    broken: ClassVar[Counter] = Counter()

    def fail(self, claim_id, call):
        if call == 0 and self.broken[claim_id] < self.limit:
            self.broken[claim_id] += 1
            raise RuntimeError("the provider sent nonsense")

    limit: int = 1


def test_a_failed_claim_is_tried_again_in_the_same_dispatch(quick, monkeypatch):
    BrokenFirstTime.broken.clear()
    monkeypatch.setattr(main, "model", lambda _: BrokenFirstTime())
    only("CLM-1001")
    dispatch(quick, 1)
    worked = claim(quick, "CLM-1001")
    assert worked["status"] == "decided"
    assert worked["attempts"] == 2


def test_a_claim_that_fails_twice_is_left_for_a_handler(quick, monkeypatch):
    BrokenFirstTime.broken.clear()
    monkeypatch.setattr(main, "model", lambda _: BrokenFirstTime(limit=2))
    only("CLM-1001", "CLM-1002")
    dispatch(quick, 2)
    assert claim(quick, "CLM-1001")["status"] == "needs_handler"
    assert claim(quick, "CLM-1002")["status"] == "needs_handler"


def test_a_dispatch_carries_on_and_skips_a_claim_being_resumed(quick):
    only("CLM-1001", "CLM-1002", "CLM-1003")
    quick.post("/api/claims/CLM-1002/start")
    quick.post("/api/claims/CLM-1003/start")
    with main.hold("CLM-1003"):
        run_id = dispatch(quick, 3)
    run = quick.get(f"/api/runs/{run_id}").json()
    assert sorted(c["claim_id"] for c in run["claims"]) == [
        "CLM-1001",
        "CLM-1002",
        "CLM-1003",
    ]
    assert claim(quick, "CLM-1002")["status"] == "decided"
    assert claim(quick, "CLM-1002")["attempts"] == 1
    assert claim(quick, "CLM-1003")["status"] == "in_progress"
    assert claim(quick, "CLM-1003")["steps"] == []


def test_a_stopped_dispatch_starts_no_new_claim(quick):
    only("CLM-1001", "CLM-1002")
    run = started(quick, "/api/dispatches", {"n": 2, "claims": 25}).json()
    stopped = quick.post("/api/dispatches/stop", headers=as_handler())
    assert stopped.json() == {"stopped": 1}
    dispatcher.work(run["run_id"], 2)
    assert claim(quick, "CLM-1001")["status"] == "waiting"
    assert quick.get(f"/api/runs/{run['run_id']}").json()["status"] == "stopped"


def test_work_claim_skips_a_claim_already_held(api):
    with main.hold("CLM-1001"):
        assert main.work_claim("CLM-1001", None).endswith("already being worked.")


def test_an_evaluation_leaves_the_queue_and_clears_held_progress(quick, monkeypatch):
    queue = quick.get("/api/claims").json()
    monkeypatch.setattr(main, "model", lambda _: ClaimModel(payout=1250.0))
    body = {"n": 5, "dataset": "evaluation", "tiny": True}
    run_id = started(quick, "/api/evaluations", body).json()["run_id"]
    dispatcher.work_run(run_id)
    assert quick.get("/api/claims").json() == queue
    run = quick.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "finished"
    assert (run["dataset"], run["tiny"], run["n"]) == ("evaluation", True, 5)
    assert (run["version"], run["model"], run["reasoning_effort"]) == (
        1,
        "openai/gpt-6-luna",
        "low",
    )
    assert len(run["claims"]) == 5
    for copy in run["claims"]:
        # Held for a sign-off nobody gives: it counts as finished.
        assert copy["status"] == "waiting_for_signoff"
        assert copy["payout"] == 1250.0
        state = main.build(ClaimModel(), main.checkpointer(), "").get_state(
            {"configurable": {"thread_id": f"{copy['claim_id']}-1"}}
        )
        assert not state.values
