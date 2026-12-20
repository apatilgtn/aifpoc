import time
from collections import OrderedDict, deque
from typing import Callable

MAX_MESSAGES = 20
TTL_SECONDS = 8 * 3600
MAX_CONVERSATIONS = 2000


class ConversationStore:
    """Current-chat history, in memory only (spec decision 7).

    Each conversation belongs to the user who started it (owner = "tenant:object id" from the
    token). Reading or adding to someone else's conversation raises PermissionError. Idle
    conversations expire after ttl_seconds, and only the most recent max_conversations are kept.
    """

    def __init__(self, ttl_seconds: float = TTL_SECONDS, max_conversations: int = MAX_CONVERSATIONS,
                 clock: Callable[[], float] = time.monotonic):
        self._ttl = ttl_seconds
        self._max = max_conversations
        self._clock = clock
        self._items: OrderedDict[str, dict] = OrderedDict()

    def _live(self, cid: str) -> dict | None:
        item = self._items.get(cid)
        if item is None:
            return None
        if self._clock() - item["touched"] > self._ttl:
            del self._items[cid]
            return None
        return item

    def owner(self, cid: str) -> str | None:
        item = self._live(cid)
        return item["owner"] if item else None

    def history(self, cid: str, owner: str) -> list[dict]:
        item = self._live(cid)
        if item is None:
            return []
        if item["owner"] != owner:
            raise PermissionError(cid)
        return list(item["messages"])

    def append(self, cid: str, owner: str, role: str, content: str) -> None:
        item = self._live(cid)
        if item is None:
            item = {"owner": owner, "messages": deque(maxlen=MAX_MESSAGES)}
            self._items[cid] = item
            while len(self._items) > self._max:
                self._items.popitem(last=False)
        elif item["owner"] != owner:
            raise PermissionError(cid)
        item["messages"].append({"role": role, "content": content})
        item["touched"] = self._clock()
        self._items.move_to_end(cid)
