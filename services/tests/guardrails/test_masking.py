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
