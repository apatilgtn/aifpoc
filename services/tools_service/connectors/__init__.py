"""SaaS connectors (Jira, Confluence, ServiceNow) and their shared HTTP plumbing."""
from dataclasses import dataclass

from ..secrets import SecretSource
from .atlassian import ConfluenceClient, JiraClient
from .base import NotConfigured, UncertainWrite, UpstreamError, WritesDisabled
from .servicenow import ServiceNowClient


@dataclass
class SaasConnectors:
    jira: JiraClient
    confluence: ConfluenceClient
    servicenow: ServiceNowClient
    writes_enabled: bool = True

    @classmethod
    def from_secrets(cls, secrets: SecretSource, writes_enabled: bool = True) -> "SaasConnectors":
        return cls(jira=JiraClient(secrets), confluence=ConfluenceClient(secrets),
                   servicenow=ServiceNowClient(secrets), writes_enabled=writes_enabled)


__all__ = ["SaasConnectors", "JiraClient", "ConfluenceClient", "ServiceNowClient",
           "NotConfigured", "UpstreamError", "WritesDisabled"]
