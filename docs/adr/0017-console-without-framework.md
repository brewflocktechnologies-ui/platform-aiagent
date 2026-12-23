# ADR-0017: Console in plain HTML, CSS and JavaScript modules

Status: Accepted

## Context

The brief asks for a browser console without a framework unless justified. The platform has a Vue design system for its product apps; this console is an operator and test surface for the agent, not a product app.

## Decision

- Static files in `ui/`, ES modules, no build step, served by agent-api at the root of the console's host. API calls go to `/bff/agent/...` on the same host, and sign-in uses the BFF's login endpoint from a small sign-in page (ADR-0014).
- Three areas: chat workspace, run inspector, administration (agent definition, prompts, tools, safety policy, approvals queue, evaluation results, health, cost reports).
- Streaming with `EventSource` and `Last-Event-ID`.
- Two vendored libraries, pinned and checksummed in the repository: `marked` (Markdown) and `DOMPurify` (sanitiser). Sanitiser configuration forbids images and restricts links to http and https with `rel="noopener noreferrer"`.
- Content Security Policy: `default-src 'self'`; no inline script; `img-src 'self'`.
- Authorisation is on the server. The console hides what the role cannot use only as a convenience.
- Browser tests with Playwright.

## Alternatives

| Option | Why not |
|---|---|
| Vue with the platform design system | Right when this becomes part of the agent dashboard product; that is `platform-agentweb`'s work, calling this API |
| htmx | Another dependency for little gain over `fetch` and templates |

## Consequences

Hand-written DOM code for about a dozen views. If the views multiply, the entry condition for a framework is met and the API does not change.

## Amendment, 2026-12-23

The administration area became its own page, `aidashboard/` at `/dashboard/`, by the owner's decision again without
a framework: a multi-tenant dashboard over the agent registry (ADR-0020). `ui/` stays the small console. Answers are
read with `fetch`, not `EventSource`, which cannot send `X-Tenant-ID`; neither page uses the two vendored libraries,
so answers are shown as plain text.
