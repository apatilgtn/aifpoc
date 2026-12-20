"""Map Foundry Responses stream events to the UI's event names.

Foundry event names are confirmed against a real stream in plan Task 9; keep the
whole mapping in this one function.
"""

import json
import re

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_MARKER = re.compile(r"\[\[approve:(" + UUID + r")\]\]")
_IN_OUTPUT = re.compile(r'"approval_id"\s*:\s*"(' + UUID + r')"')

TOOL_ITEM_TYPES = {"openapi_call", "function_call", "mcp_call"}
SOURCES = (("azure_platform", "azure"), ("jira", "jira"), ("confluence", "confluence"), ("servicenow", "servicenow"))


def source_for(tool_name: str) -> str:
    for prefix, source in SOURCES:
        if tool_name.startswith(prefix):
            return source
    return "other"


def approval_ids_in_text(text: str) -> list[str]:
    """Approval ids the agent was told to end its reply with, as [[approve:<id>]]."""
    return list(dict.fromkeys(_MARKER.findall(text)))


def _approvals_in_output(item: dict) -> list[tuple[str, dict]]:
    output = item.get("output")
    if output is None:
        return []
    text = output if isinstance(output, str) else json.dumps(output)
    return [("approval", {"approval_id": a}) for a in dict.fromkeys(_IN_OUTPUT.findall(text))]


def map_foundry_event(evt: dict) -> list[tuple[str, dict]]:
    kind = evt.get("type")
    if kind == "response.output_text.delta":
        return [("text", {"delta": evt.get("delta", "")})]
    if kind in ("response.output_item.added", "response.output_item.done"):
        item = evt.get("item") or {}
        if item.get("type") not in TOOL_ITEM_TYPES:
            return []
        name = item.get("name") or item.get("type")
        if kind.endswith("added"):
            return [("tool_calling", {"tool": name, "source": source_for(name)})]
        return [("tool_result_ok", {"tool": name})] + _approvals_in_output(item)
    if kind == "response.completed":
        return [("done", {})]
    if kind in ("response.failed", "error"):
        err = (evt.get("response") or {}).get("error") or evt.get("error") or {}
        return [("error", {"message": err.get("message", "The assistant failed."), "status": 502})]
    return []
