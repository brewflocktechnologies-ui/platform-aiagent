import asyncio
import os

# As in the container: checkpoints are read with the strict deserialiser (ADR-0005)
os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from agent_platform.api.app import create_app
from agent_platform.api.auth import TokenVerifier
from agent_platform.settings import Settings
from agent_platform.spec import Route

ISSUER = "https://auth.test/realms/t"
AUDIENCE = "agent-test"

# Local values for the integration tests; the environment wins. Only what tests need: a provider or gateway
# key in .env never reaches a test, so tests always run on the mock model
for _line in Path(".env").read_text().splitlines() if Path(".env").exists() else []:
    if _line.startswith(("AGENT_DB_PASSWORD=", "TEST_")):
        os.environ.setdefault(*_line.split("=", 1))

# psycopg's async mode cannot use Windows' default event loop
LOOP: dict[str, Any] = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}


@pytest.fixture(scope="session")
def key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def token(key: rsa.RSAPrivateKey) -> Callable[..., str]:
    def make(signing_key: Any = None, algorithm: str = "RS256", **claims: Any) -> str:
        now = int(time.time())
        body = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": "user-1",
            "typ": "Bearer",
            "iat": now,
            "exp": now + 300,
        }
        body.update(claims)
        return jwt.encode({k: v for k, v in body.items() if v is not None}, signing_key or key, algorithm)

    return make


# The AgentSpec with task sorting switched on (it is off in agents/support.yaml)
ROUTING = {
    "simple": Route(profile="economy", when="A greeting, thanks, small talk, or a one-sentence question."),
    "standard": Route(profile="balanced", when="Everything else, and anything you are unsure about."),
}


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "local",
        "db_host": "127.0.0.1",
        "db_port": 1,
        "AGENT_DB_PASSWORD": "unused",
        "auth_issuer": ISSUER,
        "auth_jwks_url": "https://auth.test/certs",
        "auth_audience": AUDIENCE,
        "ui_dir": "ui",
        "log_level": "WARNING",
        "run_workers": False,
    }
    return Settings(**(values | overrides))


def make_client(settings: Settings, key: rsa.RSAPrivateKey) -> TestClient:
    keys = SimpleNamespace(get_signing_key_from_jwt=lambda _token: SimpleNamespace(key=key.public_key()))
    return TestClient(create_app(settings, TokenVerifier(settings, keys)), backend_options=LOOP)


@pytest.fixture(scope="session")
def client(key: rsa.RSAPrivateKey) -> Iterator[TestClient]:
    """The API with no database behind it: enough for everything that is decided before the database."""
    with make_client(make_settings(), key) as c:
        yield c
