"""Stand-ins for the tests: sign-ins signed with a test key, never Supabase Auth,
and a judge that never calls Jev."""

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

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
