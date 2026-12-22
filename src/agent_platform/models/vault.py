"""Tenants' own provider keys, kept by the model gateway (ADR-0024). A key is sent to the gateway once and
never read back: the gateway stores it encrypted and answers with it for the models registered here, one per
model of the provider, under a name only that tenant's runs ask for. Nothing of a key is logged or raised.
"""

from typing import Any
from uuid import UUID

import httpx

PREFIX = "tenant"


def name(tenant_id: UUID, model: str) -> str:
    """What the gateway calls a tenant's own copy of a model. The tenant is ours, never a request's."""
    return f"{PREFIX}-{tenant_id}-{model}"


class VaultUnavailable(Exception):
    """The gateway did not keep or remove the key."""


class Vault:
    def __init__(
        self, url: str, key: str, models: dict[str, str], transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        """`models`: model -> provider, as `agents/models.yaml` lists them."""
        self._models = models
        self._http = httpx.AsyncClient(
            base_url=url,
            headers={"Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(20, connect=3),
            transport=transport,
        )

    @property
    def providers(self) -> set[str]:
        return set(self._models.values())

    @property
    def offered(self) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for model, provider in sorted(self._models.items()):
            found.setdefault(provider, []).append(model)
        return found

    async def close(self) -> None:
        await self._http.aclose()

    async def _post(self, path: str, body: dict[str, Any]) -> int:
        try:
            return (await self._http.post(path, json=body)).status_code
        except httpx.HTTPError as error:
            # The name of the error only: its text may quote the request
            raise VaultUnavailable(type(error).__name__) from None

    async def held(self, tenant_id: UUID) -> dict[str, list[str]]:
        """Provider -> the models the gateway has this tenant's key for. A provider whose list is shorter
        than the release's has a model added since the key was given; one with a list and no record of
        ours is a removal the gateway did not finish. Names only: the gateway does not give a key back."""
        try:
            answer = await self._http.get("/model/info")
        except httpx.HTTPError as error:
            raise VaultUnavailable(type(error).__name__) from None
        if answer.status_code != 200:
            raise VaultUnavailable(f"status {answer.status_code}")
        try:
            there = {str(m.get("model_name")) for m in answer.json().get("data", [])}
        except ValueError, AttributeError:
            raise VaultUnavailable("not an answer of the gateway") from None
        found: dict[str, list[str]] = {}
        for model, provider in sorted(self._models.items()):
            if name(tenant_id, model) in there:
                found.setdefault(provider, []).append(model)
        return found

    async def forget(self, tenant_id: UUID, provider: str) -> None:
        for model, of in sorted(self._models.items()):
            if of == provider:
                status = await self._post("/model/delete", {"id": name(tenant_id, model)})
                if status not in (200, 400, 404):  # 400: the gateway has none of that name
                    raise VaultUnavailable(f"status {status}")

    async def keep(self, tenant_id: UUID, provider: str, secret: str) -> None:
        """The tenant's key for every model of the provider, replacing the one before in place: at no
        moment is a model without a key, so runs under way are answered by the old key or the new one.
        After a failure some models may have the new key and some the old one: the caller says so, records
        nothing, and the same request again finishes it."""
        for model, of in sorted(self._models.items()):
            if of != provider:
                continue
            mine = name(tenant_id, model)
            body = {
                "model_name": mine,
                "litellm_params": {"model": f"{provider}/{model}", "api_key": secret},
                "model_info": {"id": mine},
            }
            status = await self._post("/model/update", body)
            if status == 400:  # the gateway has none of that name yet
                status = await self._post("/model/new", body)
                if status == 500:  # the same request from somebody else got there first
                    status = await self._post("/model/update", body)
            if status != 200:
                raise VaultUnavailable(f"status {status}")
