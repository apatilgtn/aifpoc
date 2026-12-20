"""Readers for Azure data. The real one uses the service's managed identity."""
import asyncio
from datetime import datetime, timedelta, timezone
from typing import Protocol


class AzureReader(Protocol):
    async def resources(self, type: str | None = None, rg: str | None = None) -> list[dict]: ...
    async def rg_summary(self, name: str) -> list[dict]: ...
    async def activity(self, days: int) -> list[dict]: ...
    async def alerts(self) -> list[dict]: ...
    async def health(self, resource_id: str) -> list[dict]: ...
    async def cost_by_service(self) -> list[dict]: ...


class FakeAzureReader:
    """Canned data for tests and the local compose run."""

    def __init__(self, resources=None, summary=None, activity=None, alerts=None, health=None, cost=None):
        self._resources = resources if resources is not None else [
            {"name": "aifpoc-vnet", "type": "microsoft.network/virtualnetworks",
             "resourceGroup": "rg-aifoundry-poc", "location": "australiaeast", "tags": {}},
        ]
        self._summary = summary if summary is not None else [{"type": "microsoft.network/virtualnetworks", "count": 1}]
        self._activity = activity if activity is not None else []
        self._alerts = alerts if alerts is not None else []
        self._health = health if health is not None else [{"availabilityState": "Available"}]
        self._cost = cost if cost is not None else [{"service": "Virtual Network", "cost": 0.0, "currency": "AUD"}]

    async def resources(self, type=None, rg=None):
        return [r for r in self._resources
                if (type is None or r.get("type", "").lower() == type.lower())
                and (rg is None or r.get("resourceGroup", "").lower() == rg.lower())]

    async def rg_summary(self, name):
        return self._summary

    async def activity(self, days):
        return self._activity

    async def alerts(self):
        return self._alerts

    async def health(self, resource_id):
        return self._health

    async def cost_by_service(self):
        return self._cost


class AzureSdkReader:
    """Real reads. Inputs are validated by the routes before they reach a query."""

    def __init__(self, subscription_id: str, billing_account_id: str | None = None,
                 billing_profile_id: str | None = None, credential=None):
        from azure.identity import DefaultAzureCredential

        self.sub = subscription_id
        self.billing_account_id = billing_account_id
        self.billing_profile_id = billing_profile_id
        self.cred = credential or DefaultAzureCredential()

    async def _graph(self, query: str) -> list[dict]:
        from azure.mgmt.resourcegraph import ResourceGraphClient
        from azure.mgmt.resourcegraph.models import QueryRequest

        def run():
            client = ResourceGraphClient(self.cred)
            return client.resources(QueryRequest(subscriptions=[self.sub], query=query)).data

        return list(await asyncio.to_thread(run))

    async def resources(self, type=None, rg=None):
        q = "Resources"
        if type:
            q += f" | where type =~ '{type}'"
        if rg:
            q += f" | where resourceGroup =~ '{rg}'"
        q += " | project name, type, resourceGroup, location, tags | order by name asc | limit 1000"
        return await self._graph(q)

    async def rg_summary(self, name):
        return await self._graph(
            f"Resources | where resourceGroup =~ '{name}' | summarize resources=count() by type"
            " | order by resources desc")

    async def activity(self, days):
        from azure.mgmt.monitor import MonitorManagementClient

        since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

        def run():
            client = MonitorManagementClient(self.cred, self.sub)
            rows = []
            for e in client.activity_logs.list(filter=f"eventTimestamp ge '{since}'"):
                rows.append({"time": e.event_timestamp, "operation": e.operation_name.localized_value
                             if e.operation_name else None, "status": e.status.value if e.status else None,
                             "caller": e.caller, "resourceId": e.resource_id})
                if len(rows) >= 500:
                    break
            return rows

        return await asyncio.to_thread(run)

    async def alerts(self):
        from azure.mgmt.alertsmanagement import AlertsManagementClient

        def run():
            client = AlertsManagementClient(self.cred, self.sub)
            out = []
            for a in client.alerts.get_all(monitor_condition="Fired"):
                e = a.properties.essentials
                out.append({"name": a.name, "severity": e.severity, "state": e.alert_state,
                            "target": e.target_resource, "fired": e.start_date_time})
            return out

        return await asyncio.to_thread(run)

    async def health(self, resource_id):
        from azure.mgmt.resourcehealth import ResourceHealthMgmtClient

        def run():
            client = ResourceHealthMgmtClient(self.cred, self.sub)
            s = client.availability_statuses.get_by_resource(resource_id)
            p = s.properties
            return [{"availabilityState": p.availability_state, "summary": p.summary,
                     "reasonType": p.reason_type, "occurredTime": p.occured_time}]

        return await asyncio.to_thread(run)

    def _cost_scope(self) -> str:
        # Subscription scope fails on this offer; billing profile scope works (spec 7.6).
        return (f"/providers/Microsoft.Billing/billingAccounts/{self.billing_account_id}"
                f"/billingProfiles/{self.billing_profile_id}")

    def _cost_definition(self):
        from azure.mgmt.costmanagement.models import (QueryAggregation, QueryComparisonExpression,
                                                      QueryDataset, QueryDefinition, QueryFilter,
                                                      QueryGrouping)

        return QueryDefinition(
            type="ActualCost", timeframe="MonthToDate",
            dataset=QueryDataset(
                aggregation={"totalCost": QueryAggregation(name="Cost", function="Sum")},
                grouping=[QueryGrouping(type="Dimension", name="ServiceName")],
                filter=QueryFilter(dimensions=QueryComparisonExpression(
                    name="SubscriptionId", operator="In", values_property=[self.sub]))))

    async def cost_by_service(self):
        from azure.mgmt.costmanagement import CostManagementClient

        scope, definition = self._cost_scope(), self._cost_definition()

        def run():
            result = CostManagementClient(self.cred).query.usage(scope, definition)
            cols = [c.name for c in result.columns]
            return [dict(zip(cols, row)) for row in result.rows]

        return await asyncio.to_thread(run)
