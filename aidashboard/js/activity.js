// What an administrator looks at. The service gives names, times and figures here, never what was said.
import { APPROVAL, ask, badge, button, count, doing, empty, field, fill, h, money, paged, seconds, select, table, time, toast, words } from './dom.js';
import { allAgents } from './agents.js';
import { link } from './logic.js';

const page = (title, about, ...actions) => h('header', { class: 'page' },
  h('div', {}, h('h1', {}, title), about && h('p', { class: 'about' }, about)), h('div', { class: 'actions' }, actions));
const next = (last) => (last ? { before: last.created_at, before_id: last.id } : {});
const RUNS = ['QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'RESUMING', 'COMPLETED', 'FAILED', 'CANCELLED'];

// Rows are added to a table that is already in the page
async function growing(main, head, caption, headings, size, load, cells, nothing) {
  const place = h('div', {});
  const rows = [];
  const { first, more } = await paged(size, load, (found) => {
    rows.push(...found);
    fill(place, rows.length ? table(caption, headings, rows.map(cells)) : nothing);
  });
  fill(main, head, place, first.length > 0 && more);
}

export async function runsPage({ api, main, go, names, rest: [first, second] }) {
  if (first && /^[0-9a-f]{8}-/.test(first)) return runPage({ api, main, names, id: first });
  const [status, agent] = [first === 'any' ? '' : first ?? '', second ?? ''];
  const [agents, who] = await Promise.all([allAgents(api), names()]);
  const show = (s, a) => go(link(api.tenant, 'runs', ...(a ? [s || 'any', a] : s ? [s] : [])));
  const head = [page('Runs', 'One run is one message being answered.'), h('div', { class: 'filters' },
    field('State', select([['', 'Any'], ...RUNS.map((s) => [s, words(s)])], status, { onchange: (e) => show(e.target.value, agent) })),
    field('Agent', select([['', 'Any'], ...agents.map((a) => [a.slug, a.name])], agent, { onchange: (e) => show(status, e.target.value) })))];
  return growing(main, head, 'Runs, newest first', ['Started', 'Agent', 'State', 'Person', '>Time', '>Model calls', '>Cost'], 50,
    (last) => api.get('/admin/runs', { limit: 50, status, agent, ...next(last) }),
    (run) => [h('a', { href: link(api.tenant, 'runs', run.id) }, time(run.created_at)),
      `${run.agent ?? 'unknown'}${run.agent_version ? `, version ${run.agent_version}` : ''}${run.kind === 'CLOSE' ? ' (summary)' : ''}`,
      h('div', {}, badge(run.status), run.reason && h('div', { class: 'hint' }, run.reason)), who(run.user_id), seconds(run.executing_ms), count(run.model_attempts), money(run.cost)],
    empty('No runs', status || agent ? 'None match. Choose Any to see all of them.' : 'They appear when somebody talks to an agent.'));
}

async function runPage({ api, main, names, id }) {
  const [run, who] = await Promise.all([api.get(`/admin/runs/${id}`), names()]);
  const facts = [['Agent', `${run.agent ?? 'unknown'}${run.agent_version ? `, version ${run.agent_version}` : ''}`], ['Person', who(run.user_id)],
    ['Started', time(run.created_at)], ['Finished', time(run.finished_at)], ['Working time', seconds(run.executing_ms)], ['Cost', money(run.cost)],
    run.trace_id && ['Trace', h('code', {}, run.trace_id)]].filter(Boolean);
  fill(main, h('a', { class: 'back', href: link(api.tenant, 'runs') }, 'All runs'),
    h('header', { class: 'page' }, h('div', {}, h('h1', {}, 'Run'), h('p', {}, badge(run.status), run.reason && ` ${run.reason}`))),
    h('dl', { class: 'facts' }, facts.map(([term, value]) => h('div', {}, h('dt', {}, term), h('dd', {}, value)))),
    h('section', {}, h('h2', {}, 'Steps'), h('ol', { class: 'steps' }, run.steps.map((step) => h('li', {}, h('span', {}, words(step.type.replaceAll('.', ' '))),
      step.about && h('strong', {}, ` ${step.about}`), h('span', { class: 'hint' }, ` ${seconds(new Date(step.at) - new Date(run.created_at))}`))))),
    h('section', {}, h('h2', {}, 'Model calls'), run.attempts.length ? table('Model calls of this run', ['Step', 'Model', 'Outcome', '>Read', '>Written', '>Took', '>Cost'],
      run.attempts.map((a) => [words(a.node), `${a.model}${a.own_key ? ', your key' : ''}`, h('div', {}, badge(a.status), a.error && h('div', { class: 'hint' }, a.error)),
        count(a.input_tokens), count(a.output_tokens), seconds(a.latency_ms), money(a.cost)])) : h('p', { class: 'hint' }, 'None.')),
    run.tools.length > 0 && h('section', {}, h('h2', {}, 'Tools that changed something'), table('Tools', ['Tool', 'When'], run.tools.map((t) => [t.tool, time(t.at)]))),
    run.approvals.length > 0 && h('section', {}, h('h2', {}, 'Approvals'), decisions(run.approvals, who, api)));
}

const decisions = (rows, who, api) => table('Approvals', ['Asked', 'Tool', 'Who agrees', 'State', 'Asked by', 'Decided by', 'Run'], rows.map((a) => decision(a, who, api)));
const decision = (a, who, api) => [time(a.created_at), a.tool, APPROVAL[a.mode] ?? a.mode, badge(a.status), who(a.requester_id), a.reviewer_id ? who(a.reviewer_id) : '',
  h('a', { href: link(api.tenant, 'runs', a.run_id) }, 'See run')];

export async function decisionsPage({ api, main, go, names, rest: [status = ''] }) {
  const who = await names();
  const states = ['PENDING', 'APPROVED', 'REJECTED', 'EXPIRED', 'SUPERSEDED', 'CANCELLED'];
  const head = [page('Approval history', 'Everything an agent asked permission for in this workspace.', h('a', { class: 'button', href: link(api.tenant, 'approvals') }, 'Waiting for you')),
    h('div', { class: 'filters' }, field('State', select([['', 'Any'], ...states.map((s) => [s, words(s)])], status, { onchange: (e) => go(link(api.tenant, 'decisions', ...(e.target.value ? [e.target.value] : []))) })))];
  return growing(main, head, 'Approvals, newest first', ['Asked', 'Tool', 'Who agrees', 'State', 'Asked by', 'Decided by', 'Run'], 50,
    (last) => api.get('/admin/approvals', { limit: 50, status, ...next(last) }), (a) => decision(a, who, api),
    empty('Nothing was asked for', 'An agent asks when it uses a tool that changes something.'));
}

export async function auditPage({ api, main, names }) {
  const who = await names();
  return growing(main, page('Audit', 'Who changed what. These records cannot be edited or removed.'), 'Recorded actions, newest first', ['When', 'What', 'Who', 'Details'], 100,
    (last) => api.get('/admin/audit', { limit: 100, ...next(last) }),
    (e) => [time(e.created_at), words(e.action.replaceAll('.', ' ')), e.actor_user_id ? who(e.actor_user_id) : 'The service',
      Object.entries(e.details).map(([key, value]) => `${words(key)}: ${value}`).join(', ')],
    empty('Nothing recorded yet', 'Publishing, approvals, limits and erased memory are recorded here.'));
}

export async function costsPage({ api, main, go, names, session, refresh, rest: [given] }) {
  const days = [1, 7, 30, 90].includes(Number(given)) ? Number(given) : 7;
  const [report, budgets, who] = await Promise.all([api.get('/admin/costs', { days }), api.get('/admin/budgets'), names()]);
  const people = who.all;
  const amount = (name, label, value, hint, required) => field(label, h('input', { name, inputmode: 'decimal', pattern: '\\d+(\\.\\d{1,8})?', value: value ?? '', required, autocomplete: 'off' }), { hint });
  const limit = async (title, path, now, person) => {
    const done = await ask({ title, confirm: 'Save limit', body: [
      person && field('For', select([['', 'Everybody in this workspace'], ...people.map((p) => [p.userId, p.displayName ?? p.email])], '', { name: 'user_id' })),
      amount('hard_limit', 'Stop at, in US dollars a day', now.hard_limit, 'Answers are refused past this.', true),
      amount('soft_limit', 'Warn at, in US dollars a day', now.soft_limit, 'Past this the cheaper profile answers. Empty for no warning.')],
    act: ({ hard_limit, soft_limit, user_id }) => api.put(path, { hard_limit, soft_limit: soft_limit || null, ...(user_id && { user_id }) }) });
    if (done) { toast('Limit saved'); refresh(); }
  };
  const line = (label, now, action) => h('div', { class: 'limit' }, h('div', {}, h('strong', {}, label), h('p', { class: 'hint' },
    `Stops at ${money(now.hard_limit)}${now.soft_limit ? `, warns at ${money(now.soft_limit)}` : ''} a day. ${now.own ? 'Set for this workspace.' : 'The default of the platform.'}`)), action);
  const used = Math.min(Number(report.spent_today) / Math.max(Number(report.hard_limit), 1e-9), 1);
  fill(main, page('Costs and limits', 'A day runs from midnight to midnight UTC.'),
    h('section', { class: 'today' }, h('p', {}, h('strong', { class: 'big' }, money(report.spent_today)), ` of ${money(report.hard_limit)} used today`),
      h('meter', { min: 0, max: 1, low: 0.7, high: 0.9, optimum: 0, value: used, 'aria-label': 'Part of the daily limit that is used' }),
      h('p', { class: report.over_limit_projected ? 'problem' : 'hint' }, `At this rate the day ends at ${money(report.projected_today)}${report.over_limit_projected ? ', over the limit' : ''}. ${money(budgets.on_hold)} is held for answers under way.`)),
    h('section', {}, h('h2', {}, 'Limits'),
      line('The whole workspace', budgets.tenant, session.platformAdmin
        ? button('Change', () => limit('Limit of the workspace', `/admin/tenants/${api.tenant}/budget`, budgets.tenant))
        : h('span', { class: 'hint' }, 'Set by the platform')),
      line('Each person', budgets.user, button('Change', () => limit('Limit of a person', '/admin/budgets/user', budgets.user, true)))),
    h('div', { class: 'filters' }, field('Period', select([['1', 'Today'], ['7', '7 days'], ['30', '30 days'], ['90', '90 days']], String(days), { onchange: (e) => go(link(api.tenant, 'costs', e.target.value)) }))),
    report.by_day.length ? [h('section', {}, h('h2', {}, 'By model'), table('Costs per day, model and outcome', ['Day', 'Model', 'Outcome', 'Key', '>Calls', '>Read', '>From cache', '>Written', '>Cost'],
      report.by_day.map((r) => [r.day, r.model, badge(r.status), r.own_key ? 'Yours' : 'Platform', count(r.calls), count(r.input_tokens), count(r.cache_read_tokens), count(r.output_tokens), money(r.cost)]))),
    h('section', {}, h('h2', {}, 'By person'), table('Costs per person', ['Person', '>Runs', '>Model calls', '>Cost'],
      report.by_person.map((r) => [who(r.user_id), count(r.runs), count(r.calls), money(r.cost)])))]
      : empty('Nothing was spent', 'Costs appear when an agent has answered.'));
}

export async function keysPage({ api, main, refresh }) {
  const { enabled, providers, credentials, offered, held } = await api.get('/admin/model-credentials');
  const head = page('Model keys', 'Your own account at a model provider. Its models then answer this workspace on your key, and the provider bills you.');
  if (!enabled) {
    fill(main, head, empty('Own keys are switched off', 'This installation answers with the platform’s keys. Whoever runs the platform can switch own keys on.'));
    return;
  }
  const give = (provider) => async () => {
    const done = await ask({ title: `Key for ${provider}`, confirm: 'Save key',
      body: [field('Key', h('input', { name: 'key', type: 'password', required: true, minlength: 8, maxlength: 512, autocomplete: 'off', spellcheck: 'false' }),
        { hint: 'It is sent once and never shown again. It is not tried now: a wrong key shows as runs that fail.' })],
      act: ({ key }) => api.put(`/admin/model-credentials/${provider}`, { key }) });
    if (done) { toast('Key saved'); refresh(); }
  };
  const take = (provider) => async () => {
    const done = await ask({ title: `Remove the key for ${provider}?`, confirm: 'Remove key', danger: true,
      body: [h('p', {}, 'The platform’s key answers again from the next message on.')], act: () => api.del(`/admin/model-credentials/${provider}`) });
    if (done) { toast('Key removed'); refresh(); }
  };
  fill(main, head, held === null && h('p', { class: 'problem' }, 'The model gateway does not answer, so this may be out of date.'),
    providers.map((provider) => {
      const kept = credentials.find((c) => c.provider === provider);
      const has = held?.[provider]?.length ?? 0;
      const partly = kept && held && has < (offered[provider]?.length ?? 0);
      const left = !kept && has > 0;
      return h('div', { class: 'limit' }, h('div', {}, h('strong', {}, words(provider)), h('p', { class: 'hint' }, `Models: ${(offered[provider] ?? []).join(', ')}`),
        h('p', {}, kept ? ['Your key ends in ', h('code', {}, kept.key_hint), ', given ', time(kept.created_at)] : 'The platform’s key is used.'),
        partly && h('p', { class: 'problem' }, 'A model was added since. Give the key again so that it covers all of them.'),
        left && h('p', { class: 'problem' }, 'A removal did not finish. Remove the key again.')),
      h('div', { class: 'actions' }, button(kept ? 'Replace key' : 'Use my own key', give(provider)), (kept || left) && button('Remove', take(provider))));
    }));
}

export async function knowledgePage({ api, main }) {
  const { provider, configured, sources } = await api.get('/admin/knowledge-sources');
  fill(main, page('Knowledge', 'The documents agents of this workspace can search.'),
    !configured && h('p', { class: 'problem' }, `No knowledge base is connected (${provider}), so agents cannot search right now.`),
    sources.length ? table('Document collections', ['Collection', 'Written for', 'Added'], sources.map((s) => [
      h('div', {}, s.name, s.provider !== provider && h('div', { class: 'hint' }, `Kept in ${s.provider}, which is not in use`)), s.audience === 'staff' ? 'Your own staff' : 'Customers', time(s.created_at)]))
      : empty('No documents yet', 'Whoever runs the platform adds documents for you with the command below. They cannot be uploaded here yet.'),
    h('details', {}, h('summary', {}, 'How documents are added'), h('pre', {}, `uv run tasks.py knowledge-ingest ${api.tenant} customer <file>...`)));
}

export async function peoplePage({ api, main, names }) {
  const who = await names();
  const erase = (person) => async () => {
    const name = person.displayName ?? person.email;
    const done = await ask({ title: `Erase what agents remember about ${name}?`, confirm: 'Erase memory', danger: true,
      body: [h('p', {}, 'Every fact and summary about this person in this workspace is erased for good. The audit records that you did it.')],
      act: () => api.del(`/admin/users/${person.userId}/memory`) });
    if (done) toast(`What was remembered about ${name} is erased`);
  };
  fill(main, page('People', 'Who can use the agents of this workspace. Members are managed in the agent dashboard.'),
    who.all.length ? table('People of this workspace', ['Name', 'E-mail', 'Role', ''], who.all.map((p) => [p.displayName ?? '', p.email ?? '', words(p.role), button('Erase memory', erase(p))]))
      : empty('The list of people is not available', 'Your role here may not include it.'));
}
