"""Integration service behind APIM: read-only Azure platform operations, plus Jira,
Confluence and ServiceNow (reads, and changes the requester approves) when connectors are configured."""
import logging
import os
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, model_validator

from guardrails import Answer, CallContext, GuardrailTimeout, TTLCache, guarded
from shared.entra import EntraTokenValidator, InvalidToken, bearer

from .azure_clients import AzureReader, AzureSdkReader, FakeAzureReader
from .connectors import SaasConnectors

logging.basicConfig(level=logging.INFO, format="%(message)s")

# Allowed characters for values that end up inside a Resource Graph query.
SAFE_NAME = r"^[A-Za-z0-9._()\-/]{1,200}$"


def tool_error(status: int, message: str) -> JSONResponse:
    """An error the agent should explain to the user. Foundry aborts the whole answer when a tool
    returns 4xx/5xx, so these come back as 200 with ok=false; the real status stays in the body and
    the x-tool-error header (for logs). Auth failures are NOT sent through here: they stay 401/403."""
    return JSONResponse(status_code=200, headers={"x-tool-error": str(status)},
                        content={"ok": False, "error_status": status, "error": message, "data": []})


def _validation_message(exc: RequestValidationError) -> str:
    parts = []
    for e in exc.errors()[:5]:
        field = ".".join(str(x) for x in e.get("loc", [])[1:]) or "request"
        parts.append(f"{field}: {e.get('msg', 'invalid')}")
    return "Invalid input. " + "; ".join(parts)


class Settings(BaseModel):
    subscription_id: str
    tenant_id: str
    service_audience: str
    expected_caller_appid: str
    environment: str = "azure"
    auth_disabled: bool = False
    billing_account_id: str | None = None
    billing_profile_id: str | None = None

    @model_validator(mode="after")
    def _auth_only_off_locally(self):
        if self.auth_disabled and self.environment != "local":
            raise ValueError("AUTH_DISABLED is only allowed when ENVIRONMENT=local")
        return self

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(subscription_id=os.environ["SUBSCRIPTION_ID"], tenant_id=os.environ["TENANT_ID"],
                   service_audience=os.environ.get("SERVICE_AUDIENCE", ""),
                   expected_caller_appid=os.environ.get("EXPECTED_CALLER_APPID", ""),
                   environment=os.environ.get("ENVIRONMENT", "azure"),
                   auth_disabled=os.environ.get("AUTH_DISABLED") == "1",
                   billing_account_id=os.environ.get("BILLING_ACCOUNT_ID"),
                   billing_profile_id=os.environ.get("BILLING_PROFILE_ID"))


