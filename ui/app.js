// The console. The browser never holds a token: it signs in through the platform BFF on this same origin
// (/bff) and only ever has the BFF's session cookie, and it reaches this service's API as /bff/agent/...,
// which the BFF calls with the session's token (ADR-0014). Text reaches the page through textContent only.
//
// The workspace is typed in, not chosen from a list: this service cannot list a person's workspaces, and
// the id is only a request anyway — the API decides membership and refuses anything else (`enter_tenant`).
//
// The answer is read with fetch and not with EventSource, because EventSource cannot send a header and
// every call here carries X-Tenant-ID. The frames are the same; this parses them.
const $ = (id) => document.getElementById(id);
const say = (text) => { $('message').textContent = text; };
const clear = (node) => { while (node.firstChild) node.firstChild.remove(); };

const xsrf = () => decodeURIComponent(document.cookie.match(/(?:^|; )XSRF-TOKEN=([^;]*)/)?.[1] ?? '');
const bff = (path, options = {}) => fetch(`/bff${path}`, {
  ...options,
  headers: { 'Content-Type': 'application/json', 'X-XSRF-TOKEN': xsrf(), ...options.headers },
});

let tenant = localStorage.getItem('tenant') ?? '';
let conversation = null;
let reading = null;       // AbortController of the stream this conversation is reading
let pending = null;       // the approval this conversation is waiting on

const agent = (path, options = {}) =>
  bff(`/agent${path}`, { ...options, headers: { 'X-Tenant-ID': tenant, ...options.headers } });

async function ask(path, options) {
  const response = await agent(path, options);
  if (response.status === 401) { await start(); throw new Error('signed out'); }
  if (!response.ok) throw new Error((await body(response))?.title ?? `Request failed (${response.status})`);
  return response.status === 204 ? null : response.json();
}

const body = async (response) => { try { return await response.json(); } catch { return null; } };

// --- the page ----------------------------------------------------------------------------------------

function show(session) {
  $('sign-in').hidden = session.authenticated;
  $('signed-in').hidden = !session.authenticated;
  $('who').textContent = session.user?.email ?? '';
  $('tenant').value = tenant;
  if (!session.authenticated) { stop(); $('workspace').hidden = true; }
}

function cite(line, sources = []) {
  if (!sources.length) return;
  const list = document.createElement('ol');
  list.className = 'sources';
  for (const source of sources) {
    const item = document.createElement('li');
    item.textContent = typeof source === 'string' ? source : (source.title ?? JSON.stringify(source));
    list.append(item);
  }
  line.append(list);
}

function bubble(role, text, sources = []) {
  const line = document.createElement('li');
  line.className = role.toLowerCase();
  const who = document.createElement('b');
  who.textContent = role === 'USER' ? 'You' : 'Agent';
  const said = document.createElement('p');
  said.textContent = text;
  line.append(who, said);
  cite(line, sources);
  $('messages').append(line);
  line.scrollIntoView({ block: 'nearest' });
  return said;
}

// The event says only which calls are waiting (`{calls: [id]}`), so the approval itself is read back.
async function askApproval() {
  const waiting = (await ask('/approvals')).filter((a) => a.conversation_id === conversation?.id);
  pending = waiting[0] ?? null;
  if (!pending) return;
  $('approval-text').textContent =
    `The agent wants to run ${pending.tool} with ${JSON.stringify(pending.arguments ?? {})}.`;
  $('approval').hidden = false;
}

// --- a conversation ----------------------------------------------------------------------------------

async function conversations() {
  const listed = await ask('/conversations');
  const list = $('conversations');
  clear(list);
  for (const one of listed) {
    const item = document.createElement('li');
    const open = document.createElement('button');
    open.type = 'button';
    open.textContent = `${one.title ?? 'Conversation'}${one.status === 'CLOSED' ? ' (closed)' : ''}`;
    open.addEventListener('click', () => void openConversation(one));
    item.append(open);
    list.append(item);
  }
}

async function openConversation(one) {
  stop();
  conversation = one;
  $('chat').hidden = false;
  $('chat-title').textContent = one.title ?? 'Conversation';
  clear($('messages'));
  $('approval').hidden = true;
  pending = null;
  for (const said of await ask(`/conversations/${one.id}/messages`)) {
    bubble(said.role, said.content, said.sources ?? []);
  }
  void read(one.id);
}

function stop() {
  reading?.abort();
  reading = null;
}

