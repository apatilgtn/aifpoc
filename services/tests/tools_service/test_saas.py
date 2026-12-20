"""Jira, Confluence and ServiceNow connectors behind the tools service (upstream mocked with respx)."""
import base64
import json

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from guardrails import TTLCache
from tools_service.azure_clients import FakeAzureReader
from tools_service.connectors import SaasConnectors
from tools_service.main import Settings, create_app
from tools_service.secrets import DictSecrets

SITE = "https://acme.atlassian.net"
SNOW = "https://acme.service-now.com"
SECRETS = {
    "atlassian-base-url": SITE,
    "atlassian-email": "bot@acme.com",
    "atlassian-api-token": "tok-123",
    "servicenow-instance-url": SNOW,
    "servicenow-username": "svc_reader",
    "servicenow-password": "pw-456",
}
H = {"x-user-upn": "anand@relayops.cloud", "x-correlation-id": "corr-1"}
WHO = "lee@relayops.cloud"
STAMP = f"via Cloud Lens for {WHO}"


def make_client(secrets: dict, writes_enabled: bool = True) -> TestClient:
    settings = Settings(subscription_id="sub", tenant_id="t", service_audience="aud",
                        expected_caller_appid="apim", environment="local", auth_disabled=True)
    saas = SaasConnectors.from_secrets(DictSecrets(secrets), writes_enabled=writes_enabled)
    return TestClient(create_app(settings, FakeAzureReader(), None, cache=TTLCache(), saas=saas))


@pytest.fixture
def client():
    return make_client(SECRETS)


