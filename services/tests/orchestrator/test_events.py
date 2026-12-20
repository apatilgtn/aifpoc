import json

from orchestrator.events import approval_ids_in_text, map_foundry_event, source_for


def test_text_delta():
    assert map_foundry_event({"type": "response.output_text.delta", "delta": "Hi"}) == [("text", {"delta": "Hi"})]


def test_tool_call_added_maps_to_tool_calling_with_source():
    evt = {"type": "response.output_item.added", "item": {"type": "openapi_call", "name": "azure_platform_list_resources"}}
    assert map_foundry_event(evt) == [("tool_calling", {"tool": "azure_platform_list_resources", "source": "azure"})]


def test_function_call_added_also_maps():
    evt = {"type": "response.output_item.added", "item": {"type": "function_call", "name": "jira_search"}}
    assert map_foundry_event(evt)[0][1]["source"] == "jira"


def test_tool_call_done_maps_to_tool_result_ok():
    evt = {"type": "response.output_item.done", "item": {"type": "openapi_call", "name": "servicenow_get_incident"}}
    assert map_foundry_event(evt) == [("tool_result_ok", {"tool": "servicenow_get_incident"})]


def test_message_item_is_ignored():
    assert map_foundry_event({"type": "response.output_item.added", "item": {"type": "message"}}) == []


def test_completed_maps_to_done():
    assert map_foundry_event({"type": "response.completed"}) == [("done", {})]


def test_failed_maps_to_error():
    out = map_foundry_event({"type": "response.failed", "response": {"error": {"message": "boom"}}})
    assert out == [("error", {"message": "boom", "status": 502})]


def test_unknown_event_ignored():
    assert map_foundry_event({"type": "response.created"}) == []


def test_source_for_prefixes():
    assert source_for("azure_platform_x") == "azure"
    assert source_for("jira_x") == "jira"
    assert source_for("servicenow_x") == "servicenow"
    assert source_for("mystery") == "other"


def test_source_for_saas_tools():
    from orchestrator.events import source_for
    assert source_for("jira_search_issues") == "jira"
    assert source_for("confluence_get_page") == "confluence"
    assert source_for("servicenow_list_incidents") == "servicenow"


# R2: approval ids reach the UI from the tool result (when the stream carries it) or the reply's marker
AID = "3f2b8c1e-4d5a-4b6c-8d7e-9f0a1b2c3d4e"


def test_tool_output_with_approval_id_maps_to_approval_event():
    output = json.dumps({"data": [{"outcome": "pending_approval", "approval_id": AID}]})
    evt = {"type": "response.output_item.done", "item": {"type": "openapi_call", "name": "jira_add_comment", "output": output}}
    assert ("approval", {"approval_id": AID}) in map_foundry_event(evt)


def test_approval_ids_in_text():
    text = f"Here is the change.\n\n[[approve:{AID}]]\n[[approve:not-a-uuid]]"
    assert approval_ids_in_text(text) == [AID]
