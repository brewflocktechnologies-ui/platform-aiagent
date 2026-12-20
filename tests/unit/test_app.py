import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tests.conftest import make_settings


def test_health_needs_nothing(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}


def test_not_ready_without_a_database(client: TestClient) -> None:
    response = client.get("/readyz")
    assert (response.status_code, response.json()["code"]) == (503, "NOT_READY")


def test_request_id_is_echoed_or_minted(client: TestClient) -> None:
    assert client.get("/healthz", headers={"X-Request-ID": "abc-123"}).headers["x-request-id"] == "abc-123"
    minted = client.get("/healthz", headers={"X-Request-ID": "bad id\twith spaces"}).headers["x-request-id"]
    assert len(minted) == 32


def test_errors_are_problems_and_carry_the_request_id(client: TestClient) -> None:
    response = client.get("/api/v1/nothing-here", headers={"X-Request-ID": "r1"})
    assert response.status_code == 404
    assert response.json() == {
        "type": "about:blank",
        "title": "Not found",
        "status": 404,
        "code": "NOT_FOUND",
        "request_id": "r1",
    }


def test_console_is_served_with_a_content_security_policy(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


SERVER = {
    "environment": "production",
    "auth_issuer": "https://auth.test/realms/t",
    "model_gateway_url": "http://model-gateway:4000",
    "model_gateway_key": "sk-test",
}


def test_environment_defaults_to_production_and_refuses_plain_http_issuer() -> None:
    with pytest.raises(ValidationError, match="https"):
        make_settings(environment="production", auth_issuer="http://auth.platform.localhost/realms/x")
    assert type(make_settings()).model_fields["environment"].default == "production"


@pytest.mark.parametrize("user", ["postgres", "platform_migrator"])
def test_an_administrator_database_login_is_refused(user: str) -> None:
    with pytest.raises(ValidationError, match="least-privilege"):
        make_settings(db_user=user)


def test_api_docs_are_off_outside_local(key: object) -> None:
    from agent_platform.api.app import create_app

    app = create_app(make_settings(**SERVER))
    assert app.docs_url is None and app.openapi_url is None


def test_the_mock_model_answers_nobody_outside_a_developers_machine() -> None:
    for missing in ("model_gateway_url", "model_gateway_key"):
        with pytest.raises(ValidationError, match="MODEL_GATEWAY_URL"):
            make_settings(**{name: value for name, value in SERVER.items() if name != missing})
    assert make_settings().model_gateway_url is None  # locally, and in tests, it may


def test_t21_only_the_model_gateway_is_given_a_provider_key() -> None:
    import re
    from pathlib import Path

    import yaml

    services = yaml.safe_load(Path("compose.yaml").read_text(encoding="utf-8"))["services"]
    provider = re.compile("GEMINI|GOOGLE|OPENAI|ANTHROPIC|MISTRAL|COHERE|AZURE|BEDROCK|GROQ")
    holders = {
        name
        for name, service in services.items()
        for variable in service.get("environment") or {}
        if provider.search(str(variable))
    }
    assert holders == {"model-gateway"}
    assert not any(service.get("env_file") for service in services.values())  # nothing is passed wholesale


def test_every_value_compose_gives_the_service_is_a_setting_it_reads() -> None:
    from pathlib import Path

    import yaml

    from agent_platform.settings import Settings

    given = yaml.safe_load(Path("compose.yaml").read_text(encoding="utf-8"))["services"]["agent-api"]
    known = {str(field.validation_alias or name).upper() for name, field in Settings.model_fields.items()}
    # a name the service does not read would be a limit somebody believes they set
    assert set(given["environment"]) <= known, set(given["environment"]) - known
