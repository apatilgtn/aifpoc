import json

from fastapi.testclient import TestClient

from orchestrator.events import map_foundry_event
from orchestrator.stub_agent import app


def test_stub_stream_maps_to_tool_text_and_done():
    r = TestClient(app).post("/agent/responses", json={"input": [{"role": "user", "content": "hi"}], "stream": True})
    assert r.status_code == 200
    events = [json.loads(l[5:]) for l in r.text.splitlines() if l.startswith("data:")]
    names = [n for e in events for n, _ in map_foundry_event(e)]
    assert names[0] == "tool_calling"
    assert "text" in names
    assert names[-1] == "done"
