# ADR-0007: Server-sent events read from stored run events

Status: Accepted

## Context

The console needs streamed text and execution status. Choices: SSE or WebSocket. FastAPI has built-in SSE support since 0.135 (keep-alive, anti-buffering headers). The platform's gateway is Traefik; the browser authenticates by BFF session cookie.

## Decision

- SSE. `GET /api/v1/conversations/{id}/events` streams; messages are sent with a separate POST.
- Every event the run emits is a row in `run_event(id, conversation_id, run_id, type, payload)`. The stream endpoint reads rows, so any instance can serve any run, and a reconnect with `Last-Event-ID` replays what was missed.
- **One writer per conversation:** only the executor holding the run's lease writes events (ADR-0006), and a conversation has one run at a time, so row ids are in emission order. HTTP handlers write no events, with one exception: cancelling a waiting run, which has no executor (ADR-0006). `approval.resolved` is emitted by the graph when it resumes.
- **Access:** the stream is opened by the conversation's owner; a reviewer reads a run through `GET /approvals/{id}`, not through the stream.
- After insert the writer issues `NOTIFY` with the run id; each instance holds one `LISTEN` connection. Subscribers also poll every second, so a lost notification costs latency only.
- Text deltas are batched (flush about every 100 ms) to bound writes.
- **Text is filtered before it is streamed.** The link and image filter and the secret patterns run on each batch, holding back a partial token at the boundary. Checks that need the whole answer (citations, claimed actions) run in `verify_output`; if they fail, a `message.retracted` event tells the console to replace what it showed, and the stored message is the corrected one.
- Event types are a closed, versioned set: `run.started`, `node.entered`, `message.delta`, `message.retracted`, `message.completed`, `tool.requested`, `tool.completed`, `tool.denied`, `retrieval.completed`, `approval.requested`, `approval.resolved`, `budget.warning`, `run.completed`, `run.failed`, `run.cancelled`. Payloads carry no prompt text, no hidden reasoning and no arguments the viewer's role may not see.
- On shutdown the instance closes its open streams; the browser reconnects by itself and resumes from `Last-Event-ID` on whichever instance answers. No cooperative stream shutdown is needed because the stream holds no state.
- The stream is per conversation; the event id sent to the browser is the `run_event` row's own increasing id, so it orders events across the runs of a conversation.
- Gateway route: no buffering or compression middleware on the stream; rate limit on the POST, not the stream.

## As built (Phase 2, 2026-12-19)

- `GET /api/v1/conversations/{id}/events`, resumable with `Last-Event-ID`; ends after five minutes so that membership is checked again when the browser reconnects. Without `Last-Event-ID` it replays the conversation's events from the start.
- Each event insert notifies channel `agent_events` with the conversation id; each instance has one `LISTEN` connection (`persistence/notify.py`). Streams also look again once a second.
- Streamed text passes `safety.StreamFilter`, and the stored answer passes the same rules (`safety.sanitise`): images are removed, a link keeps its words and loses its address unless its host is in the AgentSpec's `link_hosts` (https only), bare addresses and secret patterns are replaced. Text that may still become one of these is held back until it is whole.
- When an executor takes over a run that was already executing and its first step is a model call, it emits `message.retracted` first, because that step's text is streamed again.
- `message.completed` carries the stored answer, so a client replaces what it streamed with what was stored.

## Alternatives

| Option | Why not |
|---|---|
| WebSocket | Bidirectional channel not needed; harder through proxies; no built-in resume |
| Stream directly from the run task in memory | Breaks with two instances and on restart |
| Centrifugo (in the platform) | Right if agent events must reach the customer widget; not needed for the console |

## Consequences

- One database write per batch of tokens. Ceiling: revisit if event writes dominate database load in the load test; upgrade path is NATS or Centrifugo fan-out with the table kept for replay.
- `run_event` needs retention; it is pruned with the conversation.
