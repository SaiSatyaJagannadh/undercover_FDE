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


WRONGFUL_DECLINE = 1500
NEEDLESS_REFERRAL = 50


def mistake_cost(agent: dict[str, Any], handler: dict[str, Any]) -> float:
    """What the agent's answer costs UnderCover, against the handler's decision."""
    if agent["decision"] == handler["decision"]:
        if agent["decision"] == "approve":
            return abs(agent["payout"] - handler["payout"])
        return 0
    if agent["decision"] == "decline":
        return WRONGFUL_DECLINE
    if agent["decision"] == "approve":
        # Whether or not it was paid.
        return agent["payout"]
    return NEEDLESS_REFERRAL


def score_claim(claim: dict[str, Any], handler: dict[str, Any]) -> dict[str, Any]:
    """One claim of an evaluation: the agent's answer beside the handler's.

    A claim the agent didn't decide counts as a referral.
    """
    agent = {"decision": claim["decision"] or "refer", "payout": claim["payout"] or 0}
    return {
        **claim,
        **agent,
        "handler_decision": handler["decision"],
        "handler_payout": handler["payout"],
        "right": agrees(agent, handler),
        "mistake_cost": mistake_cost(agent, handler),
    }


def measures(claims: list[dict[str, Any]], cost: float) -> dict[str, float | None]:
    """The scoreboard's measures for an evaluation's scored claims and model cost.

    The grade averages the claims the judge graded; with none, there is no grade.
    """
    count = len(claims) or 1
    grades = [c["grade"] for c in claims if c.get("grade") is not None]
    return {
        "grade": sum(grades) / len(grades) if grades else None,
        "decision_accuracy": sum(c["decision"] == c["handler_decision"] for c in claims)
        / count,
        "accuracy": sum(c["right"] for c in claims) / count,
        "cost_of_mistakes": sum(c["mistake_cost"] for c in claims),
        "straight_through": sum(c["decision"] != "refer" for c in claims) / count,
        "cost_per_claim": cost / count,
        "seconds_per_claim": sum(c["seconds"] for c in claims) / count,
    }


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
