import pytest

from shared.entra import EntraTokenValidator, InvalidToken
from tests.conftest import TENANT

GUID = "aaaaaaaa-0000-0000-0000-000000000001"
URI = f"api://{GUID}"


def test_accepts_either_audience_form(rsa_key, make_token):
    v = EntraTokenValidator(TENANT, [GUID, URI], key_resolver=lambda t: rsa_key.public_key())
    assert v.validate(make_token(GUID))["aud"] == GUID
    assert v.validate(make_token(URI))["aud"] == URI


def test_comma_separated_audience_string(rsa_key, make_token):
    v = EntraTokenValidator(TENANT, f"{GUID},{URI}", key_resolver=lambda t: rsa_key.public_key())
    assert v.validate(make_token(URI))["aud"] == URI


def test_accepts_v1_issuer(rsa_key, make_token):
    v = EntraTokenValidator(TENANT, URI, key_resolver=lambda t: rsa_key.public_key())
    token = make_token(URI, issuer=f"https://sts.windows.net/{TENANT}/")
    assert v.validate(token)["aud"] == URI


def test_rejects_other_tenant_issuer(rsa_key, make_token):
    v = EntraTokenValidator(TENANT, URI, key_resolver=lambda t: rsa_key.public_key())
    with pytest.raises(InvalidToken):
        v.validate(make_token(URI, issuer="https://sts.windows.net/someone-else/"))
