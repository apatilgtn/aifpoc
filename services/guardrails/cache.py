import time
from typing import Any, Callable


class TTLCache:
    def __init__(self, now: Callable[[], float] = time.monotonic):
        self._now = now
        self._items: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any | None:
        item = self._items.get(key)
        if item is None:
            return None
        expires, value = item
        if self._now() >= expires:
            del self._items[key]
            return None
        return value

    def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        self._items[key] = (self._now() + ttl_seconds, value)
