import json
from typing import Any


def estimate_tokens(obj: Any) -> int:
    return len(json.dumps(obj, default=str)) // 4


def truncate_rows(rows: list[dict], max_tokens: int = 4000) -> tuple[list[dict], bool, str | None]:
    """Keep as many leading rows as fit in max_tokens."""
    if estimate_tokens(rows) <= max_tokens:
        return rows, False, None
    kept: list[dict] = []
    used = 2  # the list brackets
    budget = max_tokens * 4
    for row in rows:
        size = len(json.dumps(row, default=str)) + 2  # ", " separator
        if used + size > budget:
            break
        kept.append(row)
        used += size
    return kept, True, f"offset={len(kept)}"
