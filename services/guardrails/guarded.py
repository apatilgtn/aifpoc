import asyncio
import functools
import json
import time
import uuid
from datetime import datetime, timezone
from typing import Awaitable, Callable

from .answer import Answer, CallContext
from .audit import audit_line
from .cache import TTLCache
from .limits import truncate_rows
from .masking import mask

Op = Callable[..., Awaitable[tuple[list[dict], str, str]]]

_default_cache = TTLCache()


class GuardrailTimeout(Exception):
    pass


def guarded(domain: str, operation: str, ttl_seconds: int, timeout_s: float = 20,
            max_tokens: int = 4000, cache: TTLCache | None = None, write: bool = False):
    """Wrap an operation: cache, timeout, mask, truncate, audit.

    Every exit path writes an audit line with an outcome: success, partial, error or timeout.
    A write first records an "attempt" line, and a write that times out is "unknown",
    because the upstream system may still have committed it. Writes are never cached."""
    store = cache if cache is not None else _default_cache

    def decorator(fn: Op) -> Callable[..., Awaitable[Answer]]:
        @functools.wraps(fn)
        async def wrapper(ctx: CallContext, **params) -> Answer:
            started = time.perf_counter()
            op_id = str(uuid.uuid4())

            def audit(outcome: str, answer: Answer | None = None, error: str | None = None) -> None:
                fields = dict(caller=ctx.caller, user=ctx.user, correlation_id=ctx.correlation_id,
                              operation_id=op_id, domain=domain, operation=operation, write=write,
                              outcome=outcome, duration_ms=round((time.perf_counter() - started) * 1000, 1))
                if answer is not None:
                    fields.update(cache_hit=answer.from_cache, rows=len(answer.data),
                                  masked_count=answer.masked.count)
                if error:
                    fields["error"] = error
                if ctx.approval_id:
                    fields["approval_id"] = ctx.approval_id
                audit_line(**fields)

            key = f"{domain}:{operation}:{json.dumps(params, sort_keys=True, default=str)}"
            cached: Answer | None = None if write else store.get(key)
            if cached is not None:
                answer = cached.model_copy(update={"from_cache": True})
                audit("success", answer)
                return answer
            if write:
                audit("attempt")
            try:
                rows, source, scope = await asyncio.wait_for(fn(ctx, **params), timeout_s)
            except asyncio.TimeoutError as exc:
                audit("unknown" if write else "timeout", error="timeout")
                raise GuardrailTimeout(f"{domain}.{operation} timed out after {timeout_s}s") from exc
            except Exception as exc:
                # Only the exception type: messages can carry upstream text. For a write, any failure
                # not known to have happened before sending (exc.uncertain False) leaves the outcome unknown.
                unknown = write and getattr(exc, "uncertain", True)
                audit("unknown" if unknown else "error", error=type(exc).__name__)
                raise
            rows, report = mask(rows)
            rows, truncated, nxt = truncate_rows(rows, max_tokens)
            answer = Answer(source=source, retrieved_at=datetime.now(timezone.utc),
                            from_cache=False, scope=scope, data=rows, truncated=truncated,
                            next=nxt, masked=report)
            if not write:
                store.set(key, answer, ttl_seconds)
            partial = any(isinstance(r, dict) and r.get("outcome") == "partial" for r in rows)
            audit("partial" if partial else "success", answer)
            return answer

        return wrapper

    return decorator
