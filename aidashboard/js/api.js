// The only way out of this page. The browser never holds a token: the platform BFF on this origin keeps it
// and is given a session cookie (ADR-0014). /bff/agent/** is this service's /api/v1/**, /bff/api/** is
// platform-core's /api/**.
//
// A client belongs to one workspace for its whole life. There is no "current workspace" a late request could
// pick up after somebody switched: leaving a workspace aborts its client's requests.
import { sse } from './logic.js';

export class ApiError extends Error {
  constructor(status, problem) {
    super(problem?.title ?? (status ? `The request failed (${status})` : 'The service could not be reached'));
    Object.assign(this, { status, code: problem?.code ?? null, errors: problem?.errors ?? [],
      requestId: problem?.request_id ?? null });
  }
}

const xsrf = () => decodeURIComponent(document.cookie.match(/(?:^|; )XSRF-TOKEN=([^;]*)/)?.[1] ?? '');

let signedOut = () => {};
export const onSignedOut = (act) => { signedOut = act; };

async function send(path, { method = 'GET', body, tenant, signal, headers = {} } = {}) {
  let response;
  try {
    response = await fetch(`/bff${path}`, {
      method, signal,
      body: body === undefined ? undefined : JSON.stringify(body),
      headers: {
        ...(body !== undefined && { 'Content-Type': 'application/json' }),
        ...(method !== 'GET' && { 'X-XSRF-TOKEN': xsrf() }),
        ...(tenant && { 'X-Tenant-ID': tenant }),
        ...headers,
      },
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new ApiError(0);
  }
  if (response.ok) return response;
  const problem = await response.json().catch(() => null);
  if (response.status === 401 && path !== '/login') signedOut();
  throw new ApiError(response.status, problem);
}

const read = async (response) => (response.status === 204 ? null : response.json());

export const session = async () => read(await send('/session'));
export const signIn = async (username, password) =>
  read(await send('/login', { method: 'POST', body: { username, password } }));
export const signOut = () => send('/logout', { method: 'POST' });

export async function workspaces() {
  const all = [];
  for (let page = 0; ; page += 1) {
    const { items, total } = await read(await send(`/api/v1/me/tenants?size=100&page=${page}`));
    all.push(...items);
    if (!items.length || all.length >= total) return all;
  }
}

const query = (values = {}) => {
  const given = Object.entries(values).filter(([, value]) => value !== undefined && value !== null && value !== '');
  return given.length ? `?${new URLSearchParams(given)}` : '';
};

export function client(tenant, signal) {
  const call = async (method, path, body, options) =>
    read(await send(`/agent${path}`, { method, body, tenant, signal, ...options }));
  return {
    tenant,
    signal,
    within: (inner) => client(tenant, AbortSignal.any([signal, inner])),
    get: (path, values) => call('GET', path + query(values)),
    post: (path, body = {}, options) => call('POST', path, body, options),
    put: (path, body) => call('PUT', path, body),
    patch: (path, body) => call('PATCH', path, body),
    del: (path) => call('DELETE', path),
    // The people of the workspace, from platform-core: this service only knows their ids
    people: async () => (await read(await send('/api/v1/memberships?size=100', { tenant, signal }))).items,

    // Follows a conversation until the client is left. fetch and not EventSource, which cannot send
    // X-Tenant-ID. The server ends a stream now and then to check membership again: this goes on from the
    // last event it saw.
    async follow(conversation, onEvents, onState) {
      let after = '0';
      let wait = 500;
      while (!signal.aborted) {
        try {
          const response = await send(`/agent/conversations/${conversation}/events`, {
            tenant, signal, headers: { Accept: 'text/event-stream', 'Last-Event-ID': after } });
          onState(true);
          wait = 500;
          const parse = sse();
          const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
          for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            const events = parse(value);
            for (const event of events) after = event.id ?? after;
            if (events.length) onEvents(events);
          }
        } catch (error) {
          if (signal.aborted) return;
          // Signed out, not a member any more, or not there: asking again changes nothing
          if (error.status >= 400 && error.status < 500 && error.status !== 429) throw error;
          onState(false);
          wait = Math.min(wait * 2, 15000);
        }
        await new Promise((done) => { setTimeout(done, wait); });
      }
    },
  };
}
