"""Orchestrator: checks the user, forwards the question to the APIM agent API, streams the answer."""
import json
import logging
import os
import uuid
from typing import Annotated

import httpx
from fastapi import FastAPI, Header, HTTPException, Path
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, field_validator, model_validator

from shared.entra import EntraTokenValidator, InvalidToken, bearer

from .agent_client import AgentClient, AgentError
from .conversation import ConversationStore
from .events import UUID, approval_ids_in_text, map_foundry_event

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("orchestrator")

MAX_MESSAGE_CHARS = 4000
REQUIRED_ROLE = "Chat.User"
FRIENDLY = {429: "The assistant is busy. Try again in a minute."}


class Settings(BaseModel):
    tenant_id: str
    chat_api_audience: str
    agent_api_url: str
    approvals_api_url: str = ""   # default: the APIM approvals API next to the agent API
    environment: str = "azure"
    auth_disabled: bool = False

    @model_validator(mode="after")
    def _auth_only_off_locally(self):
        if self.auth_disabled and self.environment != "local":
            raise ValueError("AUTH_DISABLED is only allowed when ENVIRONMENT=local")
        if not self.approvals_api_url:
            self.approvals_api_url = self.agent_api_url.split("/agent/")[0].rstrip("/") + "/approvals"
        return self

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(tenant_id=os.environ["TENANT_ID"], chat_api_audience=os.environ.get("CHAT_API_AUDIENCE", ""),
                   agent_api_url=os.environ["AGENT_API_URL"],
                   approvals_api_url=os.environ.get("APPROVALS_API_URL", ""), environment=os.environ.get("ENVIRONMENT", "azure"),
                   auth_disabled=os.environ.get("AUTH_DISABLED") == "1")


class ApprovalAction(BaseModel):
    conversation_id: str | None = None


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

    def current_user(authorization: str | None) -> tuple[str, str, str]:
        """Return (upn, owner key "tenant:object id", raw token)."""
        if settings.auth_disabled:
            return "local-user", "local", "local"
        try:
            token = bearer(authorization)
            claims = validator.validate(token)
        except InvalidToken:
            raise HTTPException(401, "invalid token", headers={"WWW-Authenticate": 'Bearer error="invalid_token"'})
        if REQUIRED_ROLE not in claims.get("roles", []):
            raise HTTPException(403, "not in the approved group")
        if not claims.get("oid"):
            raise HTTPException(401, "token has no user object id")
        upn = claims.get("preferred_username") or claims.get("upn") or claims["oid"]
        return upn, f"{claims.get('tid', '')}:{claims['oid']}", token

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.post("/api/chat")
    async def chat(req: ChatRequest, authorization: Annotated[str | None, Header()] = None):
        upn, owner, token = current_user(authorization)
        if len(req.message) > MAX_MESSAGE_CHARS:
            raise HTTPException(413, f"message is longer than {MAX_MESSAGE_CHARS} characters")
        cid = req.conversation_id
        if cid and store.owner(cid) is None:
            cid = None  # unknown or expired: start a new conversation with a server-issued id
        cid = cid or str(uuid.uuid4())
        try:
            history = store.history(cid, owner)
        except PermissionError:
            # Someone else's conversation: 404 without saying whose it is.
            raise HTTPException(404, "conversation not found")
        corr = str(uuid.uuid4())
        sent = history + [{"role": "user", "content": req.message}]
        log.info(json.dumps({"event": "chat", "user": upn, "conversation_id": cid, "correlation_id": corr}))

        async def events():
            yield _sse("meta", {"conversation_id": cid, "correlation_id": corr})
            text, sources, finished, approvals = [], [], False, []
            try:
                async for upstream in agent.stream(token, sent, corr):
                    for name, data in map_foundry_event(upstream):
                        if name == "text":
                            text.append(data["delta"])
                        elif name == "tool_calling" and data["source"] not in sources:
                            sources.append(data["source"])
                        elif name == "approval":
                            if data["approval_id"] in approvals:
                                continue
                            approvals.append(data["approval_id"])
                        elif name == "done":
                            for aid in approval_ids_in_text("".join(text)):
                                if aid not in approvals:
                                    approvals.append(aid)
                                    yield _sse("approval", {"approval_id": aid})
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
            store.append(cid, owner, "user", req.message)
            store.append(cid, owner, "assistant", "".join(text))

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ---- Approvals (R2): the user's own token goes to the APIM approvals API, which requires the
    # writer role and tells the tools service who approved. The agent is not involved. ----
    ApprovalId = Annotated[str, Path(pattern=f"^{UUID}$")]

    async def forward(method: str, path: str, token: str) -> httpx.Response:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10)) as client:
                return await client.request(method, f"{settings.approvals_api_url}{path}",
                                            headers={"Authorization": f"Bearer {token}",
                                                     "x-correlation-id": str(uuid.uuid4())})
        except httpx.HTTPError:
            raise HTTPException(502, "The approvals service could not be reached.")

    def passthrough(resp: httpx.Response) -> JSONResponse:
        try:
            body = resp.json()
        except ValueError:
            body = {"detail": resp.text[:300]}
        return JSONResponse(status_code=resp.status_code, content=body)

    @app.get("/api/approvals/{approval_id}")
    async def get_approval(approval_id: ApprovalId, authorization: Annotated[str | None, Header()] = None):
        _, _, token = current_user(authorization)
        return passthrough(await forward("GET", f"/{approval_id}", token))

    @app.post("/api/approvals/{approval_id}/{action}")
    async def act_on_approval(approval_id: ApprovalId, action: Annotated[str, Path(pattern="^(approve|cancel)$")],
                              req: ApprovalAction, authorization: Annotated[str | None, Header()] = None):
        upn, owner, token = current_user(authorization)
        resp = await forward("POST", f"/{approval_id}/{action}", token)
        log.info(json.dumps({"event": f"approval_{action}", "user": upn, "approval_id": approval_id,
                             "status": resp.status_code}))
        out = passthrough(resp)
        if resp.status_code == 200 and req.conversation_id and store.owner(req.conversation_id) == owner:
            # Tell the agent on the next turn what happened, since it did not see the button press.
            b = resp.json()
            rows = (b.get("answer") or {}).get("data") or []
            ref = ", ".join(str(r.get("key") or r.get("number") or r.get("id") or "") for r in rows if isinstance(r, dict))
            note = (f"[Cloud Lens] The user {'approved' if action == 'approve' else 'cancelled'} the pending change "
                    f"({b.get('action', 'change')} in {b.get('system', 'the system')}, {b.get('target', '')}). "
                    f"Result: {b.get('status')}{(' - ' + ref) if ref.strip(', ') else ''}.")
            store.append(req.conversation_id, owner, "assistant", note)
        return out

    return app


def _build_from_env() -> FastAPI:
    s = Settings.from_env()
    return create_app(s, EntraTokenValidator(s.tenant_id, s.chat_api_audience), AgentClient(s.agent_api_url),
                      ConversationStore())


app = _build_from_env() if os.environ.get("AGENT_API_URL") else None
