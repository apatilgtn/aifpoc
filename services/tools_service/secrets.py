"""Where connector settings and credentials come from.

In Azure every value (site URL, user, token) lives in Key Vault and is read with the
service's managed identity at call time, so adding or rotating a token needs no redeploy.
"""
import asyncio
import time
from typing import Protocol


class SecretSource(Protocol):
    async def get(self, name: str) -> str | None: ...


class DictSecrets:
    """Fixed values: tests and local runs."""

    def __init__(self, values: dict[str, str]):
        self._values = dict(values)

    async def get(self, name: str) -> str | None:
        return self._values.get(name) or None


class KeyVaultSecrets:
    """Key Vault via managed identity, cached for ttl seconds (missing values are cached too, briefly)."""

    def __init__(self, vault_url: str, credential=None, ttl: int = 300, missing_ttl: int = 30):
        from azure.identity import DefaultAzureCredential
        from azure.keyvault.secrets import SecretClient

        self._client = SecretClient(vault_url=vault_url, credential=credential or DefaultAzureCredential())
        self._ttl, self._missing_ttl = ttl, missing_ttl
        self._cache: dict[str, tuple[float, str | None]] = {}

    def _read(self, name: str) -> str | None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return self._client.get_secret(name).value or None
        except ResourceNotFoundError:
            return None

    async def get(self, name: str) -> str | None:
        hit = self._cache.get(name)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        value = await asyncio.to_thread(self._read, name)
        self._cache[name] = (time.monotonic() + (self._ttl if value else self._missing_ttl), value)
        return value
