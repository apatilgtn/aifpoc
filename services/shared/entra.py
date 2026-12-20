"""Entra ID access-token validation shared by the orchestrator and the integration service."""
from typing import Any, Callable

import jwt


class InvalidToken(Exception):
    pass


class EntraTokenValidator:
    def __init__(self, tenant_id: str, audience: str | list[str],
                 key_resolver: Callable[[str], Any] | None = None):
        """audience: one value, a list, or a comma-separated string (v2 user tokens carry the
        client ID GUID; managed-identity tokens carry the api:// URI)."""
        self.tenant_id = tenant_id
        if isinstance(audience, str):
            audience = [a.strip() for a in audience.split(",") if a.strip()]
        self.audience = audience
        self.issuers = [
            f"https://login.microsoftonline.com/{tenant_id}/v2.0",
            f"https://sts.windows.net/{tenant_id}/",
        ]
        if key_resolver is None:
            jwks = jwt.PyJWKClient(
                f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys", cache_keys=True)
            key_resolver = lambda token: jwks.get_signing_key_from_jwt(token).key  # noqa: E731
        self._key = key_resolver

    def validate(self, token: str) -> dict:
        """Check signature, issuer, audience and expiry; return the claims."""
        try:
            claims = jwt.decode(token, self._key(token), algorithms=["RS256"], audience=self.audience,
                                options={"require": ["exp", "iss", "aud"]})
        except jwt.PyJWTError as exc:
            raise InvalidToken(str(exc)) from exc
        if claims.get("iss") not in self.issuers:
            raise InvalidToken("unexpected issuer")
        return claims


def bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise InvalidToken("missing bearer token")
    return authorization[7:].strip()
