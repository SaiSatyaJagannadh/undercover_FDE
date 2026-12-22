"""Sign-ins for the tests: tokens signed with a test key, never Supabase Auth."""

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

KEY = ec.generate_private_key(ec.SECP256R1())
DANA = "dana.whitfield@undercover.example"
MARCUS = "marcus.oyelaran@undercover.example"


def as_handler(email: str = DANA, audience: str = "authenticated") -> dict[str, str]:
    """The headers of a request from a signed-in handler."""
    token = jwt.encode({"email": email, "aud": audience}, KEY, algorithm="ES256")
    return {"Authorization": f"Bearer {token}"}
