import { APPROVAL, ask, badge, button, doing, empty, explain, field, fill, h, select, time, toast } from './dom.js';
import { fold, link, quietRun } from './logic.js';

// --- approvals --------------------------------------------------------------------------------------------

// One thing somebody has to agree to. `done` is called when it is decided, by this person or another
export function approvalBox(api, approval, done) {
  const line = ([key, value]) => h('div', {}, h('dt', {}, key), h('dd', {}, typeof value === 'string' ? value : JSON.stringify(value)));
  const decide = (decision, text, body = {}) => async (event) => {
    await doing(event.target, async () => {
      try { await api.post(`/approvals/${approval.id}/decision`, { decision, ...body }); toast(text); } catch (error) {
        if (error.code !== 'ALREADY_DECIDED') throw error;
        toast('Somebody decided this already, or it expired', 'bad');
      }
      done();
    });
  };
  const change = async () => {
    const answer = await ask({ title: 'Change it, then approve', confirm: 'Approve with changes',
      body: [field('What the tool is given, as JSON', h('textarea', { name: 'arguments', rows: 8, class: 'code', spellcheck: 'false',
        value: JSON.stringify(approval.arguments, null, 2) }))],
      act: ({ arguments: text }) => {
        let given;
        try { given = JSON.parse(text); } catch { throw new Error('This is not JSON'); }
        return api.post(`/approvals/${approval.id}/decision`, { decision: 'approve', arguments: given });
      } });
    if (answer) { toast('Approved with changes'); done(); }
  };
  return h('section', { class: 'approval', 'aria-label': `Approval of ${approval.tool}` },
    h('h3', {}, `The agent wants to run ${approval.tool}`),
    h('dl', {}, Object.entries(approval.arguments ?? {}).map(line)),
    h('p', { class: 'hint' }, APPROVAL[approval.mode] ?? approval.mode, '. Expires ', time(approval.expires_at)),
    h('div', { class: 'actions' }, button('Approve', decide('approve', 'Approved'), 'primary'), button('Change it', change),
      button('Reject', decide('reject', 'Rejected'))));
}

export async function approvalsPage({ api, main, admin, refresh }) {
  const waiting = await api.get('/approvals');
  fill(main, h('header', { class: 'page' }, h('h1', {}, 'Waiting for you'), button('Look again', refresh)),
    waiting.length ? waiting.map((one) => approvalBox(api, one, refresh))
      : empty('Nothing waits for you', admin ? 'Your own confirmations and what colleagues ask for appear here.' : 'What your agents ask you to confirm appears here.'),
    admin && h('p', {}, h('a', { href: link(api.tenant, 'decisions') }, 'Everything that was ever asked for')));
}

// --- conversations ----------------------------------------------------------------------------------------

const sourcesOf = (sources = []) => sources.length > 0 && h('ol', { class: 'sources' }, sources.map((source) =>
  h('li', { value: source.n }, h('details', {}, h('summary', {}, source.document ?? 'Document'), h('p', {}, source.excerpt ?? '')))));

