"""ServiceNow Table API (incident, change_request).

Auth: basic with an integration user (Key Vault secrets servicenow-instance-url,
servicenow-username, servicenow-password). Display values are requested so states,
groups and users come back as names.
"""
from .base import BasicAuthClient, UpstreamError

INCIDENT_LIST = "number,short_description,state,priority,assignment_group,assigned_to,opened_at,sys_id"
INCIDENT_ONE = INCIDENT_LIST + ",description,urgency,impact,category,caller_id,comments_and_work_notes"
CHANGE_LIST = "number,short_description,state,risk,start_date,end_date,assignment_group,sys_id"
CHANGE_ONE = CHANGE_LIST + ",description,type,implementation_plan,backout_plan"


def _flat(v):
    if isinstance(v, dict):
        return v.get("display_value") or v.get("value")
    return v


class ServiceNowClient(BasicAuthClient):
    system = "ServiceNow"
    url_secret, user_secret, password_secret = "servicenow-instance-url", "servicenow-username", "servicenow-password"

    async def _rows(self, table: str, query: str, fields: str, limit: int) -> list[dict]:
        resp = await self.request("GET", f"/api/now/table/{table}",
                                  params={"sysparm_query": query, "sysparm_fields": fields,
                                          "sysparm_limit": limit, "sysparm_display_value": "true",
                                          "sysparm_exclude_reference_link": "true"})
        base = await self.base_url()
        rows = []
        for r in resp.json().get("result", []):
            row = {k: _flat(v) for k, v in r.items()}
            row["url"] = f"{base}/nav_to.do?uri={table}.do?sys_id={row.get('sys_id')}"
            rows.append(row)
        return rows

    async def _one(self, table: str, number: str, fields: str) -> dict:
        rows = await self._rows(table, f"number={number}", fields, 1)
        if not rows:
            raise UpstreamError(404, f"{number} was not found in ServiceNow.")
        return rows[0]

    @staticmethod
    def _query(filters: dict[str, str | None], order: str) -> str:
        parts = [f"{k}={v}" for k, v in filters.items() if v not in (None, "")]
        return "^".join(parts + [f"ORDERBYDESC{order}"])

    async def list_incidents(self, state=None, priority=None, assignment_group=None, active=None, max_results=20):
        q = self._query({"state": state, "priority": priority, "assignment_group.name": assignment_group,
                         "active": active}, "opened_at")
        return await self._rows("incident", q, INCIDENT_LIST, max_results)

    async def get_incident(self, number: str) -> dict:
        return await self._one("incident", number, INCIDENT_ONE)

    async def create_incident(self, short_description: str, description: str | None, urgency: int,
                              impact: int, assignment_group: str | None) -> dict:
        body = {"short_description": short_description, "urgency": str(urgency), "impact": str(impact)}
        if description:
            body["description"] = description
        if assignment_group:
            body["assignment_group"] = assignment_group
        r = (await self.request("POST", "/api/now/table/incident", json=body)).json()["result"]
        base = await self.base_url()
        return {"number": _flat(r.get("number")), "sys_id": _flat(r.get("sys_id")), "result": "created",
                "url": f"{base}/nav_to.do?uri=incident.do?sys_id={_flat(r.get('sys_id'))}"}

    async def update_incident(self, number: str, work_note: str | None, state: str | None,
                              comment: str | None) -> dict:
        current = await self._one("incident", number, "number,sys_id")
        body = {}
        if work_note:
            body["work_notes"] = work_note
        if comment:
            body["comments"] = comment
        if state:
            body["state"] = state
        if not body:
            raise UpstreamError(400, "Nothing to update: give a work note, comment or state.")
        r = (await self.request("PATCH", f"/api/now/table/incident/{current['sys_id']}", json=body)).json()["result"]
        return {"number": number, "state": _flat(r.get("state")), "result": "updated"}

    async def list_changes(self, state=None, assignment_group=None, max_results=20):
        q = self._query({"state": state, "assignment_group.name": assignment_group}, "start_date")
        return await self._rows("change_request", q, CHANGE_LIST, max_results)

    async def get_change(self, number: str) -> dict:
        return await self._one("change_request", number, CHANGE_ONE)
