"""Shared test helpers: a local RSA key that signs Entra-shaped tokens."""
import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from shared.entra import EntraTokenValidator

TENANT = "93dc571f-0e38-4e95-8b30-2add188e3958"


@pytest.fixture(scope="session")
def rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def make_token(rsa_key):
    def _make(audience: str, *, appid: str | None = None, roles: list[str] | None = None,
              upn: str | None = None, expires_in: int = 3600, issuer: str | None = None,
              oid: str | None = None) -> str:
        now = int(time.time())
        claims = {
            "iss": issuer or f"https://login.microsoftonline.com/{TENANT}/v2.0",
            "aud": audience,
            "tid": TENANT,
            "oid": oid or str(uuid.uuid4()),
            "iat": now - 10,
            "nbf": now - 10,
            "exp": now + expires_in,
        }
        if appid:
            claims["azp"] = appid
        if roles is not None:
            claims["roles"] = roles
        if upn:
            claims["preferred_username"] = upn
        return jwt.encode(claims, rsa_key, algorithm="RS256")

    return _make


@pytest.fixture
def validator_for(rsa_key):
    def _v(audience: str) -> EntraTokenValidator:
        return EntraTokenValidator(TENANT, audience, key_resolver=lambda token: rsa_key.public_key())

    return _v
