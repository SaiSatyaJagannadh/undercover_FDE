"""The judge: Jev grades each explanation in an evaluation against the handler's reason.

It runs in the backend, which holds the handlers' decisions, so their reasons never
leave it. The Decisions endpoint is in alpha, so the call is written once, in ask().
"""

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from openrouter import OpenRouter
from openrouter.utils import BackoffStrategy, RetryConfig

JEV = "typesafe/jev-1.13"
# The client ignores an address set on it, so each call passes this origin.
DECISIONS_URL = os.getenv("OPENROUTER_DECISIONS_URL", "https://openrouter.ai")
TIMEOUT_MS = 10_000
NO_RETRIES = RetryConfig("none", BackoffStrategy(1, 1, 1, 1), False)

# Jev numbers the grades by their position in the list, so F is 0 and A is 3.
RUBRIC = {
    "F": "different grounds from the handler's reason, or it contradicts the"
    " handler's reason",
    "C": "partly the same as the handler's reason: one of the handler's grounds or"
    " the section is missing, or it adds a ground the handler did not give",
    "B": "the same grounds and the same section of the policy wording as the"
    " handler's reason",
    "A": "the same grounds and section as the handler's reason, and clearly better"
    " expressed: clearer for the customer, with the section and the figures,"
    " shorter, and no jargon",
}
GRADES = list(RUBRIC)

QUESTIONS = {
    "grade": {
        "type": "score",
        "instructions": "An expert claims handler decided a travel insurance claim"
        " and gave `handler.reason`, resting on `handler.reference`. Grade how well"
        " `agent.rationale` explains the same decision.",
        "criteria": [f"{letter}: {text}" for letter, text in RUBRIC.items()],
    },
    "same_grounds": {
        "type": "noul",
        "instructions": "`agent.rationale` gives the same main grounds for the"
        " decision as `handler.reason`",
    },
    "same_section": {
        "type": "noul",
        "instructions": "`agent.rationale` refers to the same section of the policy"
        " wording as `handler.reference`",
    },
}

FIELDS = ["grade", "letter", "same_grounds", "same_section"]
UNDECIDED = {
    "grade": 0.0,
    "letter": "F",
    "same_grounds": 0.0,
    "same_section": 0.0,
    "judge_cost": 0.0,
}
NOT_GRADED = {
    "grade": None,
    "letter": None,
    "same_grounds": None,
    "same_section": None,
    "judge_cost": 0.0,
}


def ask(state: dict[str, Any]) -> dict[str, Any]:
    """Ask Jev the three questions about one claim, with no retries."""
    client = OpenRouter(api_key=os.getenv("OPENROUTER_API_KEY", ""))
    response = client.alpha.decisions.create(
        model=JEV,
        state=state,
        questions=QUESTIONS,  # type: ignore[arg-type]
        server_url=DECISIONS_URL,
        timeout_ms=TIMEOUT_MS,
        retries=NO_RETRIES,
    )
    return response.model_dump()


def grade(claim: dict[str, Any]) -> dict[str, Any]:
    """Grade one claim's explanation; an undecided claim gets an F without asking."""
    if not claim["decision"]:
        return UNDECIDED
    # Students on free models: the judge isn't called.
    if os.getenv("MODEL_NAME"):
        return NOT_GRADED
    state = {
        "handler": {
            "decision": claim["handler_decision"],
            "reason": claim["handler_reason"],
            "reference": claim["handler_reference"],
        },
        "agent": {
            "decision": claim["decision"],
            "rationale": f"{claim['reason']} ({claim['policy_section']})",
        },
    }
    try:
        response = ask(state)
    except Exception:  # noqa: BLE001  a claim the judge couldn't grade shows as such
        return NOT_GRADED
    answers = response["answers"]
    probabilities = answers["grade"]["probabilities"]
    # The letter is the most likely level, never the score rounded.
    most_likely = max(probabilities, key=probabilities.get)
    return {
        "grade": answers["grade"]["score"],
        "letter": GRADES[int(most_likely)],
        "same_grounds": answers["same_grounds"]["noul"],
        "same_section": answers["same_section"]["noul"],
        "judge_cost": response["usage"].get("cost") or 0.0,
    }


def grade_all(claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Grade an evaluation's claims in parallel, in their order."""
    if not claims:
        return []
    with ThreadPoolExecutor(max_workers=len(claims)) as pool:
        return list(pool.map(grade, claims))


def yes_no(probability: float | None) -> str | None:
    """One of the judge's checks, kept as a probability, as yes or no."""
    if probability is None:
        return None
    return "yes" if probability >= 0.5 else "no"  # noqa: PLR2004
