import asyncio
import functools
import json
import time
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
            max_tokens: int = 4000, cache: TTLCache | None = None):
    """Wrap a read operation: cache, timeout, mask, truncate, audit."""
    store = cache if cache is not None else _default_cache

    def decorator(fn: Op) -> Callable[..., Awaitable[Answer]]:
        @functools.wraps(fn)
        async def wrapper(ctx: CallContext, **params) -> Answer:
            started = time.perf_counter()
            key = f"{domain}:{operation}:{json.dumps(params, sort_keys=True, default=str)}"
            cached: Answer | None = store.get(key)
            if cached is not None:
                answer = cached.model_copy(update={"from_cache": True})
            else:
                try:
                    rows, source, scope = await asyncio.wait_for(fn(ctx, **params), timeout_s)
                except asyncio.TimeoutError as exc:
                    raise GuardrailTimeout(f"{domain}.{operation} timed out after {timeout_s}s") from exc
                rows, report = mask(rows)
                rows, truncated, nxt = truncate_rows(rows, max_tokens)
                answer = Answer(source=source, retrieved_at=datetime.now(timezone.utc),
                                from_cache=False, scope=scope, data=rows, truncated=truncated,
                                next=nxt, masked=report)
                store.set(key, answer, ttl_seconds)
            audit_line(caller=ctx.caller, user=ctx.user, correlation_id=ctx.correlation_id,
                       domain=domain, operation=operation, cache_hit=answer.from_cache,
                       rows=len(answer.data), masked_count=answer.masked.count,
                       duration_ms=round((time.perf_counter() - started) * 1000, 1))
            return answer

        return wrapper

    return decorator
