# ADR-0012: LiteLLM proxy as the only route to model providers

Status: Accepted with conditions; replaceable by configuration

## Context

The brief asks for LiteLLM to be evaluated as a model gateway and forbids any component bypassing the gateway. Research (findings 03):

- LiteLLM 1.114.2; LTS line 1.108.33. PyPI releases 1.82.7 and 1.82.8 were malicious (March 2026); the Docker image was not affected.
- About 58 security advisories since April 2026, including unauthenticated admin takeover and provider-key exfiltration fixed the week of this review.
- Its budgets are documented as not a hard ceiling; reservation was broken across several versions.
- Its Langfuse callback requires `langfuse<5`, which conflicts with the current SDK.
- LangChain says `ChatOpenAI` drops non-OpenAI fields; the proxy has a native Anthropic `/v1/messages` route.
- Langfuse now ships its own AI Gateway (beta since November 2026; misprices cache writes).

## Decision

1. **Use the LiteLLM proxy as a container. Never install the `litellm` Python package in the agent.**
2. **Provider keys exist only in the proxy's environment.** The agent image holds a gateway key and no provider key. That is how "no bypass" is enforced, and it is tested (threat T21).
3. **Conditions:** no gateway route and no published port; LTS tag pinned by digest; patched within days of an advisory; admin UI, pass-through endpoints, MCP and guardrail plugins unused; its Langfuse callback off; readiness probe on `/health/readiness`.
4. **The proxy is not the budget authority.** Our ledger is (ADR-0013). Proxy spend logs are used only for reconciliation.
5. **The agent owns retries and fallback; the proxy does neither.** Each attempt has its own budget reservation priced on the model actually called (ADR-0013), so an attempt the proxy made on its own would be unmetered and could step around a per-model limit. Proxy settings: retries zero, no fallbacks, no context-window fallbacks.

   | Concern | Owner |
   |---|---|
   | Which profile a task uses (`economy`, `balanced`, `reasoning`, `fallback`) | Agent, from AgentSpec and task category |
   | Classifying an error as retryable or not; bounded retry with backoff | Agent |
   | Fallback to the next model of the profile's chain; circuit breaker and cooldown per model | Agent |
   | Budget-aware downgrade; refusing a call | Agent |
   | Choosing a larger-context model when input does not fit | Agent, before the call |
   | Mid-stream failure | Agent: no retry and no switch after visible output; the run reports the failure |
   | Provider keys, protocol translation, one endpoint for every provider, its own spend log | Proxy |

   Several deployments of the same model at the same price may be load-balanced by the proxy; that changes neither price nor model.
6. **Client:** stock LangChain chat models pointed at the proxy: `ChatAnthropic` on the Anthropic route for Anthropic models, `ChatOpenAI` on the OpenAI route for others. Each profile names its route. The graph sees only `BaseChatModel` and normalised usage.
7. **First real provider: Google Gemini** (owner decision of 2026-12-19; the first draft said Anthropic). A deterministic `MockChatModel` in the agent serves tests and the `core` profile without any key or gateway.
8. Fallback metadata (original model, model that answered, reason, attempt number) is known to the agent, because the agent made each attempt, and is recorded on each invocation row.
9. The proxy's database is `litellm` on the platform Postgres server (ADR-0004).

## Alternatives

| Option | Why not now |
|---|---|
| No gateway: LangChain providers in one module | Research calls this simpler and safer when only the agent calls models. Here there is a second caller, RAGFlow (ADR-0008), and the brief asks for a central gateway with no bypass, so key custody in one container has value. With retries and fallback moved to the agent, the proxy is now thin; if its conditions cannot be kept, dropping it costs one module and RAGFlow gets a local embedding model |
| LiteLLM in-process (Router) | The compromised path; conflicts with the Langfuse SDK |
| Langfuse AI Gateway | Already in the stack and traced natively, but beta and mispricing cache writes. Re-evaluate at general availability |
| Portkey, OpenRouter, Bifrost, Envoy AI Gateway | Not verified in depth; no advantage established |

## Consequences

- A component with a poor recent security record holds every provider key. Network isolation and patch speed are the mitigations; the residual risk is in the risk register.
- Swapping the gateway is a change of base URL and key.
- Langfuse's own evaluators would be a second model caller; they stay off in v1 (ADR-0018). If enabled, they get their own gateway key.

## As built (Phase 2, 2026-12-19)

- Service `model-gateway` in `compose.yaml`, profile `models`: LiteLLM 1.108.33 (LTS) pinned by digest, non-root, read-only file system, no published port, no gateway route, on a network it shares only with the agent. Configuration in `gateway/config.yaml`: retries zero, message logging off.
- Models: `gemini-3.5-flash-lite`, then `gemini-3.1-flash-lite` (`agents/models.yaml`), through `ChatOpenAI` on the proxy's OpenAI route. Prices in `agents/prices.yaml` were read from Google's price page and equal the proxy's own price map.
- The agent container holds the gateway key and no provider key; `uv run tasks.py model-check` checks that, and that each model's usage priced by us equals the cost the proxy reports for the same call.
- **Errors (Phase 5):** a request refused as invalid (400, 413, 422) is sent to no other model; a transient error is retried, then the next model; anything else goes straight to the next model.
- **Differences from the decision:** the proxy has no database yet, so there is one key (its master key) and no spend log to reconcile against; conditions "patched within days" and the readiness probe on `/health/readiness` are not automated (the health check uses `/health/liveliness`). The image was not scanned clean: see the test report.
- Without `MODEL_GATEWAY_URL` the mock model answers; tests never read a provider or gateway key.
