"""R2: static checks on the APIM policies that keep approval out of the agent's reach."""
import xml.etree.ElementTree as ET
from pathlib import Path

APIM = Path(__file__).resolve().parents[2] / "infra" / "apim"


def policy(name: str) -> ET.Element:
    return ET.fromstring((APIM / name).read_text(encoding="utf-8"))


def test_tools_api_deletes_any_approver_header_the_agent_sends():
    inbound = policy("tools-api-policy.xml").find("inbound")
    deletes = [h.get("name") for h in inbound.iter("set-header") if h.get("exists-action") == "delete"]
    assert "x-approver-upn" in deletes


def test_approvals_api_requires_a_writer_user_token():
    root = policy("approvals-api-policy.xml")
    token = root.find("inbound/validate-azure-ad-token")
    assert [a.text for a in token.find("audiences")] == ["__CHAT_API_APP_ID__", "api://__CHAT_API_APP_ID__"]
    assert [v.text for v in token.find("required-claims/claim")] == ["Chat.Writer"]


def test_approvals_api_sets_approver_from_the_validated_token_only():
    inbound = policy("approvals-api-policy.xml").find("inbound")
    approver = [h for h in inbound.iter("set-header") if h.get("name") == "x-approver-upn"]
    assert len(approver) == 1 and approver[0].get("exists-action") == "override"
    assert 'context.Variables["jwt"]' in approver[0].find("value").text
    assert inbound.find("authentication-managed-identity").get("resource") == "api://__TOOLS_SERVICE_APP_ID__"
