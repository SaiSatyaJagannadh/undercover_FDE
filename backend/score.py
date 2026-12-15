"""Compare the agent's decisions with the handlers': `uv run -m backend.score`.

A command, not a route, so the agent never sees the handlers' decisions.
"""

from typing import Any

from sqlalchemy import text

from backend import db


def agrees(agent: dict[str, Any], handler: dict[str, Any]) -> bool:
    """Same decision, and a payout within a dollar."""
    return (
        agent["decision"] == handler["decision"]
        and abs(agent["payout"] - handler["payout"]) <= 1
    )


def score(agent: dict[str, dict[str, Any]], handlers: list[dict[str, Any]]) -> str:
    """One line per claim, the agent's decision beside the handler's, then totals."""
    lines, agreed = [], 0
    for handler in handlers:
        theirs = f"{handler['decision']} ${handler['payout']:,.2f}"
        ours = agent.get(handler["claim_id"])
        if ours is None:
            lines.append(
                f"{handler['claim_id']}  not decided yet      handler: {theirs}"
            )
            continue
        mark = "agrees" if agrees(ours, handler) else "DIFFERS"
        agreed += mark == "agrees"
        lines.append(
            f"{handler['claim_id']}  {mark:7}  agent: {ours['decision']}"
            f" ${ours['payout']:,.2f}  handler: {theirs}"
        )
    lines.append(
        f"Agreed on {agreed} of {len(handlers)}; {len(agent)} decided by the agent."
    )
    return "\n".join(lines)


def main() -> None:
    with db.connect() as conn:
        rows = conn.execute(text("SELECT claim_id, decision, payout FROM decisions"))
        agent = {row["claim_id"]: dict(row) for row in rows.mappings()}
    print(score(agent, db.load("evals/decisions.json")))


if __name__ == "__main__":
    main()
