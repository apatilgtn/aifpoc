"""Server-side approval of changes (review finding R2).

A change tool never changes anything: it validates the request and stores it here as a pending
change, and the agent tells the user to approve it. The change runs only when the requester
approves it through the APIM approvals API, which takes the user's own token, requires the
Chat.Writer role and passes the verified sign-in name as x-approver-upn. The Tools API that the
agent calls deletes that header, so the agent cannot approve anything itself.

Each pending change runs at most once, expires after ttl seconds, and is attributed to the
verified approver, not to anything the model wrote.
"""
import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Annotated, Any, Awaitable, Callable

from fastapi import FastAPI, Header, HTTPException, Path

from guardrails import Answer, CallContext, GuardrailTimeout, mask
from guardrails.audit import audit_line

from .connectors import NotConfigured, UncertainWrite, UpstreamError, WritesDisabled

TTL_SECONDS = 600
MAX_PENDING = 500
APPROVAL_ID = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"

Executor = Callable[..., Awaitable[Answer]]


@dataclass
class PendingChange:
    id: str
    domain: str
    operation: str
    system: str
    action: str
    target: str
    details: dict
    params: dict
    requested_by: str
    created: float
    expires: float
    status: str = "pending"          # pending, executing, done, partial, failed, unknown, cancelled
    approver: str | None = None
    result: dict | None = field(default=None)

    def view(self, now: float) -> dict:
        status = "expired" if self.status == "pending" and now > self.expires else self.status
        return {"approval_id": self.id, "status": status, "system": self.system, "action": self.action,
                "target": self.target, "details": self.details, "requested_by": self.requested_by,
                "expires_in_seconds": max(0, int(self.expires - now)) if status == "pending" else 0,
                "result": self.result}


class PendingStore:
    def __init__(self, ttl_seconds: float = TTL_SECONDS, max_items: int = MAX_PENDING,
                 clock: Callable[[], float] = time.monotonic):
        self._ttl, self._max, self._clock = ttl_seconds, max_items, clock
        self._items: dict[str, PendingChange] = {}
        self._lock = asyncio.Lock()

    def now(self) -> float:
        return self._clock()

    def create(self, **kw: Any) -> PendingChange:
        now = self._clock()
        if len(self._items) >= self._max:
            # Drop finished and expired entries first, then the oldest pending ones. A change being
            # run is never dropped: its outcome is still needed. The store may briefly exceed max.
            for cid in [c for c, p in self._items.items()
                        if p.status not in ("pending", "executing") or (p.status == "pending" and now > p.expires)]:
                del self._items[cid]
            pending = [c for c, p in self._items.items() if p.status == "pending"]
            while len(self._items) >= self._max and pending:
                del self._items[pending.pop(0)]
        change = PendingChange(id=str(uuid.uuid4()), created=now, expires=now + self._ttl, **kw)
        self._items[change.id] = change
        return change

    def _owned(self, cid: str, who: str) -> PendingChange:
        change = self._items.get(cid)
        if change is None:
            raise HTTPException(404, "No such pending change.")
        if who.lower() != change.requested_by.lower():
            raise HTTPException(403, "Only the person who asked for this change can see or approve it.")
        return change

    def get(self, cid: str, who: str) -> PendingChange:
        return self._owned(cid, who)

    async def claim(self, cid: str, who: str) -> PendingChange:
        """Move a pending change to executing, once. Raises 404/403/409/410."""
        async with self._lock:
            change = self._owned(cid, who)
            if change.status != "pending":
                raise HTTPException(409, f"This change is already {change.status}.")
            if self._clock() > change.expires:
                raise HTTPException(410, "This change expired before it was approved. Ask again.")
            change.status, change.approver = "executing", who
            return change

    async def cancel(self, cid: str, who: str) -> PendingChange:
        async with self._lock:
            change = self._owned(cid, who)
            if change.status != "pending":
                raise HTTPException(409, f"This change is already {change.status}.")
            change.status = "cancelled"
            return change