def create_app(settings: Settings, reader: AzureReader, validator: EntraTokenValidator,
               cache: TTLCache | None = None, saas: SaasConnectors | None = None,
               approvals: "PendingStore | None" = None) -> FastAPI:
    app = FastAPI(title="Cloud Lens tools service", version="0.2.0",
                  description="Azure platform reads, plus Jira, Confluence and ServiceNow. "
                              "Every response is a standard answer.")
    scope = f"subscription:{settings.subscription_id}"
    cache = cache or TTLCache()

    def require_apim_caller(authorization: Annotated[str | None, Header()] = None,
                            x_user_upn: Annotated[str | None, Header()] = None,
                            x_correlation_id: Annotated[str | None, Header()] = None) -> CallContext:
        corr = x_correlation_id or "none"
        if settings.auth_disabled:
            return CallContext(caller="local", user=x_user_upn, correlation_id=corr)
        try:
            claims = validator.validate(bearer(authorization))
        except InvalidToken:
            raise HTTPException(401, "invalid token", headers={"WWW-Authenticate": "Bearer error=\"invalid_token\""})
        caller = claims.get("azp") or claims.get("appid")
        if caller != settings.expected_caller_appid:
            raise HTTPException(403, "caller not allowed")
        return CallContext(caller=caller, user=x_user_upn, correlation_id=corr)

    Ctx = Annotated[CallContext, Depends(require_apim_caller)]

    @app.exception_handler(GuardrailTimeout)
    async def _timeout(_, exc):
        return tool_error(504, str(exc) or "The data source did not answer in time.")

    @app.exception_handler(RequestValidationError)
    async def _invalid(_, exc: RequestValidationError):
        return tool_error(422, _validation_message(exc))

    def op(name: str, ttl: int):
        return guarded("azure_platform", name, ttl_seconds=ttl, cache=cache)

    @op("list_resources", 300)
    async def _list_resources(ctx, type=None, resource_group=None):
        return await reader.resources(type, resource_group), "Azure Resource Graph", scope

    @op("resource_group_summary", 300)
    async def _rg_summary(ctx, name):
        return await reader.rg_summary(name), "Azure Resource Graph", scope

    @op("recent_changes", 120)
    async def _changes(ctx, days):
        return await reader.activity(days), "Azure Activity Log", scope

    @op("active_alerts", 60)
    async def _alerts(ctx):
        return await reader.alerts(), "Azure Monitor alerts", scope

    @op("resource_health", 60)
    async def _health(ctx, resource_id):
        return await reader.health(resource_id), "Azure Resource Health", scope

    @op("cost_by_service", 3600)
    async def _cost(ctx):
        return await reader.cost_by_service(), "Azure Cost Management", scope

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"status": "ok"}

    @app.get("/azure/resources", operation_id="list_resources", response_model=Answer,
             summary="List resources in the subscription, optionally by type or resource group.")
    async def list_resources(ctx: Ctx,
                             type: Annotated[str | None, Query(pattern=SAFE_NAME)] = None,
                             resource_group: Annotated[str | None, Query(pattern=SAFE_NAME)] = None):
        return await _list_resources(ctx, type=type, resource_group=resource_group)

    @app.get("/azure/resource-groups/{name}/summary", operation_id="resource_group_summary",
             response_model=Answer, summary="Count resources by type in one resource group.")
    async def resource_group_summary(ctx: Ctx, name: Annotated[str, Path(pattern=SAFE_NAME)]):
        return await _rg_summary(ctx, name=name)

    @app.get("/azure/changes", operation_id="recent_changes", response_model=Answer,
             summary="Activity log entries for the last 1 to 7 days.")
    async def recent_changes(ctx: Ctx, days: Annotated[int, Query(ge=1, le=7)] = 1):
        return await _changes(ctx, days=days)

    @app.get("/azure/alerts", operation_id="active_alerts", response_model=Answer,
             summary="Azure Monitor alerts that are currently fired.")
    async def active_alerts(ctx: Ctx):
        return await _alerts(ctx)

    @app.get("/azure/health", operation_id="resource_health", response_model=Answer,
             summary="Availability state of one resource, by full resource ID.")
    async def resource_health(ctx: Ctx, resource_id: Annotated[str, Query(pattern=SAFE_NAME)]):
        return await _health(ctx, resource_id=resource_id)

    @app.get("/azure/cost/by-service", operation_id="cost_by_service", response_model=Answer,
             summary="Month-to-date cost for the subscription, grouped by service.")
    async def cost_by_service(ctx: Ctx):
        return await _cost(ctx)

    if saas is not None:
        from .approvals import PendingStore
        from .saas_routes import register
        register(app, Ctx, saas, cache, approvals or PendingStore())

    return app


def _build_from_env() -> FastAPI:
    settings = Settings.from_env()
    reader: AzureReader = (FakeAzureReader() if os.environ.get("READER") == "fake"
                           else AzureSdkReader(settings.subscription_id, settings.billing_account_id,
                                               settings.billing_profile_id))
    validator = EntraTokenValidator(settings.tenant_id, settings.service_audience)
    saas = None
    if os.environ.get("KEY_VAULT_URL"):
        from .secrets import KeyVaultSecrets
        saas = SaasConnectors.from_secrets(KeyVaultSecrets(os.environ["KEY_VAULT_URL"]),
                                           writes_enabled=os.environ.get("WRITES_ENABLED", "false").lower() == "true")
    return create_app(settings, reader, validator, saas=saas)


app = _build_from_env() if os.environ.get("SUBSCRIPTION_ID") else None
