import json

from guardrails import mask

MASK = "***masked***"


def test_mask_api_key():
    result, report = mask({"k": "key=AbCdEf0123456789AbCdEf0123456789"})
    assert MASK in result["k"]
    assert report.count == 1


def test_mask_nested_tag_connection_string():
    value = {"tags": {"db": "Server=tcp:x.database.windows.net;Password=Secr3t!;"}}
    result, report = mask(value)
    assert "Secr3t!" not in json.dumps(result)
    assert "connection_string" in report.found


def test_mask_bearer_token():
    jwt_like = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJlLXBhcnQ"
    result, report = mask(f"Authorization: Bearer {jwt_like}")
    assert jwt_like not in result
    assert report.count == 1


def test_mask_leaves_plain_text():
    result, report = mask({"name": "rg-aifoundry-poc"})
    assert result == {"name": "rg-aifoundry-poc"}
    assert report.count == 0


def test_mask_inside_lists():
    result, report = mask([{"v": "AccountKey=abc123def456=="}])
    assert "abc123def456" not in json.dumps(result)
    assert report.count == 1


# R3: credentials stored under sensitive field names are masked even without a label in the value
def test_mask_sensitive_keys_at_any_depth():
    value = {"tags": {"password": "dummy-pass-1", "api_key": "dummy-key-2"},
             "items": [{"settings": {"clientSecret": "dummy-secret-3", "Access-Token": 12345}}]}
    result, report = mask(value)
    dumped = json.dumps(result)
    for v in ["dummy-pass-1", "dummy-key-2", "dummy-secret-3", "12345"]:
        assert v not in dumped
    assert report.count == 4
    assert "sensitive_field" in report.found


def test_mask_sensitive_keys_leave_ordinary_fields():
    value = {"key": "OPS-12", "secretName": "atlassian-api-token", "max_tokens": 4000,
             "keyVaultName": "kv-x", "password": "", "token": None}
    result, report = mask(value)
    assert result == value
    assert report.count == 0
