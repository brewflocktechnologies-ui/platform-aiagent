"""Settings come from the environment only. A missing or unsafe value stops the process at start."""

from decimal import Decimal
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Unset means production: the relaxed local rules need an explicit ENVIRONMENT=local
    environment: Literal["local", "stage", "qa", "uat", "production"] = "production"
    log_level: str = "INFO"

    db_host: str
    db_port: int = 5432
    db_name: str = "platform"
    db_user: str = "agent_app"
    db_password: SecretStr = Field(validation_alias="AGENT_DB_PASSWORD")
    db_pool_max: int = 10

    auth_issuer: str
    auth_jwks_url: str
    auth_audience: str

    ui_dir: str = "ui"
    dashboard_dir: str = "aidashboard"

    # The agent this release ships with. It answers every conversation that names no agent of the tenant's
    agent_spec: str = "agents/support.yaml"
    # The most a tenant's own agent may let one run cost, in US dollars, whatever its definition asks
    agent_max_run_cost: Decimal = Decimal(5)
    # Off only where there is no database behind the API (unit tests)
    run_workers: bool = True
    # The stop for the whole release: false, no new message is taken and no run is claimed or continued.
    # What was queued or executing stays as it is recorded and goes on when this is true again
    runs_enabled: bool = True
    run_lease_seconds: float = 30
    max_active_runs: int = 8
    tenant_run_cap: int = 20
    # The MCP servers of this release, and whether one outside this machine and network may be among them
    mcp_servers: str = "agents/mcp.yaml"
    mcp_allow_external: bool = False
    # Messages a person, and all people of a tenant together, may send in a minute
    rate_user_per_minute: int = 20
    rate_tenant_per_minute: int = 300
    stream_seconds: float = 300

    # Hard limits in US dollars per UTC day (ADR-0013). Per-tenant overrides arrive with the admin API
    prices: str = "agents/prices.yaml"
    # The model gateway. Unset: the mock model answers (tests, and a machine with no provider key)
    model_gateway_url: str | None = None
    model_gateway_key: SecretStr | None = None
    # The knowledge appliance (ADR-0008). Without a URL the agent has no knowledge tool
    ragflow_url: str | None = None
    ragflow_api_key: SecretStr | None = None
    models: str = "agents/models.yaml"
    # Tenants may give their own provider keys (ADR-0024). The gateway must then have its database:
    # compose.byok.yaml sets both
    model_credentials: bool = False
    # Which knowledge base answers a search (ADR-0025)
    knowledge_provider: Literal["ragflow", "r2r"] = "ragflow"
    r2r_url: str | None = None
    r2r_api_key: SecretStr | None = None
    # R2R scores on another scale than RAGFlow: its own evidence floor, in place of every agent's
    r2r_score_floor: float | None = Field(default=None, ge=0, le=1)

    @field_validator("r2r_score_floor", mode="before")
    @classmethod
    def _unset(cls, given: object) -> object:
        return None if given == "" else given  # Compose passes an unset value as an empty one

    # Tracing to Langfuse, local or cloud. Unset: nothing is sent. Message text only when trace_content
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str | None = None
    trace_content: bool = False
    # The platform's collector (ADR-0002), for example http://alloy:4318/v1/traces. It receives the spans
    # Langfuse makes, so without Langfuse's keys it receives nothing
    otlp_traces_endpoint: str | None = None
    # Where Prometheus scrapes this instance. 0: nothing is served
    metrics_port: int = 0
    user_daily_budget: Decimal = Decimal(5)
    tenant_daily_budget: Decimal = Decimal(50)

    @model_validator(mode="after")
    def _safe(self) -> Self:
        if self.db_user in ("postgres", "platform_migrator"):
            raise ValueError("DB_USER must be the least-privilege login agent_app, never an administrator")
        if not self.db_password.get_secret_value():
            raise ValueError("AGENT_DB_PASSWORD is empty")
        # The keys may be fetched over the internal network; the issuer people sign in at must be https
        if self.environment != "local" and not self.auth_issuer.startswith("https://"):
            raise ValueError("AUTH_ISSUER must be https outside ENVIRONMENT=local")
        # Without a gateway the mock model answers: right for tests and a developer's machine, and never
        # for people. A server that lost the setting must not start and answer "Mock answer to: ..."
        if self.environment != "local" and not (self.model_gateway_url and self.model_gateway_key):
            raise ValueError("MODEL_GATEWAY_URL and MODEL_GATEWAY_KEY are required outside ENVIRONMENT=local")
        return self