SUMMARY_CHARS = 500


def _short(value: Any) -> Any:
    if isinstance(value, str) and len(value) > SUMMARY_CHARS:
        return value[:SUMMARY_CHARS] + f"... ({len(value)} characters in total; the full text is in the approval card)"
    return value


def pending_answer(change: PendingChange, now: float) -> Answer:
    """What the agent gets back from a change tool."""
    from datetime import datetime, timezone

    # The agent gets a masked, shortened view. The exact text stays in the store for the approver's
    # preview and for the change itself.
    view = change.view(now)
    details, report = mask({k: _short(v) for k, v in view["details"].items()})
    row = {"outcome": "pending_approval", **view, "details": details,
           "next_step": ("The change has not been made yet. Show the user what will change and tell them to "
                         "approve it with the Approve button in Cloud Lens. End your reply with exactly "
                         f"[[approve:{change.id}]] on its own line.")}
    return Answer(source="Cloud Lens approvals", retrieved_at=datetime.now(timezone.utc), from_cache=False,
                  scope=f"approval:{change.id}", data=[row], truncated=False, next=None, masked=report)


def _failure(status: int, message: str) -> dict:
    return {"ok": False, "error_status": status, "error": message, "data": []}


def register_approvals(app: FastAPI, Ctx, store: PendingStore, executors: dict[tuple[str, str], Executor]) -> None:
    def approver_of(x_approver_upn: str | None) -> str:
        if not x_approver_upn:
            raise HTTPException(403, "Approvals must come through the Cloud Lens approvals API.")
        return x_approver_upn

    Id = Annotated[str, Path(pattern=APPROVAL_ID)]
    Approver = Annotated[str | None, Header()]

    @app.get("/approvals/{approval_id}", include_in_schema=False)
    async def get_approval(ctx: Ctx, approval_id: Id, x_approver_upn: Approver = None):
        return store.get(approval_id, approver_of(x_approver_upn)).view(store.now())

    @app.post("/approvals/{approval_id}/cancel", include_in_schema=False)
    async def cancel_approval(ctx: Ctx, approval_id: Id, x_approver_upn: Approver = None):
        who = approver_of(x_approver_upn)
        change = await store.cancel(approval_id, who)
        audit_line(caller=ctx.caller, user=who, correlation_id=ctx.correlation_id, approval_id=change.id,
                   domain=change.domain, operation=change.operation, write=True, outcome="cancelled")
        return change.view(store.now())

    @app.post("/approvals/{approval_id}/approve", include_in_schema=False)
    async def approve(ctx: Ctx, approval_id: Id, x_approver_upn: Approver = None):
        who = approver_of(x_approver_upn)
        change = await store.claim(approval_id, who)
        run = executors[(change.domain, change.operation)]
        as_approver = CallContext(caller=ctx.caller, user=change.requested_by,
                                  correlation_id=ctx.correlation_id, approval_id=change.id)
        try:
            answer = await run(as_approver, **change.params)
            body = {"ok": True, **answer.model_dump(mode="json")}
            partial = any(r.get("outcome") == "partial" for r in answer.data if isinstance(r, dict))
            change.status = "partial" if partial else "done"
        except (GuardrailTimeout, UncertainWrite):
            change.status = "unknown"
            body = _failure(504, "The system did not answer in time; the change may or may not have been made. "
                                 "Check the record before asking again.")
        except UpstreamError as exc:
            change.status, body = "failed", _failure(exc.status, exc.message)
        except WritesDisabled:
            change.status, body = "failed", _failure(403, "Write operations are switched off.")
        except NotConfigured as exc:
            change.status, body = "failed", _failure(503, str(exc))
        except Exception as exc:  # never leave a change stuck in "executing"
            change.status = "unknown"
            body = _failure(500, "Something unexpected happened while making the change "
                                 f"({type(exc).__name__}); it may or may not have been made. "
                                 "Check the record before asking again.")
        change.result = body
        return {**change.view(store.now()), "answer": body}
