import { client, onSignedOut, session as readSession, signIn, signOut, workspaces } from './api.js';
import { agentPage, agentsPage } from './agents.js';
import { auditPage, costsPage, decisionsPage, keysPage, knowledgePage, peoplePage, runsPage } from './activity.js';
import { approvalsPage, chatPage, memoryPage } from './chat.js';
import { ask, badge, button, doing, empty, explain, field, fill, h, select, toast, words } from './dom.js';
import { hueOf, link, route } from './logic.js';

const PAGES = [
  // page, name in the menu, needs an administrator, what draws it
  ['agents', 'Agents', true, (at) => (at.rest[0] ? agentPage(at) : agentsPage(at))],
  ['chat', 'Conversations', false, chatPage],
  ['approvals', 'Approvals', false, approvalsPage],
  ['memory', 'Your memory', false, memoryPage],
  ['runs', 'Runs', true, runsPage],
  ['costs', 'Costs and limits', true, costsPage],
  ['knowledge', 'Knowledge', true, knowledgePage],
  ['keys', 'Model keys', true, keysPage],
  ['people', 'People', true, peoplePage],
  ['audit', 'Audit', true, auditPage],
  ['decisions', null, true, decisionsPage],
];

const app = document.getElementById('app');
let me = null;          // who is signed in
let mine = [];          // the workspaces they belong to
let open = null;        // the workspace that is open: { id, api, admin, names }
let opening = null;     // AbortController of the workspace that is being opened, or is open
let showing = null;     // AbortController of the page that is shown
let unsaved = () => false;
let shownHash = '';

// --- signing in -------------------------------------------------------------------------------------------

function signInPage(text = '') {
  leaveWorkspace();
  me = null;
  document.title = 'Sign in, AI agents';
  const problem = h('p', { class: 'problem', role: 'alert' }, text);
  const go = h('button', { class: 'primary' }, 'Sign in');
  const form = h('form', { class: 'sign-in', onsubmit: async (event) => {
    event.preventDefault();
    go.disabled = true;
    problem.textContent = '';
    const { username, password } = Object.fromEntries(new FormData(form));
    try { me = await signIn(username, password); form.reset(); await enter(); } catch (error) {
      problem.textContent = error.status === 401 ? 'The e-mail address or password is not right.'
        : error.status === 429 ? 'Too many attempts. Wait a minute and try again.' : explain(error);
    }
    go.disabled = false;
  } }, h('h1', {}, 'AI agents'), h('p', { class: 'about' }, 'Make, publish and watch the agents of your workspaces.'),
  field('E-mail', h('input', { name: 'username', type: 'email', autocomplete: 'username', required: true })),
  field('Password', h('input', { name: 'password', type: 'password', autocomplete: 'current-password', required: true })), problem, go);
  fill(app, h('main', { id: 'main', class: 'door' }, form));
}

async function enter() {
  mine = (await workspaces()).filter((one) => one.status === 'ACTIVE');
  await navigate();
}

// --- a workspace ------------------------------------------------------------------------------------------

function leaveWorkspace() {
  showing?.abort();
  opening?.abort(); // nothing asked for in this workspace is waited for any longer
  open = null;
  unsaved = () => false;
}

async function openWorkspace(id) {
  leaveWorkspace();
  const stop = opening = new AbortController();
  const api = client(id, stop.signal);
  // The role in the list is for reading. What this person may do is the agent service's to say
  let admin = true;
  try { await api.get('/admin/catalogue'); } catch (error) {
    if (error.status !== 403) throw error;
    admin = false;
    await api.get('/agents'); // refused as well: no use of agents here at all
  }
  // Somebody chose another workspace meanwhile: this one must not open over it
  stop.signal.throwIfAborted();
  let asked = null;
  const names = () => asked ??= api.people().catch((error) => {
    if (error.name === 'AbortError') throw error;
    return []; // names are a kindness: without them ids are shown
  }).then((people) => {
    const by = new Map(people.map((p) => [p.userId, p.displayName ?? p.email]));
    return Object.assign((user) => by.get(user) ?? `${user.slice(0, 8)}…`, { all: people });
  });
  open = { id, api, admin, names };
}

