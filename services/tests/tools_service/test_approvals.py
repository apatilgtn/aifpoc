"""R2: a change tool only stores a pending change; it runs once, when the signed-in requester approves it.

The approver comes from the x-approver-upn header, which only the APIM approvals API sets (from the
user's validated token); the Tools API that the agent uses deletes that header.
"""
import json
import logging

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from guardrails import TTLCache
from tools_service.approvals import PendingStore
from tools_service.azure_clients import FakeAzureReader
from tools_service.connectors import SaasConnectors
from tools_service.main import Settings, create_app
from tools_service.secrets import DictSecrets

SITE = "https://acme.atlassian.net"
SECRETS = {"atlassian-base-url": SITE, "atlassian-email": "bot@acme.com", "atlassian-api-token": "tok-123",
           "servicenow-instance-url": "https://acme.service-now.com", "servicenow-username": "svc",
           "servicenow-password": "pw-456"}
H = {"x-correlation-id": "corr-1"}
WHO = "lee@relayops.cloud"
STAMP = f"via Cloud Lens for {WHO}"

OTHER = "eve@relayops.cloud"


def approver(upn: str) -> dict:
    return {**H, "x-approver-upn": upn}


def make(clock=None, writes_enabled=True) -> TestClient:
    settings = Settings(subscription_id="sub", tenant_id="t", service_audience="aud",
                        expected_caller_appid="apim", environment="local", auth_disabled=True)
    saas = SaasConnectors.from_secrets(DictSecrets(SECRETS), writes_enabled=writes_enabled)
    store = PendingStore(clock=clock) if clock else PendingStore()
    return TestClient(create_app(settings, FakeAzureReader(), None, cache=TTLCache(), saas=saas, approvals=store))


@pytest.fixture
def client():
    return make()


def propose_comment(client, text="Done") -> dict:
    r = client.post("/jira/issues/OPS-9/comments", json={"text": text, "requested_by": WHO}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()["data"][0]


@respx.mock
def test_change_tool_only_creates_a_pending_change(client):
    route = respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(return_value=httpx.Response(201, json={"id": "5"}))
    row = propose_comment(client)
    assert row["outcome"] == "pending_approval"
    assert row["approval_id"]
    assert row["requested_by"] == WHO
    assert "not been made" in row["next_step"]
    assert f"[[approve:{row['approval_id']}]]" in row["next_step"]
    assert not route.called


@respx.mock
def test_requester_sees_the_stored_details(client):
    row = propose_comment(client, "Rotated the keys")
    r = client.get(f"/approvals/{row['approval_id']}", headers=approver(WHO))
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "pending"
    assert d["system"] == "Jira" and d["action"] == "Add a comment" and d["target"] == "OPS-9"
    assert d["details"] == {"text": "Rotated the keys"}
    assert client.get(f"/approvals/{row['approval_id']}", headers=approver(OTHER)).status_code == 403


@respx.mock
def test_approve_runs_the_stored_change_once_as_the_approver(client, caplog):
    caplog.set_level(logging.INFO, logger="audit")
    route = respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(return_value=httpx.Response(201, json={"id": "5"}))
    row = propose_comment(client)
    r = client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(WHO.upper()))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "done"
    assert r.json()["answer"]["data"][0]["requested_by"] == WHO
    assert STAMP in json.dumps(json.loads(route.calls.last.request.content))
    again = client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(WHO))
    assert again.status_code == 409
    assert route.call_count == 1
    audit = [json.loads(r.getMessage()) for r in caplog.records if r.name == "audit"]
    done = [a for a in audit if a.get("operation") == "add_comment" and a["outcome"] == "success"]
    assert done and done[-1]["user"] == WHO and done[-1]["approval_id"] == row["approval_id"]


@respx.mock
def test_someone_else_cannot_approve(client):
    route = respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(return_value=httpx.Response(201, json={"id": "5"}))
    row = propose_comment(client)
    assert client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(OTHER)).status_code == 403
    assert not route.called
    assert client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(WHO)).status_code == 200


def test_approval_needs_the_gateway_approver_header(client):
    row = propose_comment(client)
    assert client.post(f"/approvals/{row['approval_id']}/approve", headers=H).status_code == 403


def test_unknown_approval_is_404(client):
    assert client.post("/approvals/00000000-0000-4000-8000-000000000000/approve", headers=approver(WHO)).status_code == 404


@respx.mock
def test_expired_approval_is_410():
    now = [1000.0]
    client = make(clock=lambda: now[0])
    route = respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(return_value=httpx.Response(201, json={"id": "5"}))
    row = propose_comment(client)
    now[0] += 601
    assert client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(WHO)).status_code == 410
    assert not route.called


