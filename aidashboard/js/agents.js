import { ApiError } from './api.js';
import { ask, badge, button, doing, empty, explain, field, fill, h, paged, select, table, time, toast } from './dom.js';
import { definitionForm, starter } from './form.js';
import { changes, link, same, slugify } from './logic.js';

const PAGE = 100;

export async function allAgents(api) {
  const all = [];
  for (let after; ;) {
    const rows = await api.get('/admin/agents', { limit: PAGE, after });
    all.push(...rows);
    const own = rows.filter((agent) => !agent.builtin);
    if (own.length < PAGE) return all;
    after = own.at(-1).slug;
  }
}

const state = (agent) => (agent.status === 'ARCHIVED' ? badge('ARCHIVED')
  : agent.production_version === null ? badge('Not published', 'wait') : badge(`Live, version ${agent.production_version}`, 'good'));

export async function agentsPage({ api, main, go }) {
  const agents = await allAgents(api);
  const own = agents.filter((agent) => !agent.builtin);
  const live = own.filter((agent) => agent.status !== 'ARCHIVED');
  const archived = own.filter((agent) => agent.status === 'ARCHIVED');
  const add = button('New agent', () => newAgent(api, agents, go), 'primary');
  const rows = (list) => list.map((agent) => [
    h('div', {}, h('a', { href: link(api.tenant, 'agents', agent.slug) }, agent.name), h('div', { class: 'hint' }, agent.slug)),
    agent.description ?? '', state(agent),
    agent.production_version !== null && agent.status !== 'ARCHIVED'
      && h('a', { href: link(api.tenant, 'chat', 'new', agent.slug) }, 'Talk to it')]);
  const heads = ['Agent', 'What it is for', 'State', ''];
  fill(main, h('header', { class: 'page' }, h('h1', {}, 'Agents'), add),
    live.length ? table('Agents of this workspace', heads, rows(live))
      : empty('This workspace has no agent of its own', 'Copy the agent that comes with the platform and make it yours, or start from nothing.',
        button('Make the first agent', () => newAgent(api, agents, go), 'primary')),
    h('section', {}, h('h2', {}, 'Comes with the platform'),
      h('p', { class: 'about' }, 'It answers when a conversation names no agent. It can be copied, not changed.'),
      table('The agent of the platform', heads, rows(agents.filter((agent) => agent.builtin)))),
    archived.length > 0 && h('details', {}, h('summary', {}, `Archived (${archived.length})`), table('Archived agents', heads, rows(archived))));
}

async function newAgent(api, agents, go, from) {
  const sources = agents.filter((agent) => agent.production_version !== null && agent.status !== 'ARCHIVED');
  const name = h('input', { name: 'name', required: true, maxlength: 200, autocomplete: 'off' });
  const slug = h('input', { name: 'slug', required: true, pattern: '[a-z][a-z0-9\\-]{1,62}', autocomplete: 'off', spellcheck: 'false' });
  let typed = false;
  slug.addEventListener('input', () => { typed = true; });
  name.addEventListener('input', () => { if (!typed) slug.value = slugify(name.value); });
  const made = await ask({
    title: 'New agent', confirm: 'Create agent',
    body: [
      field('Name', name),
      field('Short name', slug, { hint: 'Small letters, digits and hyphens. It cannot be changed later.' }),
      field('What it is for', h('input', { name: 'description', maxlength: 2000, autocomplete: 'off' })),
      field('Start from', select([...sources.map((agent) => [agent.slug, `A copy of ${agent.name}`]), ['', 'Nothing']],
        from ?? sources[0]?.slug ?? '', { name: 'from' })),
    ],
    act: ({ from: source, name: called, slug: short, description }) => {
      const body = { name: called.trim(), slug: short, description: description.trim() || null };
      return source ? api.post(`/admin/agents/${source}/clone`, body) : api.post('/admin/agents', body);
    },
  });
  if (made) { toast('Agent created. It answers nobody until you publish it.'); go(link(api.tenant, 'agents', made.result.slug)); }
}

const shown = (value) => (value === undefined ? 'the default' : typeof value === 'string' ? value : JSON.stringify(value));
export function changeList(before, after) {
  const found = changes(before, after);
  if (!found.length) return h('p', { class: 'hint' }, 'The two are the same.');
  return h('ul', { class: 'changes' }, found.map(({ field: at, before: was, after: is }) => h('li', {}, h('strong', {}, at),
    h('del', {}, shown(was)), h('ins', {}, shown(is)))));
}

