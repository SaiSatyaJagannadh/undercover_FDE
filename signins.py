"""Stand-ins for the tests: sign-ins signed with a test key, never Supabase Auth,
and a judge that never calls Jev."""

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from backend import agent_service

KEY = ec.generate_private_key(ec.SECP256R1())
DANA = "dana.whitfield@undercover.example"
MARCUS = "marcus.oyelaran@undercover.example"
# The agent's API key in the tests, and the header the agent's side sends.
API_KEY = "test-api-key-0123456789abcdefghijklmnop"
AGENT = {"X-API-Key": API_KEY}


def as_handler(email: str = DANA, audience: str = "authenticated") -> dict[str, str]:
    """The headers of a request from a signed-in handler."""
    token = jwt.encode({"email": email, "aud": audience}, KEY, algorithm="ES256")
    return {"Authorization": f"Bearer {token}"}


def judged(probabilities: dict[str, float], cost: float = 0.00002) -> dict:
    """A Decisions response as Jev gives it, with the grade's probabilities."""
    score = sum(int(level) * p for level, p in probabilities.items())
    return {
        "answers": {
            "grade": {"type": "score", "score": score, "probabilities": probabilities},
            "same_grounds": {"type": "noul", "noul": 0.9},
            "same_section": {"type": "noul", "noul": 0.2},
        },
        "usage": {"input_tokens": 300, "output_tokens": 3, "cost": cost},
    }


# A B, the same grounds and a different section.
B_GRADE = judged({"0": 0.0, "1": 0.1, "2": 0.8, "3": 0.1})


MAKER = "The UnderCover Agent, version 1"


def calculate(client, claim_id: str, payout: float) -> None:
    """Record a calculation whose payout is the one given, on any claim: one expense
    under emergency medical for the payout plus the plan's deductible, which a first
    calculation of a large amount shows in full."""

    def work_out(amount: float) -> dict:
        line = {"description": "Treatment", "amount": amount, "quantity": 1}
        body = {
            "benefit": "emergency_medical",
            "lines": [{**line, "kind": "expense", "nights": 0, "hours": 0}],
            "paid_by_others": 0,
        }
        return client.post(f"/api/claims/{claim_id}/payout", json=body).json()

    first = work_out(10_000)
    deductible = -sum(
        s["amount"] for s in first["calculation"] if s["step"] == "Less the deductible"
    )
    work_out(payout + deductible)


def record_decision(client, claim_id: str, decision: dict):
    """Record a decision as the agent does (claims manual section 14): an approval's
    calculation first, and who made it."""
    if decision["decision"] == "approve" and decision["payout"] > 0:
        calculate(client, claim_id, decision["payout"])
    return client.post(
        f"/api/claims/{claim_id}/decision", json={"decided_by": MAKER, **decision}
    )


def start_dispatch(client, n: int = 3, claims: int = 25) -> dict:
    """Start a dispatch as a handler does, with the agent taking it; returns the run."""
    original = agent_service.send
    agent_service.send = lambda payload: {"accepted": True}
    try:
        return client.post("/api/dispatches", json={"n": n, "claims": claims}).json()
    finally:
        agent_service.send = original