function shell(at) {
  const here = mine.find((one) => one.tenantId === open.id);
  document.documentElement.style.setProperty('--hue', hueOf(open.id));
  const pick = select(mine.map((one) => [one.tenantId, one.name]), open.id, { id: 'workspace',
    onchange: (event) => { const to = event.target.value; event.target.value = open.id; void go(link(to)); } });
  const out = button('Sign out', () => doing(out, async () => {
    if (!await mayLeave()) return;
    await signOut();
    history.replaceState(null, '', location.pathname);
    signInPage();
  }), 'quiet');
  const items = PAGES.filter(([, name, admin]) => name && (open.admin || !admin));
  const main = h('main', { id: 'main', tabindex: -1 });
  fill(app, h('div', { class: 'shell' }, h('aside', {},
    h('div', { class: 'workspace' }, h('label', { for: 'workspace' }, 'Workspace'), pick, here && h('span', { class: 'hint' }, words(here.role))),
    h('nav', { 'aria-label': 'Main' }, items.map(([key, name]) => h('a', { href: link(open.id, key), 'aria-current': key === at.page || (key === 'approvals' && at.page === 'decisions') ? 'page' : null }, name))),
    h('div', { class: 'who' }, h('span', {}, me.user?.name || me.user?.email || ''), out)), main));
  return main;
}

async function mayLeave() {
  if (!unsaved()) return true;
  return Boolean(await ask({ title: 'Leave without saving?', confirm: 'Leave without saving', danger: true, body: [h('p', {}, 'The draft has changes that are not saved.')] }));
}

// Goes to an address. `again` draws the page anew even when it is the one that is shown
async function go(hash, again = false) {
  if (!await mayLeave()) return;
  unsaved = () => false;
  if (location.hash === hash) { if (again) await navigate(); return; }
  location.hash = hash; // the page is drawn by hashchange
}

async function navigate() {
  let at = route(location.hash);
  shownHash = location.hash;
  showing?.abort();
  const mineNow = showing = new AbortController();
  if (!mine.length) {
    leaveWorkspace();
    fill(app, h('main', { id: 'main', class: 'door' }, empty('You belong to no workspace', 'Ask an administrator of a workspace to add you, then sign in again.',
      button('Sign out', async () => { await signOut(); signInPage(); }))));
    return;
  }
  // An address with no workspace, or with one this person does not belong to
  if (!mine.some((one) => one.tenantId === at.tenant)) {
    if (at.tenant) toast('You do not belong to that workspace, so another one was opened', 'bad');
    at = { tenant: mine[0].tenantId, page: 'agents', rest: [] };
    history.replaceState(null, '', link(at.tenant));
    shownHash = location.hash;
  }
  try {
    if (open?.id !== at.tenant) await openWorkspace(at.tenant);
    if (mineNow.signal.aborted && showing !== mineNow) return;
    showing = mineNow.signal.aborted ? new AbortController() : mineNow;
    let page = PAGES.find(([key]) => key === at.page);
    if (!page || (page[2] && !open.admin)) { page = PAGES.find(([key]) => key === (open.admin ? 'agents' : 'chat')); at = { ...at, page: page[0], rest: [] }; }
    const main = shell(at);
    const workspace = mine.find((one) => one.tenantId === open.id)?.name;
    document.title = `${page[1] ?? 'Approvals'}, ${workspace}`;
    // What a page asks for ends with the page. It draws into its own element, so a slow answer of a page
    // that was left can never appear in the one after it
    await page[3]({ api: open.api.within(showing.signal), main, admin: open.admin, names: open.names, session: me, rest: at.rest,
      go: (hash, again) => void go(hash, again), refresh: () => void go(location.hash, true), leaving: (test) => { unsaved = test; } });
    main.focus({ preventScroll: true });
  } catch (error) {
    if (error.name === 'AbortError' || !me) return;
    const main = open ? document.getElementById('main') : fill(app, h('main', { class: 'door', id: 'main' })).firstChild;
    const others = !open && h('ul', { class: 'plain' }, mine.map((one) => h('li', {}, h('a', { href: link(one.tenantId) }, one.name), badge(one.role))));
    fill(main, empty(error.status === 404 ? 'This is not in the workspace' : 'This could not be opened', explain(error), button('Try again', () => void navigate())), others);
  }
}

window.addEventListener('hashchange', async () => {
  if (location.hash === shownHash || !me) return;
  if (unsaved()) {
    const wanted = location.hash;
    history.replaceState(null, '', shownHash); // stay here until the person has said so
    if (!await mayLeave()) return;
    unsaved = () => false;
    history.pushState(null, '', wanted);
  }
  await navigate();
});
window.addEventListener('beforeunload', (event) => { if (unsaved()) event.preventDefault(); });
onSignedOut(() => { if (me) signInPage('You were signed out. Sign in to go on.'); });

try {
  me = await readSession();
  if (me.authenticated) await enter(); else signInPage();
} catch (error) {
  signInPage(error.status === 404 ? 'Signing in is not available at this address.' : explain(error));
}
