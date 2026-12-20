"""Orchestrator: checks the user, forwards the question to the APIM agent API, streams the answer."""
import json
import logging
import os
import uuid
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, field_validator, model_validator

from shared.entra import EntraTokenValidator, InvalidToken, bearer

from .agent_client import AgentClient, AgentError
from .conversation import ConversationStore
from .events import map_foundry_event

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("orchestrator")

MAX_MESSAGE_CHARS = 4000
REQUIRED_ROLE = "Chat.User"
FRIENDLY = {429: "The assistant is busy. Try again in a minute."}


class Settings(BaseModel):
    tenant_id: str
    chat_api_audience: str
    agent_api_url: str
    environment: str = "azure"
    auth_disabled: bool = False

    @model_validator(mode="after")
    def _auth_only_off_locally(self):
        if self.auth_disabled and self.environment != "local":
            raise ValueError("AUTH_DISABLED is only allowed when ENVIRONMENT=local")
        return self

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(tenant_id=os.environ["TENANT_ID"], chat_api_audience=os.environ.get("CHAT_API_AUDIENCE", ""),
                   agent_api_url=os.environ["AGENT_API_URL"], environment=os.environ.get("ENVIRONMENT", "azure"),
                   auth_disabled=os.environ.get("AUTH_DISABLED") == "1")


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str

    @field_validator("message")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("message is empty")
        return v


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def create_app(settings: Settings, validator: EntraTokenValidator, agent: AgentClient,
               store: ConversationStore) -> FastAPI:
    app = FastAPI(title="aifpoc orchestrator", version="0.1.0")

    def current_user(authorization: str | None) -> tuple[str, str]:
        """Return (upn, raw token)."""
        if settings.auth_disabled:
            return "local-user", "local"
        try:
            token = bearer(authorization)
            claims = validator.validate(token)
        except InvalidToken:
            raise HTTPException(401, "invalid token", headers={"WWW-Authenticate": 'Bearer error="invalid_token"'})
        if REQUIRED_ROLE not in claims.get("roles", []):
            raise HTTPException(403, "not in the approved group")
        return claims.get("preferred_username") or claims.get("upn") or claims.get("oid", "unknown"), token

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.post("/api/chat")
    async def chat(req: ChatRequest, authorization: Annotated[str | None, Header()] = None):
        upn, token = current_user(authorization)
        if len(req.message) > MAX_MESSAGE_CHARS:
            raise HTTPException(413, f"message is longer than {MAX_MESSAGE_CHARS} characters")
        cid = req.conversation_id or str(uuid.uuid4())
        corr = str(uuid.uuid4())
        sent = store.history(cid) + [{"role": "user", "content": req.message}]
        log.info(json.dumps({"event": "chat", "user": upn, "conversation_id": cid, "correlation_id": corr}))

        async def events():
            yield _sse("meta", {"conversation_id": cid, "correlation_id": corr})
            text, sources, finished = [], [], False
            try:
                async for upstream in agent.stream(token, sent, corr):
                    for name, data in map_foundry_event(upstream):
                        if name == "text":
                            text.append(data["delta"])
                        elif name == "tool_calling" and data["source"] not in sources:
                            sources.append(data["source"])
                        elif name == "done":
                            data = {"sources": sources}
                            finished = True
                        elif name == "error":
                            yield _sse("error", data)
                            return
                        yield _sse(name, data)
            except AgentError as exc:
                yield _sse("error", {"message": FRIENDLY.get(exc.status, "The assistant could not answer."),
                                     "status": exc.status})
                return
            if not finished:
                yield _sse("error", {"message": "The answer stopped part-way. Try again.", "status": 502})
                return
            store.append(cid, "user", req.message)
            store.append(cid, "assistant", "".join(text))

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return app


def _build_from_env() -> FastAPI:
    s = Settings.from_env()
    return create_app(s, EntraTokenValidator(s.tenant_id, s.chat_api_audience), AgentClient(s.agent_api_url),
                      ConversationStore())


app = _build_from_env() if os.environ.get("AGENT_API_URL") else None
