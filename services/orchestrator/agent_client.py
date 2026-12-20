"""Calls the APIM agent API and yields the upstream stream's JSON events."""
import json
from typing import AsyncIterator

import httpx


class AgentError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class AgentClient:
    def __init__(self, url: str, timeout: httpx.Timeout | None = None):
        self.url = url
        # Stay under the 240 s Container Apps ingress limit.
        self.timeout = timeout or httpx.Timeout(130, read=120)

    async def stream(self, user_token: str, input: list[dict], correlation_id: str) -> AsyncIterator[dict]:
        headers = {"Authorization": f"Bearer {user_token}", "x-correlation-id": correlation_id,
                   "Accept": "text/event-stream"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                async with client.stream("POST", self.url, json={"input": input, "stream": True},
                                         headers=headers) as resp:
                    if resp.status_code != 200:
                        await resp.aread()
                        raise AgentError(resp.status_code, resp.text[:300])
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if not data or data == "[DONE]":
                            continue
                        yield json.loads(data)
        except httpx.HTTPError as exc:
            raise AgentError(502, f"agent API unreachable: {exc}") from exc
