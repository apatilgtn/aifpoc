import json

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from orchestrator.agent_client import AgentClient
from orchestrator.conversation import ConversationStore
from orchestrator.main import Settings, create_app

AUD = "api://chat-api-test"
AGENT_URL = "https://apim.test/agent/responses"


def sse(*events: dict) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


CANNED = sse(
    {"type": "response.created"},
    {"type": "response.output_item.added", "item": {"type": "openapi_call", "name": "azure_platform_list_resources"}},
    {"type": "response.output_item.done", "item": {"type": "openapi_call", "name": "azure_platform_list_resources"}},
    {"type": "response.output_text.delta", "delta": "There "},
    {"type": "response.output_text.delta", "delta": "are 11 "},
    {"type": "response.output_text.delta", "delta": "resources."},
    {"type": "response.completed"},
)


def parse(body: str) -> list[tuple[str, dict]]:
    out = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        out.append((lines["event"], json.loads(lines["data"])))
    return out


@pytest.fixture
def settings():
    return Settings(tenant_id="t", chat_api_audience=AUD, agent_api_url=AGENT_URL, environment="test")


@pytest.fixture
def client(settings, validator_for):
    app = create_app(settings, validator_for(AUD), AgentClient(AGENT_URL), ConversationStore())
    return TestClient(app)


@pytest.fixture
def user_token(make_token):
    return make_token(AUD, roles=["Chat.User"], upn="u@contoso.test")


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_chat_requires_token(client):
    assert client.post("/api/chat", json={"message": "hi"}).status_code == 401


def test_chat_rejects_expired_token(client, make_token):
    token = make_token(AUD, roles=["Chat.User"], expires_in=-60)
    r = client.post("/api/chat", json={"message": "hi"}, headers=auth(token))
    assert r.status_code == 401
    assert "invalid_token" in r.headers["www-authenticate"]


def test_chat_rejects_user_without_role(client, make_token):
    token = make_token(AUD, roles=[], upn="u@contoso.test")
    assert client.post("/api/chat", json={"message": "hi"}, headers=auth(token)).status_code == 403


def test_chat_rejects_oversized_message(client, user_token):
    r = client.post("/api/chat", json={"message": "x" * 4001}, headers=auth(user_token))
    assert r.status_code == 413


def test_chat_rejects_empty_message(client, user_token):
    assert client.post("/api/chat", json={"message": "   "}, headers=auth(user_token)).status_code == 422


@respx.mock
def test_chat_streams_events_in_order(client, user_token):
    respx.post(AGENT_URL).mock(return_value=httpx.Response(200, content=CANNED,
                                                           headers={"content-type": "text/event-stream"}))
    r = client.post("/api/chat", json={"message": "list resources"}, headers=auth(user_token))
    assert r.status_code == 200
    events = parse(r.text)
    names = [e[0] for e in events]
    assert names == ["meta", "tool_calling", "tool_result_ok", "text", "text", "text", "done"]
    assert events[1][1]["source"] == "azure"
    assert events[-1][1] == {"sources": ["azure"]}


@respx.mock
def test_chat_forwards_user_token_and_correlation_id(client, user_token):
    route = respx.post(AGENT_URL).mock(return_value=httpx.Response(200, content=CANNED))
    r = client.post("/api/chat", json={"message": "hi"}, headers=auth(user_token))
    meta = parse(r.text)[0][1]
    sent = route.calls.last.request
    assert sent.headers["authorization"] == f"Bearer {user_token}"
    assert sent.headers["x-correlation-id"] == meta["correlation_id"]
    body = json.loads(sent.content)
    assert body["stream"] is True
    assert body["input"][-1] == {"role": "user", "content": "hi"}


@respx.mock
def test_conversation_history_sent_on_second_turn(client, user_token):
    route = respx.post(AGENT_URL).mock(return_value=httpx.Response(200, content=CANNED))
    first = client.post("/api/chat", json={"message": "first"}, headers=auth(user_token))
    cid = parse(first.text)[0][1]["conversation_id"]
    client.post("/api/chat", json={"conversation_id": cid, "message": "second"}, headers=auth(user_token))
    sent = json.loads(route.calls.last.request.content)["input"]
    assert sent == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "There are 11 resources."},
        {"role": "user", "content": "second"},
    ]


@respx.mock
def test_stream_upstream_error_emits_error_event(client, user_token):
    partial = sse({"type": "response.output_text.delta", "delta": "There "})  # no completed event
    respx.post(AGENT_URL).mock(return_value=httpx.Response(200, content=partial))
    events = parse(client.post("/api/chat", json={"message": "hi"}, headers=auth(user_token)).text)
    assert events[-1][0] == "error"


@respx.mock
def test_upstream_429_emits_error_event(client, user_token):
    respx.post(AGENT_URL).mock(return_value=httpx.Response(429, text="Rate limit is exceeded"))
    events = parse(client.post("/api/chat", json={"message": "hi"}, headers=auth(user_token)).text)
    assert events[-1] == ("error", {"message": "The assistant is busy. Try again in a minute.", "status": 429})


@respx.mock
def test_upstream_connect_failure_emits_error_event(client, user_token):
    respx.post(AGENT_URL).mock(side_effect=httpx.ConnectError("no route"))
    events = parse(client.post("/api/chat", json={"message": "hi"}, headers=auth(user_token)).text)
    assert events[-1][0] == "error"
    assert events[-1][1]["status"] == 502


def test_refuses_to_start_auth_disabled_outside_local():
    with pytest.raises(ValueError):
        Settings(tenant_id="t", chat_api_audience=AUD, agent_api_url=AGENT_URL, environment="azure",
                 auth_disabled=True)


def test_store_keeps_last_20_messages():
    store = ConversationStore()
    for i in range(25):
        store.append("c", "user", str(i))
    hist = store.history("c")
    assert len(hist) == 20
    assert hist[0]["content"] == "5"
