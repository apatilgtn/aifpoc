"""Shared HTTP plumbing: basic auth from secrets, timeouts, and safe error mapping."""
import httpx

from ..secrets import SecretSource

TIMEOUT = httpx.Timeout(15.0, connect=5.0)


class NotConfigured(Exception):
    """A connector's URL or credentials are not in Key Vault yet."""
    uncertain = False  # nothing was sent


class WritesDisabled(Exception):
    uncertain = False


class UpstreamError(Exception):
    """Upstream refused or failed. status is what the tools service returns."""
    uncertain = False  # the system answered, so we know the change was not made

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class UncertainWrite(UpstreamError):
    """A change was sent but no answer came back: it may or may not have been made."""
    uncertain = True


# Failures where the request never reached the system, so a change cannot have been made.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.UnsupportedProtocol)


def _upstream_message(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return ""
    if isinstance(body, dict):
        msgs = body.get("errorMessages") or []
        errs = body.get("errors")
        if isinstance(errs, dict):
            msgs += [f"{k}: {v}" for k, v in errs.items()]
        elif isinstance(errs, list):
            msgs += [str(e.get("title") or e.get("message") or e) for e in errs if e]
        err = body.get("error")
        if isinstance(err, dict):
            msgs.append(str(err.get("message") or err.get("detail") or ""))
        if body.get("message"):
            msgs.append(str(body["message"]))
        return "; ".join(m for m in msgs if m)[:500]
    return ""


def raise_for_upstream(resp: httpx.Response, system: str) -> None:
    if resp.status_code < 400:
        return
    if resp.status_code in (401, 403):
        # Never echo the body: it can contain the credential or account detail.
        raise UpstreamError(502, f"{system} rejected the service credentials (HTTP {resp.status_code}).")
    if resp.status_code == 404:
        raise UpstreamError(404, _upstream_message(resp) or f"Not found in {system}.")
    if resp.status_code == 429:
        raise UpstreamError(429, f"{system} is rate limiting requests. Try again shortly.")
    if 400 <= resp.status_code < 500:
        raise UpstreamError(400, _upstream_message(resp) or f"{system} refused the request (HTTP {resp.status_code}).")
    raise UpstreamError(502, f"{system} failed (HTTP {resp.status_code}).")


class BasicAuthClient:
    """Builds an httpx client per call from secrets (picked up without a restart)."""

    system = "upstream"
    url_secret = user_secret = password_secret = ""

    def __init__(self, secrets: SecretSource):
        self._secrets = secrets

    async def _config(self) -> tuple[str, str, str]:
        url = await self._secrets.get(self.url_secret)
        user = await self._secrets.get(self.user_secret)
        pw = await self._secrets.get(self.password_secret)
        if not (url and user and pw):
            raise NotConfigured(f"{self.system} is not configured yet: add {self.url_secret}, "
                                f"{self.user_secret} and {self.password_secret} to Key Vault.")
        return url.rstrip("/"), user, pw

    async def base_url(self) -> str:
        return (await self._config())[0]

    async def request(self, method: str, path: str, **kw) -> httpx.Response:
        base, user, pw = await self._config()
        async with httpx.AsyncClient(base_url=base, auth=(user, pw), timeout=TIMEOUT,
                                     headers={"Accept": "application/json"}) as client:
            try:
                resp = await client.request(method, path, **kw)
            except httpx.HTTPError as exc:
                if method.upper() != "GET" and not isinstance(exc, _NOT_SENT):
                    raise UncertainWrite(504, f"{self.system} did not answer after the change was sent "
                                              f"({type(exc).__name__}). It may or may not have been made.") from exc
                raise UpstreamError(502, f"Could not reach {self.system}: {type(exc).__name__}.") from exc
        raise_for_upstream(resp, self.system)
        return resp
