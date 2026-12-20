from collections import defaultdict, deque

MAX_MESSAGES = 20


class ConversationStore:
    """Current-chat history, in memory only (spec decision 7)."""

    def __init__(self):
        self._items: dict[str, deque] = defaultdict(lambda: deque(maxlen=MAX_MESSAGES))

    def append(self, cid: str, role: str, content: str) -> None:
        self._items[cid].append({"role": role, "content": content})

    def history(self, cid: str) -> list[dict]:
        return list(self._items.get(cid, []))
