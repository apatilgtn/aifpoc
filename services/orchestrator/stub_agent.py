"""Local stand-in for the APIM agent API. Streams a canned Foundry-shaped answer."""
import asyncio
import json

from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

app = FastAPI(title="stub agent (local only)")

TOOL = {"type": "openapi_call", "name": "azure_platform_list_resources"}


@app.post("/agent/responses")
async def responses(request: Request):
    body = await request.json()
    question = (body.get("input") or [{}])[-1].get("content", "")
    words = f"(stub) You asked: {question}. The POC resource group has 11 resources.".split(" ")
    events = [{"type": "response.created"},
              {"type": "response.output_item.added", "item": TOOL},
              {"type": "response.output_item.done", "item": TOOL}]
    events += [{"type": "response.output_text.delta", "delta": w + " "} for w in words]
    events.append({"type": "response.completed"})

    async def stream():
        for e in events:
            yield f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"
            await asyncio.sleep(0.05)

    return StreamingResponse(stream(), media_type="text/event-stream")
