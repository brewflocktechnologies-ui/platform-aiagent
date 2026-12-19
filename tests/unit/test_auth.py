"""Threat T1: a forged, expired or misdirected token is never accepted."""

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Callable
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient


def get_me(client: TestClient, token: str | None, scheme: str = "Bearer") -> Any:
    return client.get("/api/v1/me", headers={"Authorization": f"{scheme} {token}"} if token else {})


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def handmade(header: dict[str, Any], sign: Callable[[bytes], bytes]) -> str:
    now = int(time.time())
    claims = {
        "iss": "https://auth.test/realms/t",
        "aud": "agent-test",
        "sub": "user-1",
        "typ": "Bearer",
        "iat": now,
        "exp": now + 300,
    }
    signed = f"{b64(json.dumps(header).encode())}.{b64(json.dumps(claims).encode())}"
    return f"{signed}.{b64(sign(signed.encode()))}"


def test_valid_token_is_accepted(client: TestClient, token: Callable[..., str]) -> None:
    response = get_me(client, token(realm_access={"roles": ["platform-admin"]}))
    assert response.status_code == 200
    assert response.json() == {"subject": "user-1", "platform_admin": True}
    assert get_me(client, token()).json()["platform_admin"] is False


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "another-api"},
        {"iss": "https://evil.test/realms/t"},
        {"exp": int(time.time()) - 120},
        {"typ": "ID"},
        {"typ": "Refresh"},
        {"sub": None},
        {"exp": None},
    ],
    ids=["wrong audience", "wrong issuer", "expired", "id token", "refresh token", "no subject", "no expiry"],
)
def test_wrong_claims_are_refused(
    client: TestClient, token: Callable[..., str], claims: dict[str, Any]
) -> None:
    response = get_me(client, token(**claims))
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"
    assert response.headers["content-type"] == "application/problem+json"


def test_token_signed_by_another_key_is_refused(client: TestClient, token: Callable[..., str]) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert get_me(client, token(signing_key=other)).status_code == 401


def test_unsigned_token_is_refused(client: TestClient) -> None:
    assert get_me(client, handmade({"alg": "none", "typ": "JWT"}, lambda _: b"")).status_code == 401


def test_hmac_token_signed_with_the_public_key_is_refused(client: TestClient, key: rsa.RSAPrivateKey) -> None:
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    forged = handmade(
        {"alg": "HS256", "typ": "JWT"}, lambda m: hmac.new(public_pem, m, hashlib.sha256).digest()
    )
    assert get_me(client, forged).status_code == 401


@pytest.mark.parametrize("header", [None, "garbage", "a.b.c", ""])
def test_missing_or_malformed_token_is_refused(client: TestClient, header: str | None) -> None:
    assert get_me(client, header).status_code == 401


def test_basic_scheme_is_refused(client: TestClient, token: Callable[..., str]) -> None:
    assert get_me(client, token(), scheme="Basic").status_code == 401


def test_tenant_header_must_be_a_uuid(client: TestClient, token: Callable[..., str]) -> None:
    auth = {"Authorization": f"Bearer {token()}"}
    for headers in (auth, auth | {"X-Tenant-ID": "not-a-uuid"}):
        response = client.get("/api/v1/conversations", headers=headers)
        assert (response.status_code, response.json()["code"]) == (400, "TENANT_REQUIRED")


def test_tenant_endpoints_need_a_token(client: TestClient) -> None:
    response = client.get(
        "/api/v1/conversations", headers={"X-Tenant-ID": "00000000-0000-4000-8000-000000000001"}
    )
    assert response.status_code == 401
