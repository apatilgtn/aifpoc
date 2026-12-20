"""Jira Cloud (REST v3) and Confluence Cloud (REST v2 + CQL search) on one Atlassian site.

Auth: basic with the account email and an Atlassian API token (Key Vault secrets
atlassian-base-url, atlassian-email, atlassian-api-token).
"""
import html
import re

from .base import BasicAuthClient, UpstreamError

ISSUE_FIELDS = "summary,status,assignee,priority,issuetype,updated"


def _q(value: str) -> str:
    """Quote a value for JQL/CQL. Callers already restrict the characters; this is belt and braces."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def adf(text: str) -> dict:
    """Plain text -> Atlassian Document Format, one paragraph per line."""
    lines = [ln for ln in text.splitlines() if ln.strip()] or [text]
    return {"type": "doc", "version": 1,
            "content": [{"type": "paragraph", "content": [{"type": "text", "text": ln}]} for ln in lines]}


def adf_text(node) -> str:
    """Atlassian Document Format -> plain text (paragraph per line)."""
    if not node:
        return ""
    if isinstance(node, str):
        return node
    if node.get("type") == "text":
        return node.get("text", "")
    parts = [adf_text(c) for c in node.get("content", [])]
    sep = "\n" if node.get("type") in ("doc", "bulletList", "orderedList", "table", "tableRow") else ""
    return sep.join(p for p in parts if p is not None).strip()


def _name(obj, key="name"):
    return obj.get(key) if isinstance(obj, dict) else None


class JiraClient(BasicAuthClient):
    system = "Jira"
    url_secret, user_secret, password_secret = "atlassian-base-url", "atlassian-email", "atlassian-api-token"

    async def _issue_row(self, issue: dict) -> dict:
        f = issue.get("fields", {})
        return {"key": issue["key"], "summary": f.get("summary"), "status": _name(f.get("status")),
                "assignee": _name(f.get("assignee"), "displayName"), "priority": _name(f.get("priority")),
                "type": _name(f.get("issuetype")), "updated": f.get("updated"),
                "url": f"{await self.base_url()}/browse/{issue['key']}"}

    async def search(self, project=None, status=None, assignee=None, text=None, jql=None, max_results=20):
        clauses = []
        if project:
            clauses.append(f"project = {_q(project)}")
        if status:
            clauses.append(f"status = {_q(status)}")
        if assignee:
            clauses.append("assignee = currentUser()" if assignee.lower() == "me" else f"assignee = {_q(assignee)}")
        if text:
            clauses.append(f"text ~ {_q(text)}")
        query = " AND ".join(clauses)
        if jql:
            query = f"({jql})" + (f" AND {query}" if query else "")
        if not query:
            query = "updated >= -90d"  # /search/jql refuses unbounded JQL; "latest issues" = last 90 days
        resp = await self.request("GET", "/rest/api/3/search/jql",
                                  params={"jql": f"{query} ORDER BY updated DESC", "maxResults": max_results,
                                          "fields": ISSUE_FIELDS})
        return [await self._issue_row(i) for i in resp.json().get("issues", [])]

    async def get_issue(self, key: str) -> dict:
        resp = await self.request("GET", f"/rest/api/3/issue/{key}",
                                  params={"fields": ISSUE_FIELDS + ",created,description,comment"})
        issue = resp.json()
        row = await self._issue_row(issue)
        f = issue.get("fields", {})
        comments = (f.get("comment") or {}).get("comments", [])[-5:]
        row.update(created=f.get("created"), description=adf_text(f.get("description")),
                   comments=[{"author": _name(c.get("author"), "displayName"), "created": c.get("created"),
                              "text": adf_text(c.get("body"))} for c in comments])
        return row

    async def create_issue(self, project: str, summary: str, issue_type: str, description: str | None) -> dict:
        fields = {"project": {"key": project}, "summary": summary, "issuetype": {"name": issue_type}}
        if description:
            fields["description"] = adf(description)
        key = (await self.request("POST", "/rest/api/3/issue", json={"fields": fields})).json()["key"]
        return {"key": key, "url": f"{await self.base_url()}/browse/{key}", "result": "created"}

    async def add_comment(self, key: str, text: str) -> dict:
        await self.request("POST", f"/rest/api/3/issue/{key}/comment", json={"body": adf(text)})
        return {"key": key, "result": "comment added"}

    async def transition(self, key: str, to_status: str) -> dict:
        options = (await self.request("GET", f"/rest/api/3/issue/{key}/transitions")).json().get("transitions", [])
        wanted = to_status.strip().lower()
        match = next((t for t in options if (_name(t.get("to")) or "").lower() == wanted
                      or (t.get("name") or "").lower() == wanted), None)
        if not match:
            allowed = ", ".join(sorted({_name(t.get("to")) or t.get("name") for t in options})) or "none"
            raise UpstreamError(409, f"{key} cannot move to '{to_status}'. Allowed next statuses: {allowed}.")
        await self.request("POST", f"/rest/api/3/issue/{key}/transitions", json={"transition": {"id": match["id"]}})
        return {"key": key, "status": _name(match.get("to")) or match.get("name"), "result": "transitioned"}


_TAGS = re.compile(r"<[^>]+>")
_BLOCK_END = re.compile(r"</(p|h[1-6]|li|tr|div|pre|blockquote)>|<br\s*/?>", re.I)


def storage_to_text(value: str, limit: int = 8000) -> str:
    text = _BLOCK_END.sub("\n", value or "")
    text = html.unescape(_TAGS.sub("", text))
    lines = [ln.strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)[:limit]


def text_to_storage(text: str) -> str:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return "".join("<p>" + html.escape(p, quote=False).replace("\n", "<br/>") + "</p>" for p in paras)


class ConfluenceClient(BasicAuthClient):
    system = "Confluence"
    url_secret, user_secret, password_secret = "atlassian-base-url", "atlassian-email", "atlassian-api-token"

    async def _web(self, links: dict | None) -> str | None:
        path = (links or {}).get("webui")
        return f"{await self.base_url()}/wiki{path}" if path else None

    async def search(self, query: str | None = None, space: str | None = None, max_results: int = 10):
        cql = "type = page"
        if query:
            cql += f" AND text ~ {_q(query)}"
        if space:
            cql += f" AND space = {_q(space)}"
        if not query:
            cql += " ORDER BY lastmodified DESC"
        resp = await self.request("GET", "/wiki/rest/api/search", params={"cql": cql, "limit": max_results})
        base = await self.base_url()
        rows = []
        for r in resp.json().get("results", []):
            c = r.get("content", {})
            rows.append({"id": c.get("id"), "title": c.get("title"),
                         "space": (r.get("resultGlobalContainer") or {}).get("title"),
                         "excerpt": re.sub(r"@@@(end)?hl@@@", "", r.get("excerpt", ""))[:300],
                         "last_modified": r.get("lastModified"),
                         "url": f"{base}/wiki{r['url']}" if r.get("url") else None})
        return rows

    async def _page(self, page_id: str) -> dict:
        return (await self.request("GET", f"/wiki/api/v2/pages/{page_id}", params={"body-format": "storage"})).json()

    async def get_page(self, page_id: str) -> dict:
        p = await self._page(page_id)
        return {"id": p["id"], "title": p.get("title"), "version": (p.get("version") or {}).get("number"),
                "text": storage_to_text(((p.get("body") or {}).get("storage") or {}).get("value", "")),
                "url": await self._web(p.get("_links"))}

    async def create_page(self, space: str, title: str, body: str, parent_id: str | None = None) -> dict:
        spaces = (await self.request("GET", "/wiki/api/v2/spaces", params={"keys": space})).json().get("results", [])
        if not spaces:
            raise UpstreamError(404, f"Confluence space '{space}' was not found.")
        payload = {"spaceId": spaces[0]["id"], "status": "current", "title": title,
                   "body": {"representation": "storage", "value": text_to_storage(body)}}
        if parent_id:
            payload["parentId"] = parent_id
        p = (await self.request("POST", "/wiki/api/v2/pages", json=payload)).json()
        return {"id": p["id"], "title": p.get("title"), "url": await self._web(p.get("_links")), "result": "created"}

    async def update_page(self, page_id: str, body: str, title: str | None = None) -> dict:
        current = await self._page(page_id)
        version = (current.get("version") or {}).get("number", 1) + 1
        payload = {"id": page_id, "status": "current", "title": title or current.get("title"),
                   "body": {"representation": "storage", "value": text_to_storage(body)},
                   "version": {"number": version, "message": "Updated by Cloud Lens"}}
        p = (await self.request("PUT", f"/wiki/api/v2/pages/{page_id}", json=payload)).json()
        return {"id": p.get("id", page_id), "title": p.get("title"), "version": version,
                "url": await self._web(p.get("_links")), "result": "updated"}
