"""The agent definition: one OpenAPI tool per system, APIM-owned headers stripped, confirm-before-change rules."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec_ = importlib.util.spec_from_file_location("build_agent_body", ROOT / "infra" / "scripts" / "build_agent_body.py")
mod = importlib.util.module_from_spec(spec_)
spec_.loader.exec_module(mod)

SPEC = json.loads((ROOT / "infra" / "tools-openapi.json").read_text())


def body():
    return mod.build(SPEC, "apim.example.net", "/conn/id", "gpt-4.1-mini")


def tools():
    return {t["openapi"]["name"]: t["openapi"] for t in body()["definition"]["tools"]}


def test_one_tool_per_system_with_only_its_paths():
    t = tools()
    assert set(t) == {"azure_platform", "jira", "confluence", "servicenow"}
    for name, prefix in [("azure_platform", "/azure/"), ("jira", "/jira/"), ("confluence", "/confluence/"),
                         ("servicenow", "/servicenow/")]:
        paths = t[name]["spec"]["paths"]
        assert paths and all(p.startswith(prefix) for p in paths), name


def test_tools_use_project_connection_and_apim_server():
    for t in tools().values():
        assert t["auth"] == {"type": "project_connection", "security_scheme": {"project_connection_id": "/conn/id"}}
        assert t["spec"]["servers"] == [{"url": "https://apim.example.net/tools"}]


def test_apim_owned_headers_are_not_tool_inputs():
    for t in tools().values():
        for ops in t["spec"]["paths"].values():
            for op in ops.values():
                names = {p["name"].lower() for p in op.get("parameters", []) if p.get("in") == "header"}
                assert not names & {"authorization", "x-user-upn", "x-correlation-id"}


def test_azure_tool_is_read_only():
    for ops in tools()["azure_platform"]["spec"]["paths"].values():
        assert set(ops) == {"get"}


def test_instructions_require_confirmation_before_changes():
    text = body()["definition"]["instructions"].lower()
    assert "confirm" in text and "before" in text
    assert "azure" in text and "read-only" in text


def test_instructions_explain_ok_false_tool_errors():
    text = body()["definition"]["instructions"]
    assert '"ok": false' in text and "error" in text


def test_read_only_agent_has_no_change_operations():
    b = mod.build(SPEC, "apim.example.net", "/conn/id", "gpt-4.1-mini", read_only=True)
    methods = {m for t in b["definition"]["tools"] for ops in t["openapi"]["spec"]["paths"].values() for m in ops}
    assert methods == {"get"}
    text = b["definition"]["instructions"]
    assert "read-only" in text.lower() and "cannot make changes" in text.lower()
    assert "requested_by" not in text


def test_read_write_instructions_explain_requested_by():
    text = body()["definition"]["instructions"]
    assert "requested_by" in text and "Signed-in user" in text


# R2: the agent cannot make changes itself; changes wait for the user's Approve button
def test_instructions_explain_server_side_approval():
    text = body()["definition"]["instructions"]
    assert "[[approve:" in text
    assert "approve button" in text.lower()
    assert "never say" in text.lower() and "has been made" in text.lower()


def test_spec_write_operations_say_nothing_changes_until_approved():
    for path, ops in SPEC["paths"].items():
        for method, op in ops.items():
            if method != "get":
                assert "until they approve" in op["summary"], path


def test_spec_has_no_approval_routes():
    assert not [p for p in SPEC["paths"] if p.startswith("/approvals")]