export async function chatPage({ api, main, go, admin, rest: [id, slug] }) {
  const [agents, conversations] = await Promise.all([api.get('/agents'), api.get('/conversations')]);
  const list = h('ul', { class: 'threads' }, conversations.map((one) => h('li', {},
    h('a', { href: link(api.tenant, 'chat', one.id), 'aria-current': one.id === id ? 'page' : null },
      h('span', {}, one.title ?? 'No title'), h('span', { class: 'hint' }, time(one.created_at), one.status === 'CLOSED' && ', ended')))));
  const pane = h('div', { class: 'pane' });
  fill(main, h('header', { class: 'page' }, h('h1', {}, 'Conversations'),
    h('a', { class: 'button primary', href: link(api.tenant, 'chat', 'new') }, 'New conversation')),
  h('div', { class: 'chat' }, h('nav', { 'aria-label': 'Your conversations' }, conversations.length ? list : h('p', { class: 'hint' }, 'You have none yet.')), pane));

  if (!id || id === 'new') {
    const which = select(agents.map((agent) => [agent.slug, `${agent.name}${agent.builtin ? ' (comes with the platform)' : `, version ${agent.production_version}`}`]), slug);
    const text = h('textarea', { rows: 4, maxlength: 20000, required: true });
    const start = h('button', { class: 'primary' }, 'Start conversation');
    fill(pane, h('form', { class: 'opening', onsubmit: async (event) => {
      event.preventDefault();
      await doing(start, async () => {
        const said = text.value.trim();
        if (!said) return;
        const made = await api.post('/conversations', { title: said.replace(/\s+/g, ' ').slice(0, 80), agent: which.value });
        await api.post(`/conversations/${made.id}/messages`, { text: said }, { headers: { 'Idempotency-Key': crypto.randomUUID() } });
        go(link(api.tenant, 'chat', made.id));
      });
    } }, field('Agent', which, { hint: 'A conversation stays with its agent. Only published agents are listed.' }), field('Your message', text), start));
    if (slug && !agents.some((agent) => agent.slug === slug)) toast('That agent is not published, so choose another', 'bad');
    text.focus();
    return;
  }

  const conversation = conversations.find((one) => one.id === id);
  const said = h('ol', { class: 'messages' });
  const now = h('div', { class: 'now', 'aria-live': 'polite' });
  const text = h('textarea', { rows: 3, maxlength: 20000, required: true, onkeydown: (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); form.requestSubmit(); }
  } });
  const sendIt = h('button', { class: 'primary' }, 'Send');
  const stop = button('Stop', () => doing(stop, () => api.post(`/runs/${lastRun}/cancel`)));
  const end = button('End conversation', async () => {
    const done = await ask({ title: 'End this conversation?', confirm: 'End conversation',
      body: [h('p', {}, 'It takes no further message. If the agent remembers conversations, it writes its summary now.')],
      act: () => api.post(`/conversations/${id}/close`) });
    if (done) { toast('Conversation ended'); go(link(api.tenant, 'chat', id), true); }
  });
  const form = h('form', { class: 'say', onsubmit: send }, field('Your message', text, { hint: 'Enter sends, Shift and Enter starts a new line.' }),
    h('div', { class: 'actions' }, sendIt, stop, end));
  const line = h('p', { class: 'hint', role: 'status' });
  const known = new Set();
  let lastRun = null;
  let run = quietRun();
  let drawn = false;
  let caughtUp = false;

  const bubble = (message) => {
    if (known.has(message.id)) return;
    known.add(message.id);
    lastRun = message.run_id ?? lastRun;
    const mine = message.role === 'USER';
    said.append(h('li', { class: mine ? 'mine' : 'theirs' }, h('p', { class: 'said' }, message.content), !mine && sourcesOf(message.sources),
      !mine && admin && message.run_id && h('a', { class: 'hint', href: link(api.tenant, 'runs', message.run_id) }, 'How it was answered')));
  };
  for (const message of await api.get(`/conversations/${id}/messages`)) bubble(message);

  let approvals = [];
  async function lookForApprovals() {
    approvals = (await api.get('/approvals')).filter((one) => one.conversation_id === id);
    draw();
  }
  function draw() {
    const busy = run.state === 'answering' || run.state === 'waiting';
    stop.hidden = !busy;
    end.hidden = busy;
    sendIt.disabled = busy;
    if (conversation?.status === 'CLOSED') { form.hidden = true; line.textContent = 'This conversation has ended.'; }
    fill(now, run.notes.length > 0 && h('ul', { class: 'notes' }, run.notes.map((note) => h('li', {}, note))),
      run.text && h('p', { class: 'said live' }, run.text),
      run.state === 'answering' && !run.text && h('p', { class: 'hint' }, 'Working on it'),
      run.state === 'waiting' && (approvals.length ? approvals.map((one) => approvalBox(api, one, () => { approvals = []; draw(); }))
        : h('p', { class: 'hint' }, 'Waiting for somebody else to approve this.')),
      run.state === 'failed' && h('p', { class: 'problem' }, `It could not finish this answer${run.reason ? ` (${run.reason})` : ''}. Send the message again to try once more.`),
      run.state === 'cancelled' && h('p', { class: 'hint' }, 'You stopped this answer.'));
    now.scrollIntoView({ block: 'nearest' });
  }
  // The stream starts over from the first event each time. What is old is folded without being shown
  const soon = () => { if (!drawn) { drawn = true; setTimeout(() => { drawn = false; caughtUp = true; draw(); }, caughtUp ? 30 : 300); } };

  async function send(event) {
    event.preventDefault();
    const words = text.value.trim();
    if (!words || sendIt.disabled) return;
    await doing(sendIt, async () => {
      const started = await api.post(`/conversations/${id}/messages`, { text: words }, { headers: { 'Idempotency-Key': crypto.randomUUID() } });
      text.value = '';
      bubble({ id: started.run_id, run_id: started.run_id, role: 'USER', content: words });
      if (run.state !== 'answering') run = { ...quietRun(), state: 'answering' };
    });
    draw();
  }

  fill(pane, h('header', { class: 'page' }, h('h2', {}, conversation?.title ?? 'Conversation'), conversation?.status === 'CLOSED' && badge('CLOSED')), said, now, line, form);
  draw();
  void api.follow(id, (events) => {
    let asksNow = false;
    for (const event of events) {
      run = fold(run, event);
      if (event.type === 'message.completed') {
        bubble({ id: event.data.message_id, run_id: lastRun, role: 'ASSISTANT', content: event.data.text ?? '', sources: event.data.sources });
      }
      if (event.type === 'approval.requested') asksNow = true;
    }
    if (asksNow && run.state === 'waiting') void lookForApprovals().catch(() => {});
    soon();
  }, (connected) => { line.textContent = connected ? '' : 'The connection dropped. Trying again.'; }).catch((error) => {
    if (error.name !== 'AbortError') line.textContent = explain(error);
  });
}

