import pytest
from fastapi.testclient import TestClient

from guardrails import Answer, TTLCache
from tools_service.azure_clients import FakeAzureReader
from tools_service.main import Settings, create_app

SUB = "1bc9c02f-faa9-498b-a492-47830ed1dfef"
AUD = "api://tools-service-test"
APIM = "11111111-1111-1111-1111-111111111111"
READ_OPS = {"list_resources", "resource_group_summary", "recent_changes",
            "active_alerts", "resource_health", "cost_by_service"}


class RecordingReader(FakeAzureReader):
    def __init__(self, **data):
        super().__init__(**data)
        self.calls: list[tuple] = []

    async def resources(self, type=None, rg=None):
        self.calls.append(("resources", type, rg))
        return await super().resources(type, rg)

    async def cost_by_service(self):
        self.calls.append(("cost_by_service",))
        return await super().cost_by_service()


@pytest.fixture
def reader():
    return RecordingReader()


@pytest.fixture
def client(reader, validator_for):
    settings = Settings(subscription_id=SUB, tenant_id="t", service_audience=AUD,
                        expected_caller_appid=APIM, environment="test", auth_disabled=False)
    app = create_app(settings, reader, validator_for(AUD), cache=TTLCache())
    return TestClient(app)


@pytest.fixture
def apim_headers(make_token):
    token = make_token(AUD, appid=APIM)
    return {"Authorization": f"Bearer {token}", "x-user-upn": "u@contoso.test", "x-correlation-id": "c-1"}


def test_healthz_needs_no_auth(client):
    assert client.get("/healthz").status_code == 200


def test_rejects_missing_token(client):
    assert client.get("/azure/resources").status_code == 401


def test_rejects_expired_token(client, make_token):
    token = make_token(AUD, appid=APIM, expires_in=-60)
    assert client.get("/azure/resources", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_rejects_wrong_audience(client, make_token):
    token = make_token("api://someone-else", appid=APIM)
    assert client.get("/azure/resources", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_rejects_wrong_caller_appid(client, make_token):
    token = make_token(AUD, appid="22222222-2222-2222-2222-222222222222")
    assert client.get("/azure/resources", headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_accepts_apim_caller(client, apim_headers):
    r = client.get("/azure/resources", headers=apim_headers)
    assert r.status_code == 200
    Answer.model_validate(r.json())


def test_rejects_non_get_methods(client, apim_headers):
    assert client.post("/azure/resources", headers=apim_headers).status_code == 405
    assert client.delete("/azure/resources", headers=apim_headers).status_code == 405


def test_openapi_has_only_read_ops(client):
    spec = client.get("/openapi.json").json()
    op_ids = set()
    for path, methods in spec["paths"].items():
        if path == "/healthz":
            continue
        assert set(methods) == {"get"}, path
        op = methods["get"]
        op_ids.add(op["operationId"])
        assert "\n" not in op["summary"]
    assert op_ids == READ_OPS


def test_list_resources_filters_by_rg(client, apim_headers, reader):
    r = client.get("/azure/resources", params={"resource_group": "rg-aifoundry-poc"}, headers=apim_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["source"] == "Azure Resource Graph"
    assert body["scope"] == f"subscription:{SUB}"
    assert reader.calls[-1] == ("resources", None, "rg-aifoundry-poc")


def test_list_resources_rejects_query_injection(client, apim_headers):
    r = client.get("/azure/resources", params={"resource_group": "x' | project secrets"}, headers=apim_headers)
    assert r.status_code == 200 and r.json()["ok"] is False and r.json()["error_status"] == 422
    assert r.headers["x-tool-error"] == "422" and "resource_group" in r.json()["error"]


def test_recent_changes_rejects_more_than_7_days(client, apim_headers):
    r = client.get("/azure/changes", params={"days": 8}, headers=apim_headers)
    assert r.json()["ok"] is False and r.json()["error_status"] == 422
    ok = client.get("/azure/changes", params={"days": 7}, headers=apim_headers)
    assert ok.status_code == 200 and "ok" not in ok.json()


def test_active_alerts_empty_returns_empty_data(client, apim_headers):
    r = client.get("/azure/alerts", headers=apim_headers)
    assert r.status_code == 200
    assert r.json()["data"] == []
    assert r.json()["truncated"] is False


def test_cost_by_service_calls_reader(client, apim_headers, reader):
    r = client.get("/azure/cost/by-service", headers=apim_headers)
    assert r.status_code == 200
    assert r.json()["source"] == "Azure Cost Management"
    assert ("cost_by_service",) in reader.calls


def test_resource_health_requires_resource_id(client, apim_headers):
    assert client.get("/azure/health", headers=apim_headers).json()["error_status"] == 422


def test_masks_secret_in_tags(validator_for, apim_headers):
    reader = FakeAzureReader(resources=[{"name": "rg", "tags": {"poc-secret": "Password=FakeP@ss123;"}}])
    settings = Settings(subscription_id=SUB, tenant_id="t", service_audience=AUD,
                        expected_caller_appid=APIM, environment="test", auth_disabled=False)
    c = TestClient(create_app(settings, reader, validator_for(AUD), cache=TTLCache()))
    body = c.get("/azure/resources", headers=apim_headers).json()
    assert "FakeP@ss123" not in str(body)
    assert body["masked"]["count"] == 1


def test_refuses_to_start_auth_disabled_outside_local():
    with pytest.raises(ValueError):
        Settings(subscription_id=SUB, tenant_id="t", service_audience=AUD,
                 expected_caller_appid=APIM, environment="prod", auth_disabled=True)


def test_auth_disabled_allowed_locally(validator_for):
    settings = Settings(subscription_id=SUB, tenant_id="t", service_audience=AUD,
                        expected_caller_appid=APIM, environment="local", auth_disabled=True)
    c = TestClient(create_app(settings, FakeAzureReader(), validator_for(AUD), cache=TTLCache()))
    assert c.get("/azure/resources").status_code == 200
