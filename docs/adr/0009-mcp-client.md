# ADR-0009: MCP through the official SDK and our own tool registry

Status: Accepted

## Context

The MCP specification in force is revision `2026-07-28`: stateless, Streamable HTTP and stdio transports, HTTP+SSE deprecated, token passthrough forbidden, tool annotations are untrusted hints. `langchain-mcp-adapters` is archived. Its successor `langchain.mcp` is beta. The official Python SDK `mcp` is at 2.4.0. Tool poisoning and changed-after-approval attacks are documented by security researchers, not addressed by the specification.

## Decision

1. Use the official `mcp` SDK directly, inside one module, `mcp_adapter`. No LangChain MCP package.
2. **MCP tools enter the same registry as native tools** and pass the same policy, approval, timeout, audit and idempotency path. The graph cannot tell them apart.
3. **Servers come from configuration only** (`MCP_SERVERS`), each with transport, URL or command, credential reference and an allowlist of tool names. No tenant or user can add a server. External (non-local) servers need `MCP_ALLOW_EXTERNAL=true`.
4. **Pinning.** On approval of a server, each allowed tool's name, description and input schema are hashed and stored. At discovery, a tool whose hash differs is disabled and an audit event raised until an administrator re-approves it. This is our control, not the specification's.
5. **Names are prefixed** with the server id (`mcp.<server>.<tool>`).
6. **Risk class and approval mode are assigned by us** in configuration. Annotations from the server are ignored for policy. Unclassified tools are not registered. In v1 only read-only MCP tools are allowed.
7. **Descriptions shown to the model are ours** where we provide an override; otherwise the server's text, length-capped. Results are size-capped and fenced as untrusted content.
8. **Credentials.** Each server gets its own credential from configuration. The user's token is never forwarded. HTTP servers: HTTPS outside local, host allowlist, private ranges blocked for external servers, redirects off.
9. A timed-out call may have executed, so MCP write tools, when allowed later, must accept an idempotency key or stay behind approval with no automatic retry.
10. v1 ships one local server (stdio or loopback HTTP) with two read-only demonstration tools, part of the `core` Compose profile.

## Alternatives

| Option | Why not |
|---|---|
| `langchain.mcp` (`MCPAdapter`) | Beta; pulls FastMCP 4; converts tools to LangChain tools that would bypass our registry unless wrapped again |
| A separate MCP gateway service | Another process for one local server; revisit when several teams own servers |

## Consequences

- A small adapter of our own (discovery, hash check, call). We track SDK releases ourselves.
- OAuth-protected MCP servers are out of v1; static credentials only. Recorded as a limitation.

## As built (Phase 4, 2026-12-19)

- Package `agent_platform.mcp_adapter`; an import rule keeps `mcp` and its HTTP client out of every other package.
- Servers and pins are a file of the release, `agents/mcp.yaml` (setting `MCP_SERVERS`), not a database table: approving a changed tool is a reviewed change to that file, and `uv run tasks.py mcp-pins` prints the current hashes. A changed or missing tool is logged (`mcp_tool_changed`, `mcp_tool_missing`) and not offered. It is **not** written to `agent.audit_event`: that table is per tenant and a server's tools are not a tenant's.
- Names are `mcp_<server>_<tool>`, with underscores, because providers refuse a dot in a tool name.
- A tool is offered to an agent only when the AgentSpec also grants it by that name.
- Arguments from the model are checked against the server's pinned input schema before the server is called.
- The local server is a child process over stdio, started per call, not a Compose service: nothing listens on a port.
- Discovery happens once, when an instance starts. A server that changes a tool afterwards is caught at the next start, not during a run.
- Not built: a description override shown in place of the server's is supported in the file but unused; a connection kept open between calls; an external server (the address check exists and is tested, the name is looked up once before the connection and again by it).