export async function agentPage({ api, main, go, leaving, rest: [slug, view, number] }) {
  const base = `/admin/agents/${slug}`;
  let [agent, versions] = await Promise.all([api.get(base), api.get(`${base}/versions`, { limit: 200 })]);
  const catalogue = await api.get('/admin/catalogue');
  const body = h('div', {});
  const rail = h('nav', { class: 'rail', 'aria-label': 'Versions' });
  const details = new Map();
  const versionOf = async (n) => {
    if (!details.has(n)) details.set(n, await api.get(`${base}/versions/${n}`));
    return details.get(n);
  };
  const locked = agent.builtin || agent.status === 'ARCHIVED';
  const editing = !locked && view !== 'versions';
  let dirty = false;

  // The rail: what was published, which of it answers now, and what waits to be published
  function drawRail(unpublished) {
    const stops = [...versions].reverse().slice(-12);
    fill(rail, versions.length > stops.length && h('span', { class: 'earlier' }, `${versions.length - stops.length} earlier`),
      stops.map((version) => {
        const live = version.version === agent.production_version;
        return h('a', { href: link(api.tenant, 'agents', slug, 'versions', version.version), class: live ? 'stop live' : 'stop',
          'aria-current': !editing && Number(number) === version.version ? 'page' : null },
        h('i', {}), h('b', {}, `Version ${version.version}`), h('span', {}, live ? 'Answers now' : time(version.created_at)));
      }),
      !locked && h('a', { href: link(api.tenant, 'agents', slug), class: 'stop draft', 'aria-current': editing ? 'page' : null },
        h('i', {}), h('b', {}, 'Draft'), h('span', {}, unpublished)));
  }

  const actions = h('div', { class: 'actions' },
    agent.production_version !== null && agent.status !== 'ARCHIVED'
      && h('a', { class: 'button', href: link(api.tenant, 'chat', 'new', slug) }, 'Talk to it'),
    agent.production_version !== null && button('Copy', async (e) => doing(e.target, async () => newAgent(api, await allAgents(api), go, slug))),
    !locked && button('Rename', rename), !locked && button('Archive', archive));
  const title = h('h1', {});
  const about = h('p', { class: 'about' });
  const drawTitle = () => { title.textContent = agent.name; about.textContent = agent.description ?? ''; };
  drawTitle();
  fill(main, h('a', { class: 'back', href: link(api.tenant, 'agents') }, 'All agents'),
    h('header', { class: 'page' }, h('div', {}, title, about), actions), rail, body);

  async function rename() {
    const done = await ask({ title: 'Rename', confirm: 'Save',
      body: [field('Name', h('input', { name: 'name', required: true, maxlength: 200, value: agent.name })),
        field('What it is for', h('textarea', { name: 'description', rows: 3, maxlength: 2000, value: agent.description ?? '' }))],
      act: (given) => api.patch(base, { name: given.name.trim(), description: given.description.trim() || null }) });
    // Only the names are taken over: what is being written in the draft stays
    if (done) { agent = { ...agent, name: done.result.name, description: done.result.description }; drawTitle(); toast('Saved'); }
  }
  async function archive() {
    const done = await ask({ title: `Archive ${agent.name}?`, confirm: 'Archive agent', danger: true,
      body: [h('p', {}, 'Nobody can start a conversation with it any more. Conversations under way go on. This cannot be undone here.')],
      act: () => api.post(`${base}/archive`) });
    if (done) { dirty = false; toast('Agent archived'); go(link(api.tenant, 'agents')); }
  }

  // Publishing makes a version of what is new. A draft that is the latest version, live or not, is not
  const latest = versions[0] ? await versionOf(versions[0].version) : null;
  const published = (draft) => Boolean(draft && latest && same(draft, latest.definition));

  if (!editing) {
    drawRail(!agent.draft ? 'Empty' : published(agent.draft) ? `Same as version ${latest.version}` : 'Not published yet');
    const wanted = Number(number) || agent.production_version || versions[0]?.version;
    if (!wanted) { fill(body, empty('Nothing was published', 'This agent was archived before its first version.')); return; }
    await showVersion(wanted);
    return;
  }

  async function showVersion(n) {
    const [version, live] = await Promise.all([versionOf(n), agent.production_version ? versionOf(agent.production_version) : null]);
    const isLive = n === agent.production_version;
    const names = Object.entries(agent.aliases).filter(([name, at]) => at === n && name !== 'production').map(([name]) => name);
    const makeLive = !locked && !isLive && button(`Make version ${n} live`, async () => {
      const done = await ask({ title: `Make version ${n} live?`, confirm: `Make version ${n} live`,
        body: [h('p', {}, `New messages are answered by version ${n} from now on. Your draft stays as it is.`)],
        act: () => api.put(`${base}/aliases/production`, { version: n }) });
      if (done) { toast(`Version ${n} is live`); go(link(api.tenant, 'agents', slug, 'versions', n), true); }
    }, 'primary');
    const nameIt = !locked && button('Name this version', async () => {
      const done = await ask({ title: `Name version ${n}`, confirm: 'Save name',
        body: [field('Name', h('input', { name: 'alias', required: true, pattern: '[a-z][a-z0-9\\-]{1,30}', autocomplete: 'off' }),
          { hint: 'Such as before-holidays. A name points at one version and can be moved. It does not change who answers.' })],
        act: ({ alias }) => {
          if (alias === 'production') throw new ApiError(0, { title: 'That name says which version is live. Use the other button.' });
          return api.put(`${base}/aliases/${alias}`, { version: n });
        } });
      if (done) { toast('Name saved'); go(link(api.tenant, 'agents', slug, 'versions', n), true); }
    });
    const restore = !locked && button('Copy into the draft', async () => {
      const done = await ask({ title: `Replace the draft with version ${n}?`, confirm: 'Replace draft',
        body: [h('p', {}, 'What is in the draft now is lost.')],
        act: () => api.patch(base, { definition: version.definition }) });
      if (done) { toast('The draft was replaced'); go(link(api.tenant, 'agents', slug)); }
    });
    fill(body, h('section', {}, h('header', { class: 'page' }, h('div', {}, h('h2', {}, `Version ${n}`),
      h('p', { class: 'about' }, version.changelog ?? 'No note was left with it.'),
      h('p', { class: 'hint' }, time(version.created_at), names.length > 0 && `, also named ${names.join(', ')}`)),
    h('div', { class: 'actions' }, nameIt, restore, makeLive)),
    live && !isLive && h('details', { open: true }, h('summary', {}, `Compared with version ${live.version}, which is live`), changeList(live.definition, version.definition)),
    h('h3', {}, 'Instructions'), h('pre', { class: 'prose' }, version.definition.instructions),
    h('details', {}, h('summary', {}, 'The whole definition'), h('pre', {}, JSON.stringify(version.definition, null, 2)))));
  }

  // --- the draft ----------------------------------------------------------------------------------------
  const live = agent.production_version ? await versionOf(agent.production_version) : null;
  let saved = agent.draft ?? null;
  let form;
  let asked = 0;
  let timer;
  let raw = null;
  const status = h('div', { class: 'status', role: 'status' });
  const save = button('Save draft', () => doing(save, () => store()));
  const publish = button('Publish', () => publishDraft(), 'primary');
  const holder = h('div', {});
  const rawSwitch = button('Edit as JSON', () => toggleRaw(), 'quiet');

  const current = () => {
    if (!raw) return form.value();
    try { return JSON.parse(raw.value); } catch { return null; }
  };
  let stopped = false; // something keeps it from being published
  const label = () => (dirty ? 'Not saved' : !saved ? 'Empty' : published(saved) ? `Same as version ${latest.version}` : stopped ? 'Not ready yet' : 'Ready to publish');

  function draw(definition) {
    form = definitionForm(definition, catalogue, edited);
    raw = null;
    rawSwitch.textContent = 'Edit as JSON';
    fill(holder, form.node);
  }
  function toggleRaw() {
    if (raw) {
      const definition = current();
      if (!definition || typeof definition !== 'object' || !Array.isArray(definition.tools) || typeof definition.limits !== 'object') {
        toast('This cannot be shown as a form: it must be JSON with tools and limits', 'bad'); return;
      }
      draw(definition);
    } else {
      raw = h('textarea', { class: 'code', rows: 36, spellcheck: 'false', 'aria-label': 'The definition as JSON', oninput: edited,
        value: JSON.stringify(form.value(), null, 2) });
      rawSwitch.textContent = 'Back to the form';
      fill(holder, raw);
    }
    void check();
  }
  function edited() {
    const now = current();
    dirty = !now || !same(now, saved) || Boolean(form.unreadable());
    drawRail(label());
    clearTimeout(timer);
    timer = setTimeout(() => void check(), 500);
  }

  // Asks the service whether this could be published. Only the answer to the latest question is shown
  async function check() {
    const mine = asked += 1;
    const definition = current();
    const own = raw && !definition ? { field: 'definition', problem: 'This is not JSON yet' } : form.unreadable();
    let problems = own ? [own] : [];
    if (!own) {
      try { ({ problems } = await api.post('/admin/agents/validate', { definition })); } catch (error) {
        if (error.name !== 'AbortError' && mine === asked) fill(status, h('p', { class: 'problem' }, `Could not check the draft: ${explain(error)}`));
        return null;
      }
    }
    if (mine !== asked) return null;
    const jumps = raw ? problems : form.showProblems(problems);
    stopped = problems.length > 0;
    const nothingNew = !stopped && published(definition);
    publish.disabled = stopped || nothingNew;
    drawRail(label());
    fill(status, nothingNew ? h('p', { class: 'hint' }, `This is version ${latest.version}${latest.version === agent.production_version
      ? ', which answers now. Change something to publish the next one.' : '. To use it again, open that version and make it live.'}`)
      : problems.length === 0 ? h('p', { class: 'fine' }, 'Nothing stops this from being published.')
      : [h('p', { class: 'problem' }, problems.length === 1 ? 'One thing stops this from being published:' : `${problems.length} things stop this from being published:`),
        h('ul', {}, jumps.map((p) => h('li', {}, p.go ? button(p.label, p.go, 'quiet') : h('strong', {}, p.label ?? p.field), ` ${p.problem}`)))]);
    return problems;
  }

  async function store(force = false) {
    const definition = current();
    if (!definition || form.unreadable()) throw new ApiError(0, { title: 'This is not JSON yet, so it cannot be saved' });
    try {
      const next = await api.patch(base, { definition, ...(!force && agent.draft_updated_at && { unchanged_since: agent.draft_updated_at }) });
      agent = { ...agent, draft: next.draft, draft_updated_at: next.draft_updated_at };
    } catch (error) {
      if (error.code !== 'DRAFT_CHANGED') {
        if (error.errors?.length) { if (!raw) form.showProblems(error.errors); await check(); }
        throw error;
      }
      const over = await ask({ title: 'Somebody else saved this draft', confirm: 'Save mine over theirs', danger: true,
        body: [h('p', {}, 'It changed after you opened it. Saving now replaces their version with yours. To keep theirs, cancel and reload the page.')] });
      return over ? store(true) : false;
    }
    saved = agent.draft;
    // The service fills in what was left out: that is the draft now
    if (!raw) draw(saved);
    dirty = false;
    drawRail(label());
    toast('Draft saved');
    await check();
    return true;
  }

  async function publishDraft() {
    const ready = await doing(publish, async () => {
      if (dirty || !saved) { if (!await store()) return false; }
      const problems = await check();
      return problems !== null && problems.length === 0;
    });
    if (!ready) return;
    const next = (versions[0]?.version ?? 0) + 1;
    const done = await ask({ title: `Publish version ${next}`, confirm: `Publish version ${next}`,
      body: [h('p', {}, 'It answers new messages at once. An answer already under way is finished by the version it started with.'),
        field('What changed', h('textarea', { name: 'changelog', rows: 3, maxlength: 2000 }), { hint: 'For the next person who looks. Optional.' }),
        live && h('details', { open: true }, h('summary', {}, `Compared with version ${live.version}`), changeList(live.definition, saved))],
      act: ({ changelog }) => api.post(`${base}/publish`, { changelog: changelog.trim() || null }) });
    if (done) { dirty = false; toast(`Version ${done.result.version} is live`); go(link(api.tenant, 'agents', slug), true); }
  }

  leaving(() => dirty);
  const start = saved ?? live?.definition ?? starter(catalogue);
  draw(start);
  dirty = false;
  drawRail(label());
  fill(body, h('div', { class: 'bar' }, status, h('div', { class: 'actions' }, rawSwitch, save, publish)), holder);
  await check();
}
