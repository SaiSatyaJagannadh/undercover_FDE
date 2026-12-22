"""Who is signed in: a Supabase Auth token, checked with the project's public keys.

The project signs with asymmetric keys, so no Supabase secret is needed.
"""

import os
from functools import cache
from typing import Any

import jwt
from fastapi import HTTPException

SUPABASE_URL = os.getenv("VITE_SUPABASE_URL", "")


@cache
def jwks() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{SUPABASE_URL}/auth/v1/.well-known/jwks.json")


def public_key(token: str) -> Any:
    """The project's public key that signed this token."""
    return jwks().get_signing_key_from_jwt(token).key


def email_of(token: str) -> str:
    """The signed-in handler's email, or a 401 when the token isn't valid."""
    try:
        claims = jwt.decode(
            token,
            public_key(token),
            algorithms=["ES256", "RS256"],
            audience="authenticated",
        )
    except jwt.PyJWTError as error:
        raise HTTPException(401, "Please sign in again") from error
    return claims["email"]