// Reads the event stream of one conversation until it is left. The server ends a stream after a few
// minutes so that membership is checked again; this reconnects and asks for what came after the last id.
async function read(id) {
  const mine = new AbortController();
  reading = mine;
  let after = 0;
  let live = null;
  while (!mine.signal.aborted) {
    try {
      const response = await agent(`/conversations/${id}/events`, {
        headers: { 'Last-Event-ID': String(after), Accept: 'text/event-stream' },
        signal: mine.signal,
      });
      if (response.status === 401) { await start(); return; }
      if (!response.ok || !response.body) throw new Error(`stream failed (${response.status})`);
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let rest = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        rest += value;
        const frames = rest.split('\n\n');
        rest = frames.pop() ?? '';
        for (const frame of frames) {
          const event = { type: '', id: '', data: '' };
          for (const line of frame.split('\n')) {
            if (line.startsWith('event:')) event.type = line.slice(6).trim();
            else if (line.startsWith('id:')) event.id = line.slice(3).trim();
            else if (line.startsWith('data:')) event.data += line.slice(5).trim();
          }
          if (event.id) after = Number(event.id);
          live = apply(event, live);
        }
      }
    } catch (error) {
      if (mine.signal.aborted) return;
      say('The connection to the agent dropped; trying again.');
      await new Promise((wake) => setTimeout(wake, 2000));
    }
  }
}

// One event. Returns the paragraph the answer is being written into, if there is one.
function apply(event, live) {
  let payload = {};
  try { payload = event.data ? JSON.parse(event.data) : {}; } catch { payload = {}; }
  switch (event.type) {
    case 'message.delta':
      live ??= bubble('ASSISTANT', '');
      live.textContent += payload.text ?? '';
      return live;
    case 'message.retracted':
      live?.closest('li')?.remove();
      return null;
    case 'message.completed': {
      const into = live ?? bubble('ASSISTANT', '');
      into.textContent = payload.text ?? '';
      cite(into.closest('li'), payload.sources ?? []);
      return null;
    }
    case 'approval.requested':
      void askApproval().catch((error) => say(error.message));
      return live;
    case 'budget.warning':
      say(payload.hard ? 'The usage budget for this workspace has been reached.' : '');
      return live;
    case 'run.failed':
      say('The agent could not finish that one. Try again.');
      return null;
    case 'run.completed':
    case 'run.cancelled':
      $('send').disabled = false;
      return null;
    default:
      return live;
  }
}

// --- what the person does ------------------------------------------------------------------------------

$('sign-in').addEventListener('submit', async (event) => {
  event.preventDefault();
  say('');
  const { username, password } = Object.fromEntries(new FormData(event.target));
  const response = await bff('/login', { method: 'POST', body: JSON.stringify({ username, password }) });
  if (response.ok) { event.target.reset(); return show(await response.json()); }
  say(response.status === 401 ? 'Wrong e-mail or password.' : 'Sign-in failed. Try again later.');
});

$('sign-out').addEventListener('click', async () => {
  stop();
  await bff('/logout', { method: 'POST' });
  show({ authenticated: false });
});

$('pick-tenant').addEventListener('submit', async (event) => {
  event.preventDefault();
  say('');
  tenant = $('tenant').value.trim();
  localStorage.setItem('tenant', tenant);
  try {
    await ask('/me');
    $('workspace').hidden = false;
    await conversations();
  } catch (error) {
    $('workspace').hidden = true;
    say(`That workspace is not open to you: ${error.message}`);
  }
});

$('new-conversation').addEventListener('click', async () => {
  say('');
  try {
    const made = await ask('/conversations', { method: 'POST', body: JSON.stringify({ title: 'New conversation' }) });
    await conversations();
    await openConversation(made);
  } catch (error) { say(error.message); }
});

$('ask').addEventListener('submit', async (event) => {
  event.preventDefault();
  say('');
  const text = $('text').value.trim();
  if (!text || !conversation) return;
  bubble('USER', text);
  $('text').value = '';
  $('send').disabled = true;
  try {
    await ask(`/conversations/${conversation.id}/messages`, { method: 'POST', body: JSON.stringify({ text }) });
  } catch (error) {
    say(error.message);
    $('send').disabled = false;
  }
});

for (const [id, decision] of [['approve', 'approve'], ['reject', 'reject']]) {
  $(id).addEventListener('click', async () => {
    if (!pending) return;
    $('approval').hidden = true;
    try {
      await ask(`/approvals/${pending.id}/decision`, { method: 'POST', body: JSON.stringify({ decision }) });
    } catch (error) { say(error.message); }
    pending = null;
  });
}

async function start() {
  const ready = await fetch('/readyz').catch(() => null);
  $('service').textContent = ready?.ok ? 'Service is ready.' : 'Service is not ready.';
  const session = await fetch('/bff/session').catch(() => null);
  if (!session?.ok) return say('Sign-in is not available on this address yet.');
  show(await session.json());
}

start();
