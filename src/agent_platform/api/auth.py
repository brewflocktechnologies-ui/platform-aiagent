"""Who is calling. A Keycloak access token says who the person is; it never says which tenant.

The tenant is chosen with `X-Tenant-ID`, as everywhere on the platform, and that choice is only a request:
the database decides whether the person is an active member (`agent.enter_tenant`, see persistence.db).
"""

import asyncio
from dataclasses import dataclass
from typing import Annotated, Any, Protocol
from uuid import UUID

import jwt
from fastapi import Depends, Header, Request

from agent_platform.api.errors import ApiError
from agent_platform.settings import Settings

_UNAUTHENTICATED = ApiError(401, "UNAUTHENTICATED", "A valid access token is required")


class KeySource(Protocol):
    def get_signing_key_from_jwt(self, token: str) -> Any: ...


@dataclass(frozen=True)
class Identity:
    issuer: str
    subject: str
    platform_admin: bool


@dataclass(frozen=True)
class Caller:
    identity: Identity
    tenant_id: UUID


class TokenVerifier:
    def __init__(self, settings: Settings, keys: KeySource | None = None) -> None:
        self._issuer, self._audience = settings.auth_issuer, settings.auth_audience
        # Keys are cached by `kid`; an unknown `kid` triggers one refetch (rotation)
        self._keys = keys or jwt.PyJWKClient(settings.auth_jwks_url, cache_keys=True, timeout=5)

    def verify(self, token: str) -> Identity:
        try:
            key = self._keys.get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],  # fixed: never taken from the token
                issuer=self._issuer,
                audience=self._audience,
                leeway=30,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError:
            raise _UNAUTHENTICATED from None
        # Keycloak marks access tokens `typ: Bearer`; an ID or refresh token is not a credential here
        if claims.get("typ") != "Bearer":
            raise _UNAUTHENTICATED
        roles = (claims.get("realm_access") or {}).get("roles") or []
        return Identity(claims["iss"], claims["sub"], "platform-admin" in roles)


async def identity(request: Request, authorization: Annotated[str | None, Header()] = None) -> Identity:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise _UNAUTHENTICATED
    verifier: TokenVerifier = request.app.state.verifier
    # The key lookup may fetch over HTTP
    return await asyncio.to_thread(verifier.verify, token)


async def caller(
    who: Annotated[Identity, Depends(identity)],
    x_tenant_id: Annotated[str | None, Header()] = None,
) -> Caller:
    try:
        return Caller(who, UUID(x_tenant_id or ""))
    except ValueError:
        raise ApiError(400, "TENANT_REQUIRED", "X-Tenant-ID must name a tenant") from None