// --- what is remembered -----------------------------------------------------------------------------------

export async function memoryPage({ api, main, refresh }) {
  const { facts, episodes } = await api.get('/memory');
  const away = (path, what) => async (event) => { if (await doing(event.target, async () => { await api.del(path); return true; })) { toast(`${what} forgotten`); refresh(); } };
  const all = async () => {
    const done = await ask({ title: 'Forget everything about you?', confirm: 'Forget everything', danger: true,
      body: [h('p', {}, 'Every fact and every summary in this workspace is erased for good.')], act: () => api.del('/memory') });
    if (done) { toast('Everything was forgotten'); refresh(); }
  };
  fill(main, h('header', { class: 'page' }, h('div', {}, h('h1', {}, 'What it remembers about you'),
    h('p', { class: 'about' }, 'Only you see this, and only for this workspace. All of its agents share it.')),
  (facts.length > 0 || episodes.length > 0) && button('Forget everything', all, 'danger')),
  !facts.length && !episodes.length && empty('Nothing yet', 'Ask an agent to remember something and confirm it. It is then listed here.'),
  facts.length > 0 && h('section', {}, h('h2', {}, 'Facts'), h('ul', { class: 'plain' }, facts.map((fact) => h('li', {},
    h('div', {}, h('strong', {}, fact.key), h('p', {}, fact.value), h('span', { class: 'hint' }, time(fact.created_at))), button('Forget', away(`/memory/facts/${fact.id}`, 'Fact'), '', { 'aria-label': `Forget ${fact.key}` }))))),
  episodes.length > 0 && h('section', {}, h('h2', {}, 'Conversations'), h('ul', { class: 'plain' }, episodes.map((one) => h('li', {},
    h('div', {}, h('p', {}, one.summary), h('span', { class: 'hint' }, time(one.created_at))), button('Forget', away(`/memory/episodes/${one.id}`, 'Summary')))))));
}
