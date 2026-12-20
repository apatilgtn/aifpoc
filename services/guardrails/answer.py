from datetime import datetime

from pydantic import BaseModel


class MaskReport(BaseModel):
    count: int = 0
    found: list[str] = []  # kinds found, never the values


class CallContext(BaseModel):
    caller: str
    user: str | None = None
    correlation_id: str
    approval_id: str | None = None   # set when a change runs after the user approved it


class Answer(BaseModel):
    """The standard answer every operation returns."""

    source: str
    retrieved_at: datetime
    from_cache: bool
    scope: str
    data: list[dict]
    truncated: bool
    next: str | None
    masked: MaskReport
    not_checked: list[str] = []
