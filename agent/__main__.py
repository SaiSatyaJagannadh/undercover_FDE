"""Work the claims queue, or one claim: `uv run -m agent [CLM-1001]`.

The queue run also retries claims left in progress by an earlier run.
"""

import json
import sys
import uuid

from agent.main import call, run


def work(claim_id: str) -> None:
    print(f"{claim_id}: working")
    run(claim_id, f"{claim_id}-{uuid.uuid4().hex[:8]}")
    claim = json.loads(call("GET", f"/api/claims/{claim_id}"))
    decision = claim["decision"]
    if decision is None:
        print(f"{claim_id}: no decision recorded, the claim is still in progress")
        return
    print(
        f"{claim_id}: {decision['decision']} ${decision['payout']:,.2f}, "
        f"{claim['status']}. {decision['reason']}"
    )


def main(args: list[str]) -> None:
    if args:
        work(args[0])
        return
    for claim in json.loads(call("GET", "/api/claims")):
        if claim["status"] in {"waiting", "in_progress"}:
            work(claim["claim_id"])


if __name__ == "__main__":
    main(sys.argv[1:])