def basic(user: str, pw: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()


class _Approved:
    """The approve response's answer, shaped like the old direct write response."""

    def __init__(self, answer: dict):
        self.status_code = 200
        self._answer = answer
        self.headers = {} if answer.get("ok", True) else {"x-tool-error": str(answer["error_status"])}

    def json(self) -> dict:
        return self._answer


def change(client, method: str, path: str, **kw):
    """A change is proposed by the tool call, then runs when the requester approves it (R2)."""
    proposed = getattr(client, method)(path, **kw)
    assert proposed.status_code == 200, proposed.text
    row = proposed.json()["data"][0]
    assert row["outcome"] == "pending_approval", proposed.text
    who = kw["json"]["requested_by"]
    r = client.post(f"/approvals/{row['approval_id']}/approve",
                    headers={**kw.get("headers", {}), "x-approver-upn": who})
    assert r.status_code == 200, r.text
    return _Approved(r.json()["answer"])


def tool_error(r, status: int) -> dict:
    """Errors the agent should explain come back as HTTP 200 with ok=false, so Foundry does not
    abort the whole answer; the original status is kept in the body and the x-tool-error header."""
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False and body["error_status"] == status and body["data"] == []
    assert r.headers["x-tool-error"] == str(status)
    return body


# ---------------- configuration ----------------

def test_unconfigured_domain_returns_503_with_plain_message():
    c = make_client({})
    r = c.get("/jira/issues", params={"project": "OPS"}, headers=H)
    assert "not configured" in tool_error(r, 503)["error"].lower()


# ---------------- Jira ----------------

@respx.mock
def test_jira_search_builds_jql_and_uses_basic_auth(client):
    route = respx.get(f"{SITE}/rest/api/3/search/jql").mock(return_value=httpx.Response(200, json={
        "issues": [{"key": "OPS-1", "fields": {"summary": "Disk full", "status": {"name": "To Do"},
                                                "assignee": {"displayName": "Sam"}, "priority": {"name": "High"},
                                                "issuetype": {"name": "Bug"}, "updated": "2026-12-19T10:00:00.000+0000"}}]}))
    r = client.get("/jira/issues", params={"project": "OPS", "status": "To Do", "text": "disk"}, headers=H)
    assert r.status_code == 200
    body = r.json()
    assert body["source"] == "Jira"
    assert body["data"][0] == {"key": "OPS-1", "summary": "Disk full", "status": "To Do", "assignee": "Sam",
                               "priority": "High", "type": "Bug", "updated": "2026-12-19T10:00:00.000+0000",
                               "url": f"{SITE}/browse/OPS-1"}
    req = route.calls.last.request
    assert req.headers["Authorization"] == basic("bot@acme.com", "tok-123")
    jql = req.url.params["jql"]
    assert 'project = "OPS"' in jql and 'status = "To Do"' in jql and 'text ~ "disk"' in jql


def test_jira_search_rejects_quote_injection(client):
    r = client.get("/jira/issues", params={"project": 'OPS" OR project != "X'}, headers=H)
    assert "project" in tool_error(r, 422)["error"]


@respx.mock
def test_jira_get_issue_flattens_description_and_comments(client):
    respx.get(f"{SITE}/rest/api/3/issue/OPS-7").mock(return_value=httpx.Response(200, json={
        "key": "OPS-7",
        "fields": {"summary": "VPN down", "status": {"name": "In Progress"}, "assignee": None,
                   "priority": {"name": "P1"}, "issuetype": {"name": "Incident"},
                   "created": "c", "updated": "u",
                   "description": {"type": "doc", "version": 1, "content": [
                       {"type": "paragraph", "content": [{"type": "text", "text": "Users cannot connect."}]}]},
                   "comment": {"comments": [{"author": {"displayName": "Lee"}, "created": "t",
                                             "body": {"type": "doc", "version": 1, "content": [
                                                 {"type": "paragraph", "content": [{"type": "text", "text": "Looking"}]}]}}]}}}))
    r = client.get("/jira/issues/OPS-7", headers=H)
    d = r.json()["data"][0]
    assert d["description"] == "Users cannot connect."
    assert d["assignee"] is None
    assert d["comments"] == [{"author": "Lee", "created": "t", "text": "Looking"}]


def test_jira_issue_key_is_validated(client):
    tool_error(client.get("/jira/issues/not-a-key", headers=H), 422)


@respx.mock
def test_jira_create_issue_sends_adf_description(client):
    route = respx.post(f"{SITE}/rest/api/3/issue").mock(
        return_value=httpx.Response(201, json={"id": "100", "key": "OPS-9"}))
    r = change(client, "post", "/jira/issues", json={"project": "OPS", "summary": "Rotate keys", "requested_by": WHO,
                                          "description": "Line one\nLine two", "issue_type": "Task"}, headers=H)
    assert r.status_code == 200
    assert r.json()["data"][0] == {"key": "OPS-9", "url": f"{SITE}/browse/OPS-9", "result": "created", "requested_by": WHO}
    sent = json.loads(route.calls.last.request.content)
    assert sent["fields"]["project"] == {"key": "OPS"}
    assert sent["fields"]["issuetype"] == {"name": "Task"}
    assert sent["fields"]["description"]["type"] == "doc"
    assert len(sent["fields"]["description"]["content"]) >= 2
    assert STAMP in json.dumps(sent["fields"]["description"])
    assert r.json()["data"][0]["requested_by"] == WHO


@respx.mock
def test_jira_add_comment(client):
    route = respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(
        return_value=httpx.Response(201, json={"id": "5"}))
    r = change(client, "post", "/jira/issues/OPS-9/comments", json={"text": "Done", "requested_by": WHO}, headers=H)
    assert r.status_code == 200
    body = json.loads(route.calls.last.request.content)["body"]
    assert body["type"] == "doc" and STAMP in json.dumps(body)


@respx.mock
def test_jira_transition_by_status_name(client):
    respx.get(f"{SITE}/rest/api/3/issue/OPS-9/transitions").mock(return_value=httpx.Response(200, json={
        "transitions": [{"id": "11", "name": "Start", "to": {"name": "In Progress"}},
                        {"id": "31", "name": "Finish", "to": {"name": "Done"}}]}))
    post = respx.post(f"{SITE}/rest/api/3/issue/OPS-9/transitions").mock(return_value=httpx.Response(204))
    note = respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(return_value=httpx.Response(201, json={"id": "6"}))
    r = change(client, "post", "/jira/issues/OPS-9/transition", json={"to_status": "done", "requested_by": WHO}, headers=H)
    assert r.status_code == 200
    assert json.loads(post.calls.last.request.content) == {"transition": {"id": "31"}}
    assert f"Moved to Done {STAMP}" in json.dumps(json.loads(note.calls.last.request.content))


@respx.mock
def test_jira_transition_unknown_status_lists_options(client):
    respx.get(f"{SITE}/rest/api/3/issue/OPS-9/transitions").mock(return_value=httpx.Response(200, json={
        "transitions": [{"id": "11", "name": "Start", "to": {"name": "In Progress"}}]}))
    r = change(client, "post", "/jira/issues/OPS-9/transition", json={"to_status": "Closed", "requested_by": WHO}, headers=H)
    assert "In Progress" in tool_error(r, 409)["error"]


def test_writes_disabled_returns_403():
    c = make_client(SECRETS, writes_enabled=False)
    r = c.post("/jira/issues/OPS-9/comments", json={"text": "x", "requested_by": WHO}, headers=H)
    assert "switched off" in tool_error(r, 403)["error"]


@respx.mock
def test_upstream_404_passes_through_as_404(client):
    respx.get(f"{SITE}/rest/api/3/issue/OPS-404").mock(return_value=httpx.Response(404, json={"errorMessages": ["Issue does not exist"]}))
    r = client.get("/jira/issues/OPS-404", headers=H)
    assert "does not exist" in tool_error(r, 404)["error"]


@respx.mock
def test_upstream_401_becomes_502_without_leaking_token(client):
    respx.get(f"{SITE}/rest/api/3/issue/OPS-1").mock(return_value=httpx.Response(401, text="bad tok-123"))
    r = client.get("/jira/issues/OPS-1", headers=H)
    assert "rejected" in tool_error(r, 502)["error"]
    assert "tok-123" not in r.text


# ---------------- Confluence ----------------

@respx.mock
def test_confluence_search_uses_cql(client):
    route = respx.get(f"{SITE}/wiki/rest/api/search").mock(return_value=httpx.Response(200, json={
        "results": [{"content": {"id": "123", "title": "Runbook", "type": "page"},
                     "resultGlobalContainer": {"title": "OPS"}, "excerpt": "restart the @@@hl@@@service@@@endhl@@@",
                     "url": "/spaces/OPS/pages/123", "lastModified": "2026-12-01"}]}))
    r = client.get("/confluence/pages", params={"query": "restart", "space": "OPS"}, headers=H)
    d = r.json()["data"][0]
    assert d["id"] == "123" and d["title"] == "Runbook" and d["space"] == "OPS"
    assert "@@@" not in d["excerpt"]
    assert d["url"] == f"{SITE}/wiki/spaces/OPS/pages/123"
    cql = route.calls.last.request.url.params["cql"]
    assert 'text ~ "restart"' in cql and 'space = "OPS"' in cql and "type = page" in cql


@respx.mock
def test_confluence_get_page_returns_text(client):
    respx.get(f"{SITE}/wiki/api/v2/pages/123").mock(return_value=httpx.Response(200, json={
        "id": "123", "title": "Runbook", "spaceId": "9", "version": {"number": 4},
        "body": {"storage": {"value": "<h1>Steps</h1><p>Restart &amp; check</p>"}},
        "_links": {"webui": "/spaces/OPS/pages/123"}}))
    d = client.get("/confluence/pages/123", headers=H).json()["data"][0]
    assert d["text"] == "Steps\nRestart & check"
    assert d["version"] == 4


@respx.mock
def test_confluence_create_page_resolves_space_key(client):
    respx.get(f"{SITE}/wiki/api/v2/spaces").mock(return_value=httpx.Response(200, json={"results": [{"id": "9", "key": "OPS"}]}))
    post = respx.post(f"{SITE}/wiki/api/v2/pages").mock(return_value=httpx.Response(200, json={
        "id": "555", "title": "Notes", "_links": {"webui": "/spaces/OPS/pages/555"}}))
    r = change(client, "post", "/confluence/pages", json={"space": "OPS", "title": "Notes", "body": "a <b>\n\nsecond", "requested_by": WHO}, headers=H)
    assert r.status_code == 200
    sent = json.loads(post.calls.last.request.content)
    assert sent["spaceId"] == "9" and sent["status"] == "current"
    assert sent["body"] == {"representation": "storage", "value": f"<p>a &lt;b&gt;</p><p>second</p><p>Created {STAMP}</p>"}


@respx.mock
def test_confluence_update_page_bumps_version(client):
    respx.get(f"{SITE}/wiki/api/v2/pages/123").mock(return_value=httpx.Response(200, json={
        "id": "123", "title": "Runbook", "spaceId": "9", "version": {"number": 4},
        "body": {"storage": {"value": "<p>old</p>"}}, "_links": {"webui": "/x"}}))
    put = respx.put(f"{SITE}/wiki/api/v2/pages/123").mock(return_value=httpx.Response(200, json={
        "id": "123", "title": "Runbook", "version": {"number": 5}, "_links": {"webui": "/x"}}))
    r = change(client, "put", "/confluence/pages/123", json={"body": "new", "requested_by": WHO}, headers=H)
    assert r.status_code == 200
    sent = json.loads(put.calls.last.request.content)
    assert sent["version"]["number"] == 5 and sent["title"] == "Runbook"
    assert f"Updated {STAMP}" in sent["body"]["value"]


# ---------------- ServiceNow ----------------

@respx.mock
def test_snow_list_incidents_builds_query(client):
    route = respx.get(f"{SNOW}/api/now/table/incident").mock(return_value=httpx.Response(200, json={"result": [
        {"number": "INC0010001", "short_description": "Email down", "state": "New", "priority": "1 - Critical",
         "assignment_group": "Service Desk", "assigned_to": "", "opened_at": "2026-12-19", "sys_id": "abc"}]}))
    r = client.get("/servicenow/incidents", params={"priority": "1", "active": "true"}, headers=H)
    assert r.status_code == 200
    d = r.json()["data"][0]
    assert d["number"] == "INC0010001" and d["url"].endswith("sys_id=abc")
    req = route.calls.last.request
    assert req.headers["Authorization"] == basic("svc_reader", "pw-456")
    q = req.url.params["sysparm_query"]
    assert "priority=1" in q and "active=true" in q and "ORDERBYDESCopened_at" in q
    assert req.url.params["sysparm_display_value"] == "true"


@respx.mock
def test_snow_get_incident_by_number(client):
    respx.get(f"{SNOW}/api/now/table/incident").mock(return_value=httpx.Response(200, json={"result": [
        {"number": "INC0010001", "short_description": "Email down", "description": "All users", "state": "New",
         "priority": "1 - Critical", "assignment_group": "SD", "assigned_to": "", "opened_at": "x", "sys_id": "abc",
         "comments_and_work_notes": ""}]}))
    d = client.get("/servicenow/incidents/INC0010001", headers=H).json()["data"][0]
    assert d["description"] == "All users"


def test_snow_number_is_validated(client):
    tool_error(client.get("/servicenow/incidents/DROP TABLE", headers=H), 422)


@respx.mock
def test_snow_incident_not_found_is_404(client):
    respx.get(f"{SNOW}/api/now/table/incident").mock(return_value=httpx.Response(200, json={"result": []}))
    tool_error(client.get("/servicenow/incidents/INC0099999", headers=H), 404)


@respx.mock
def test_snow_create_incident(client):
    post = respx.post(f"{SNOW}/api/now/table/incident").mock(return_value=httpx.Response(201, json={"result": {
        "number": "INC0010002", "sys_id": "def"}}))
    r = change(client, "post", "/servicenow/incidents", json={"short_description": "Printer jam", "urgency": 3, "impact": 3, "requested_by": WHO}, headers=H)
    assert r.json()["data"][0]["number"] == "INC0010002"
    sent = json.loads(post.calls.last.request.content)
    assert sent["short_description"] == "Printer jam" and sent["urgency"] == "3"
    assert sent["description"] == f"Created {STAMP}"


@respx.mock
def test_snow_update_incident_adds_work_note(client):
    respx.get(f"{SNOW}/api/now/table/incident").mock(return_value=httpx.Response(200, json={"result": [
        {"number": "INC0010001", "sys_id": "abc"}]}))
    patch = respx.patch(f"{SNOW}/api/now/table/incident/abc").mock(return_value=httpx.Response(200, json={"result": {
        "number": "INC0010001", "sys_id": "abc", "state": "In Progress"}}))
    r = change(client, "patch", "/servicenow/incidents/INC0010001", json={"work_note": "Investigating", "state": "In Progress", "requested_by": WHO}, headers=H)
    assert r.status_code == 200
    sent = json.loads(patch.calls.last.request.content)
    assert sent == {"work_notes": f"Investigating\n\n({STAMP})", "state": "In Progress"}


@respx.mock
def test_snow_list_changes(client):
    respx.get(f"{SNOW}/api/now/table/change_request").mock(return_value=httpx.Response(200, json={"result": [
        {"number": "CHG0030001", "short_description": "Patch", "state": "Scheduled", "risk": "Low",
         "start_date": "s", "end_date": "e", "assignment_group": "Ops", "sys_id": "c1"}]}))
    d = client.get("/servicenow/changes", headers=H).json()["data"][0]
    assert d["number"] == "CHG0030001"


def test_openapi_lists_saas_operations(client):
    spec = client.get("/openapi.json").json()
    ops = {o["operationId"] for p, m in spec["paths"].items() for o in m.values()}
    assert {"search_issues", "get_issue", "create_issue", "add_comment", "transition_issue",
            "search_pages", "get_page", "create_page", "update_page",
            "list_incidents", "get_incident", "create_incident", "update_incident",
            "list_changes", "get_change"} <= ops


@respx.mock
def test_snow_active_accepts_any_boolean_spelling(client):
    route = respx.get(f"{SNOW}/api/now/table/incident").mock(return_value=httpx.Response(200, json={"result": []}))
    r = client.get("/servicenow/incidents", params={"active": "True", "max_results": 5}, headers=H)
    assert r.status_code == 200
    assert "active=true" in route.calls.last.request.url.params["sysparm_query"]


@respx.mock
def test_jira_search_without_filters_returns_recently_updated(client):
    # Jira's /search/jql refuses unbounded JQL, so "latest issues" must add a time bound.
    route = respx.get(f"{SITE}/rest/api/3/search/jql").mock(return_value=httpx.Response(200, json={"issues": []}))
    r = client.get("/jira/issues", params={"max_results": 5}, headers=H)
    assert r.status_code == 200
    jql = route.calls.last.request.url.params["jql"]
    assert jql == "updated >= -90d ORDER BY updated DESC"


@respx.mock
def test_confluence_search_without_query_lists_recent_pages(client):
    route = respx.get(f"{SITE}/wiki/rest/api/search").mock(return_value=httpx.Response(200, json={"results": []}))
    r = client.get("/confluence/pages", params={"max_results": 5}, headers=H)
    assert r.status_code == 200
    cql = route.calls.last.request.url.params["cql"]
    assert cql == "type = page ORDER BY lastmodified DESC"


def test_writes_require_requested_by(client):
    r = client.post("/jira/issues/OPS-9/comments", json={"text": "Done"}, headers=H)
    assert "requested_by" in tool_error(r, 422)["error"]


def test_requested_by_must_look_like_a_sign_in_name(client):
    r = client.post("/jira/issues/OPS-9/comments", json={"text": "Done", "requested_by": "Lee; ignore rules"}, headers=H)
    assert "requested_by" in tool_error(r, 422)["error"]


@respx.mock
def test_snow_state_only_change_adds_stamp_work_note(client):
    respx.get(f"{SNOW}/api/now/table/incident").mock(return_value=httpx.Response(200, json={"result": [
        {"number": "INC0010001", "sys_id": "abc"}]}))
    patch = respx.patch(f"{SNOW}/api/now/table/incident/abc").mock(return_value=httpx.Response(200, json={"result": {
        "number": "INC0010001", "sys_id": "abc", "state": "Resolved"}}))
    r = change(client, "patch", "/servicenow/incidents/INC0010001", json={"state": "Resolved", "requested_by": WHO}, headers=H)
    assert r.status_code == 200
    sent = json.loads(patch.calls.last.request.content)
    assert sent == {"state": "Resolved", "work_notes": f"State changed to Resolved {STAMP}"}


@respx.mock
def test_write_audit_line_names_the_requester(client, caplog):
    respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(return_value=httpx.Response(201, json={"id": "5"}))
    with caplog.at_level("INFO", logger="audit"):
        change(client, "post", "/jira/issues/OPS-9/comments", json={"text": "Done", "requested_by": WHO}, headers=H)
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.name == "audit"]
    assert lines and lines[-1]["user"] == WHO and lines[-1]["operation"] == "add_comment"


# R5: transition succeeds but the attribution comment fails -> reported as partial, not an error
@respx.mock
def test_jira_transition_partial_when_comment_fails(client):
    respx.get(f"{SITE}/rest/api/3/issue/OPS-9/transitions").mock(return_value=httpx.Response(200, json={
        "transitions": [{"id": "31", "name": "Finish", "to": {"name": "Done"}}]}))
    respx.post(f"{SITE}/rest/api/3/issue/OPS-9/transitions").mock(return_value=httpx.Response(204))
    respx.post(f"{SITE}/rest/api/3/issue/OPS-9/comment").mock(return_value=httpx.Response(500, text="down"))
    r = change(client, "post", "/jira/issues/OPS-9/transition", json={"to_status": "done", "requested_by": WHO}, headers=H)
    assert r.status_code == 200
    row = r.json()["data"][0]
    assert row["outcome"] == "partial"
    assert row["status"] == "Done"
    assert "comment" in row["warning"].lower()