@respx.mock
def test_cancelled_approval_cannot_run(client):
    route = respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(return_value=httpx.Response(201, json={"id": "5"}))
    row = propose_comment(client)
    r = client.post(f"/approvals/{row['approval_id']}/cancel", headers=approver(WHO))
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(WHO)).status_code == 409
    assert not route.called


@respx.mock
def test_failed_change_is_reported_and_not_retried(client):
    respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(return_value=httpx.Response(404, json={"errorMessages": ["Issue does not exist"]}))
    row = propose_comment(client)
    r = client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(WHO))
    assert r.status_code == 200
    assert r.json()["status"] == "failed"
    assert r.json()["answer"]["ok"] is False
    assert client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(WHO)).status_code == 409


def test_writes_switched_off_refuses_to_create_a_pending_change():
    client = make(writes_enabled=False)
    r = client.post("/jira/issues/OPS-9/comments", json={"text": "x", "requested_by": WHO}, headers=H)
    assert r.json()["ok"] is False and r.json()["error_status"] == 403


def test_invalid_change_is_rejected_before_it_is_stored(client):
    r = client.post("/jira/issues/OPS-9/comments", json={"text": "", "requested_by": WHO}, headers=H)
    assert r.json()["ok"] is False and r.json()["error_status"] == 422


def test_approval_routes_are_not_agent_tools():
    paths = make().app.openapi()["paths"]
    assert not [p for p in paths if p.startswith("/approvals")]


# ---- uncertain writes, stuck claims, and what the agent sees of a proposal (v9) ----

def audit_outcomes(caplog, operation: str) -> list[str]:
    return [json.loads(r.getMessage())["outcome"] for r in caplog.records
            if r.name == "audit" and json.loads(r.getMessage()).get("operation") == operation]


@respx.mock
def test_connector_timeout_after_sending_a_change_is_unknown(client, caplog):
    caplog.set_level(logging.INFO, logger="audit")
    respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(side_effect=httpx.ReadTimeout("slow"))
    row = propose_comment(client)
    r = client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(WHO))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "unknown"
    assert r.json()["answer"]["ok"] is False and r.json()["answer"]["error_status"] == 504
    assert "Check" in r.json()["answer"]["error"]
    assert audit_outcomes(caplog, "add_comment")[-1] == "unknown"


@respx.mock
def test_change_that_never_reached_the_system_is_failed(client):
    respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(side_effect=httpx.ConnectError("refused"))
    row = propose_comment(client)
    r = client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(WHO))
    assert r.json()["status"] == "failed"


@respx.mock
def test_unexpected_error_does_not_leave_the_change_executing(client, caplog):
    caplog.set_level(logging.INFO, logger="audit")
    respx.post(f"{SITE}/rest/api/3/issue").mock(return_value=httpx.Response(201, json={"unexpected": True}))
    r = client.post("/jira/issues", json={"project": "OPS", "summary": "Disk alert", "requested_by": WHO}, headers=H)
    row = r.json()["data"][0]
    r = client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(WHO))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "unknown"
    assert r.json()["answer"]["ok"] is False
    assert client.get(f"/approvals/{row['approval_id']}", headers=approver(WHO)).json()["status"] == "unknown"
    assert client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(WHO)).status_code == 409
    assert audit_outcomes(caplog, "create_issue")[-1] == "unknown"


@respx.mock
def test_agent_gets_a_masked_short_proposal_but_the_approver_and_system_get_the_exact_text(client):
    route = respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(return_value=httpx.Response(201, json={"id": "5"}))
    text = "Reset done. password=Hunter2Secret! " + "x" * 3000
    r = client.post("/jira/issues/OPS-9/comments", json={"text": text, "requested_by": WHO}, headers=H)
    body = r.json()
    row = body["data"][0]
    seen = row["details"]["text"]
    assert "Hunter2Secret" not in seen
    assert len(seen) <= 600
    assert body["masked"]["count"] >= 1
    assert f"[[approve:{row['approval_id']}]]" in row["next_step"]
    exact = client.get(f"/approvals/{row['approval_id']}", headers=approver(WHO)).json()["details"]["text"]
    assert exact == text
    client.post(f"/approvals/{row['approval_id']}/approve", headers=approver(WHO))
    assert "Hunter2Secret" in route.calls.last.request.content.decode()


def test_a_change_being_run_is_never_dropped_to_make_room():
    import asyncio
    store = PendingStore(max_items=2)
    kw = dict(domain="jira", operation="add_comment", system="Jira", action="a", target="t",
              details={}, params={}, requested_by=WHO)
    running = store.create(**kw)
    asyncio.run(store.claim(running.id, WHO))
    store.create(**kw)
    store.create(**kw)
    store.create(**kw)
    assert store.get(running.id, WHO).status == "executing"
