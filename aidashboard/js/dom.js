// Small helpers to make elements. Text always goes in as text: nothing here, or anywhere in the dashboard,
// turns a string into markup, whatever an agent or a colleague wrote.

export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props ?? {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
    else if (name === 'class') node.className = value;
    else if (name === 'data') Object.assign(node.dataset, value);
    else if (['value', 'checked', 'disabled', 'hidden', 'selected', 'indeterminate'].includes(name)) node[name] = value;
    else node.setAttribute(name, value === true ? '' : value);
  }
  node.append(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

export const fill = (node, ...children) => {
  node.replaceChildren(...children.flat(Infinity).filter(Boolean));
  return node;
};

const when = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
export const time = (at) => (at ? h('time', { datetime: at, title: at }, when.format(new Date(at))) : 'not yet');
export const seconds = (ms) => (ms === null || ms === undefined ? '' : `${(ms / 1000).toFixed(1)} s`);
export const count = (value) => Number(value).toLocaleString();
// Money is a decimal string of the ledger and stays one: a float would round what it must not. Only the
// zeros behind the last digit go, and two decimals are kept
export function money(value) {
  const [whole, part = ''] = String(value).split('.');
  return `$${whole}.${part.replace(/0+$/, '').padEnd(2, '0')}`;
}
export const words = (code) => {
  const text = String(code).replaceAll('_', ' ').toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
};
export const APPROVAL = { NONE: 'No approval', USER_CONFIRM: 'The person confirms', STAFF_APPROVAL: 'A colleague approves' };

const TONE = { COMPLETED: 'good', APPROVED: 'good', ACTIVE: 'good', OK: 'good', FAILED: 'bad', REJECTED: 'bad',
  ERROR: 'bad', WAITING_APPROVAL: 'wait', PENDING: 'wait', RUNNING: 'busy', QUEUED: 'busy', RESUMING: 'busy' };
export const badge = (status, tone) => h('span', { class: `badge ${tone ?? TONE[status] ?? ''}` }, words(status));

export function table(caption, headings, rows) {
  return h('div', { class: 'scroll', tabindex: 0, role: 'region', 'aria-label': caption },
    h('table', {}, h('caption', { class: 'hush' }, caption),
      h('thead', {}, h('tr', {}, headings.map((name) => {
        const right = name.startsWith('>');
        return h('th', { scope: 'col', class: right ? 'num' : null }, right ? name.slice(1) : name);
      }))),
      h('tbody', {}, rows.map((cells) => h('tr', {}, cells.map((cell, at) =>
        h('td', { class: headings[at].startsWith('>') ? 'num' : null }, cell ?? '')))))));
}

export const empty = (title, text, ...actions) =>
  h('div', { class: 'empty' }, h('h2', {}, title), h('p', {}, text), actions);

export const button = (label, onclick, kind = '', props = {}) =>
  h('button', { type: 'button', class: kind, onclick, ...props }, label);

export function toast(text, tone = 'good') {
  const note = h('p', { class: `toast ${tone}` }, text);
  document.getElementById('toasts').append(note);
  setTimeout(() => note.remove(), tone === 'bad' ? 9000 : 4500);
}

const HINT = {
  FORBIDDEN: 'You do not have permission for this in this workspace.',
  RUNS_DISABLED: 'Answering is switched off for the whole installation right now.',
};
export function explain(error) {
  const text = HINT[error.code] ?? error.message;
  return error.requestId ? `${text} (request ${error.requestId.slice(0, 8)})` : text;
}

// Runs what a button does: one press at a time, and a failure is said, not lost
export async function doing(control, act) {
  if (control) control.disabled = true;
  try { return await act(); } catch (error) {
    if (error.name !== 'AbortError') toast(explain(error), 'bad');
    return undefined;
  } finally { if (control) control.disabled = false; }
}

// A dialog that answers with what the form held, or null when it was left. `act` may refuse by throwing:
// the dialog then stays open and says why
export function ask({ title, body = [], confirm, danger = false, act = async () => {} }) {
  return new Promise((resolve) => {
    const problem = h('p', { class: 'problem', role: 'alert' });
    const go = h('button', { class: danger ? 'danger' : 'primary' }, confirm);
    const form = h('form', { novalidate: false }, h('h2', { id: 'dialog-title' }, title), body, problem,
      h('div', { class: 'actions' }, button('Cancel', () => dialog.close()), go));
    const dialog = h('dialog', { 'aria-labelledby': 'dialog-title' }, form);
    let answer = null;
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      go.disabled = true;
      problem.textContent = '';
      const given = Object.fromEntries(new FormData(form));
      try { answer = { given, result: await act(given) }; dialog.close(); } catch (error) {
        problem.textContent = [explain(error), ...(error.errors ?? []).map((e) => `${e.field}: ${e.problem}`)].join('\n');
      }
      go.disabled = false;
    });
    dialog.addEventListener('close', () => { dialog.remove(); resolve(answer); });
    document.body.append(dialog);
    dialog.showModal();
  });
}

let ids = 0;
export function field(label, control, { hint, name } = {}) {
  control.id ||= `f${ids += 1}`;
  const note = h('p', { class: 'field-problem', id: `${control.id}-p` });
  const help = hint ? h('p', { class: 'hint', id: `${control.id}-h` }, hint) : null;
  control.setAttribute('aria-describedby', [help?.id, note.id].filter(Boolean).join(' '));
  return h('div', { class: 'field', data: name ? { field: name } : {} },
    h('label', { for: control.id }, label), control, help, note);
}

export const select = (options, value, props = {}) =>
  h('select', props, options.map(([key, text]) => h('option', { value: key, selected: key === value }, text)));

// A list that asks for its next page: `load(last)` gives rows, `show(rows)` puts them in the page
export async function paged(size, load, show) {
  const more = button('Show more', () => doing(more, next));
  let last = null;
  async function next() {
    const rows = await load(last);
    show(rows);
    last = rows.at(-1) ?? last;
    more.hidden = rows.length < size;
    return rows;
  }
  const first = await next();
  return { first, more };
}
