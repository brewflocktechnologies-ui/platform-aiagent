"""Tools of MCP servers, as tools of our own registry (ADR-0009). The graph cannot tell them from native
tools: the same policy, limits, fencing and timeout apply.

What this module adds, because the protocol does not:
- servers come from a file of the release (`agents/mcp.yaml`), never from a tenant, a person or a model;
- a tool is offered only if it is listed there with the hash of its name, description and input schema.
  A server that changes any of them loses the tool until the new hash is reviewed into the file (T13);
- a tool's name carries its server's (`mcp_<server>_<tool>`), so one server cannot stand in for another;
- a server is given its own credential from the environment and nothing of the caller's: no function here
  takes a token (T14);
- an address is checked before anything connects to it (T15).

Only tools that read are supported: an MCP tool has no approval mode and no transaction of ours.
"""

import hashlib
import ipaddress
import json
import os
import socket
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx2
import jsonschema
import yaml
from mcp import Client, StdioServerParameters
from pydantic import BaseModel, ConfigDict, Field

from agent_platform.observability.logging import log
from agent_platform.tools.registry import Tool

DESCRIPTION_CHARS, RESULT_CHARS = 500, 4000


class Pinned(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    # Ours, shown to the model instead of the server's
    description: str | None = Field(default=None, max_length=DESCRIPTION_CHARS)


class Server(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    transport: Literal["stdio", "http"]
    command: list[str] = []
    url: str | None = None
    # The name of the environment variable that holds this server's own key
    credential_env: str | None = None
    tools: dict[str, Pinned]


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    servers: dict[str, Server] = {}


def load(path: str | Path) -> Config:
    return Config.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {})


def tool_hash(name: str, description: str | None, schema: dict[str, Any]) -> str:
    """Everything of a tool the model is shown or that decides what it accepts."""
    return hashlib.sha256(json.dumps([name, description or "", schema], sort_keys=True).encode()).hexdigest()


class Refused(ValueError):
    """An address this service will not connect to."""


def _private(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast


def check_url(url: str, allow_external: bool, resolve: Callable[[str], list[str]] | None = None) -> None:
    """Local servers (this machine, or a service of our own Compose network, a name without a dot) may be
    plain HTTP. Anything else needs `MCP_ALLOW_EXTERNAL`, HTTPS, and a name that resolves to public
    addresses only: never an address literal, never a private or link-local range."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
        raise Refused("not an http(s) address")
    if host == "localhost" or ("." not in host and ":" not in host and not host.isdigit()):
        return
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if literal.is_loopback:
            return
        raise Refused("an address literal")
    if not allow_external:
        raise Refused("external servers are not allowed")
    if parts.scheme != "https":
        raise Refused("an external server needs https")
    resolve = resolve or (lambda name: [str(info[4][0]) for info in socket.getaddrinfo(name, None)])
    addresses = resolve(host)
    # ponytail: looked up here, and again by the connection: a name that changes its answer in between
    # is not caught. Connect to the checked address itself if an external server is ever configured
    if not addresses or any(_private(a) for a in addresses):
        raise Refused("resolves to a private address")


class _Key(httpx2.Auth):
    """The server's own key on every request to it, and nothing else of ours."""

    def __init__(self, key: str) -> None:
        self._key = key

    def auth_flow(self, request: httpx2.Request) -> Any:
        request.headers["Authorization"] = f"Bearer {self._key}"
        yield request


def connect(server: Server, allow_external: bool = False) -> Client:
    """A client for one exchange with the server. Nothing of a request or a person can be passed in."""
    if server.transport == "stdio":
        if not server.command:
            raise Refused("a stdio server needs a command")
        # "python" means this interpreter: the child has the same packages as we do
        program = sys.executable if server.command[0] == "python" else server.command[0]
        return Client(StdioServerParameters(command=program, args=server.command[1:]))
    if not server.url:
        raise Refused("an http server needs a url")
    check_url(server.url, allow_external)
    key = os.environ.get(server.credential_env or "", "")
    return Client(server.url, auth=_Key(key) if key else None)


def _shape(schema: dict[str, Any]) -> type[BaseModel]:
    """The server's JSON schema behind the interface the registry expects of a tool's arguments."""

    class Arguments(BaseModel):
        model_config = ConfigDict(extra="allow")

        @classmethod
        def model_json_schema(cls, *_: Any, **__: Any) -> dict[str, Any]:
            return schema

        @classmethod
        def model_validate(cls, obj: Any, *_: Any, **__: Any) -> Arguments:
            try:
                jsonschema.validate(obj, schema)
            except jsonschema.ValidationError as error:
                raise ValueError(error.message) from None
            return cls(**obj)

    return Arguments


Connect = Callable[[Server], Client]


async def discover(
    config: Config, allow_external: bool = False, connect_to: Connect | None = None
) -> dict[str, Tool]:
    """The pinned tools of every configured server that answers. A server that is away, or a tool that is
    missing or no longer what was pinned, costs those tools and nothing else."""
    connect_to = connect_to or (lambda server: connect(server, allow_external))
    found: dict[str, Tool] = {}
    for server_name, server in config.servers.items():
        try:
            async with connect_to(server) as client:
                offered = {t.name: t for t in (await client.list_tools()).tools}
        except Exception as error:
            log.error("mcp_server_unavailable", server=server_name, error=type(error).__name__)
            continue
        for name, pin in server.tools.items():
            tool = offered.get(name)
            if tool is None:
                log.error("mcp_tool_missing", server=server_name, tool=name)
            elif tool_hash(tool.name, tool.description, tool.input_schema) != pin.sha256:
                # Not offered until somebody has read the new definition and put its hash in the file
                log.error("mcp_tool_changed", server=server_name, tool=name)
            else:
                registered = f"mcp_{server_name}_{name}"
                found[registered] = Tool(
                    registered,
                    (pin.description or tool.description or "")[:DESCRIPTION_CHARS],
                    _shape(tool.input_schema),
                    _caller(server, name, connect_to),
                    timeout=20,
                )
    return found


def _caller(server: Server, name: str, connect_to: Connect) -> Callable[[Any], Any]:
    async def run(arguments: BaseModel) -> str:
        # ponytail: a connection per call, which for the local server is a new process each time (about
        # half a second). Keep one open per instance if a tool is ever called often
        async with connect_to(server) as client:
            result = await client.call_tool(name, arguments.model_dump())
        text = "\n".join(getattr(block, "text", "") for block in result.content)[:RESULT_CHARS]
        if result.is_error:
            raise RuntimeError(text[:200])
        return text

    return run
