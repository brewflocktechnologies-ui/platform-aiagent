import asyncio
import re
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

from fastapi import FastAPI, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from agent_platform import mcp_adapter
from agent_platform.api import errors, routes
from agent_platform.api.auth import TokenVerifier
from agent_platform.cost import load_prices
from agent_platform.knowledge import Knowledge
from agent_platform.knowledge.providers import connect
from agent_platform.models.catalogue import capabilities, chains, offered, own, providers
from agent_platform.models.router import Router
from agent_platform.models.vault import Vault
from agent_platform.observability import metrics, tracing
from agent_platform.observability.logging import bind_request, configure, log
from agent_platform.persistence import checkpoints
from agent_platform.persistence.db import create_pool
from agent_platform.persistence.notify import Listener
from agent_platform.runtime import remember, retrieval
from agent_platform.runtime.agent import Agent
from agent_platform.runtime.lifecycle import Runs
from agent_platform.runtime.validate import Offer, describe
from agent_platform.settings import Settings
from agent_platform.spec import Retrieval, load_spec
from agent_platform.tools.registry import NATIVE, Tool

_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    # Ask before using a copy: the pages carry no version in their names, and an old one outlived a release
    "Cache-Control": "no-cache",
}


def _per_run() -> dict[str, Tool]:
    """The tools made anew for each run, here only to be described: these are never called."""
    nobody = UUID(int=0)
    made = [
        retrieval.search_tool(cast("Knowledge", None), (), Retrieval()),
        remember.write_tool(nobody, nobody),
    ]
    return {tool.name: tool for tool in made}


def create_app(settings: Settings | None = None, verifier: TokenVerifier | None = None) -> FastAPI:
    settings = settings or Settings()  # type: ignore[call-arg]  # values come from the environment
    configure(settings.log_level)
    secret = settings.langfuse_secret_key
    tracing.configure(
        settings.langfuse_public_key,
        secret.get_secret_value() if secret else None,
        settings.langfuse_host,
        settings.trace_content,
        settings.environment,
        settings.otlp_traces_endpoint,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # The pool opens without waiting, so the process starts while the database is away: /readyz says so
        metrics.serve(settings.metrics_port)
        pool = create_pool(settings)
        await pool.open(wait=False)
        app.state.pool = pool
        app.state.settings = settings
        app.state.builtin = spec = load_spec(settings.agent_spec)
        app.state.started = datetime.now(UTC)
        app.state.verifier = verifier or TokenVerifier(settings)
        saved = checkpoints.create_pool(settings, settings.max_active_runs)
        await saved.open(wait=False)
        # Every profile of the release, not only the shipped agent's: a tenant's own agent may use any
        keyed = own(settings)
        # With a gateway the router knows whose each model is: a tenant that recorded its own key is then
        # never answered with the platform's, whether tenant keys are switched on or not (G06-07)
        router = Router(
            chains(settings, spec.profiles | offered(settings)),
            own=keyed,
            providers=providers(settings) if settings.model_gateway_url else {},
        )
        # Tenants' own provider keys go to the gateway and nowhere else (ADR-0024)
        gateway_key = settings.model_gateway_key
        app.state.vault = vault = (
            Vault(str(settings.model_gateway_url), gateway_key.get_secret_value(), providers(settings))
            if keyed and gateway_key
            else None
        )
        log.info("models", **{name: [m for m, _ in chain] for name, chain in router.profiles.items()})
        lease = settings.run_lease_seconds
        budgets = {"USER": settings.user_daily_budget, "TENANT": settings.tenant_daily_budget}
        knowledge = connect(settings)
        log.info("knowledge", provider=settings.knowledge_provider, configured=knowledge is not None)
        app.state.knowledge = knowledge is not None
        remote = await mcp_adapter.discover(
            mcp_adapter.load(settings.mcp_servers), settings.mcp_allow_external
        )
        log.info("mcp", tools=sorted(remote))
        tools = NATIVE | remote
        prices = load_prices(settings.prices)
        agent = Agent(pool, saved, spec, router, tools, prices, budgets, knowledge)
        # What a tenant's own agent may be made of (ADR-0020)
        app.state.offer = Offer(
            tools={name: describe(tool) for name, tool in (tools | _per_run()).items()},
            profiles={name: [model for model, _ in chain] for name, chain in router.profiles.items()},
            prices=prices,
            max_run_cost=settings.agent_max_run_cost,
            providers=providers(settings) if settings.model_gateway_url else {},
            capabilities=capabilities(settings),
        )
        app.state.agent = agent
        app.state.runs = Runs(
            pool,
            f"{socket.gethostname()}-{uuid4().hex[:8]}",
            agent,
            lease=lease,
            heartbeat=lease / 3,
            max_active=settings.max_active_runs,
            idle_hours=spec.memory.idle_close_hours,
            remember=spec.memory.episodes,
            enabled=settings.runs_enabled,
        )
        app.state.listener = Listener(settings)
        listening = asyncio.create_task(app.state.listener.run()) if settings.run_workers else None
        if settings.run_workers:
            app.state.runs.start_sweeping()
        log.info("started", environment=settings.environment, spec=spec.pinned)
        yield
        # Leases are given back first, so another instance takes the runs over at once
        await app.state.runs.shutdown()
        if listening:
            listening.cancel()
        await saved.close()
        if knowledge:
            await knowledge.close()
        if vault:
            await vault.close()
        tracing.shutdown()
        metrics.stop()
        await pool.close()

    # The contract is public in local only; elsewhere it is read from the repository
    docs = "/api/docs" if settings.environment == "local" else None
    app = FastAPI(
        title="Agent API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=docs,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs else None,
    )

    @app.middleware("http")
    async def _request(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        given = request.headers.get("x-request-id", "")
        request_id = given if _REQUEST_ID.fullmatch(given) else uuid4().hex
        request.state.request_id = request_id
        bind_request(request_id)
        began = time.monotonic()
        response = await call_next(request)
        # The route as it is declared, so that an id in a path never becomes a label; the event stream is
        # open for as long as a person looks at a conversation and is left out
        route = getattr(request.scope.get("route"), "path", None)
        if route and not route.endswith("/events"):
            metrics.REQUEST_SECONDS.labels(
                method=request.method, route=route, status=str(response.status_code)
            ).observe(time.monotonic() - began)
        response.headers["X-Request-ID"] = request_id
        for name, value in _HEADERS.items():
            response.headers.setdefault(name, value)
        if request.url.path not in ("/healthz", "/readyz"):
            log.info("request", method=request.method, path=request.url.path, status=response.status_code)
        return response

    errors.install(app)
    app.include_router(routes.health)
    app.include_router(routes.api)
    # The dashboard and the console: static files only. Last, so they never shadow a route above
    if Path(settings.dashboard_dir).is_dir():
        app.add_route("/dashboard", lambda _: RedirectResponse("dashboard/"))
        app.mount("/dashboard", StaticFiles(directory=settings.dashboard_dir, html=True), name="dashboard")
    if Path(settings.ui_dir).is_dir():
        app.mount("/", StaticFiles(directory=settings.ui_dir, html=True), name="console")
    return app
