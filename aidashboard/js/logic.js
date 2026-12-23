// What the dashboard works out for itself: no DOM and no network, so it is tested with node alone
// (tests/dashboard/logic.test.mjs).

export const clone = (value) => structuredClone(value);

export const get = (object, path) => path.split('.').reduce((at, key) => at?.[key], object);

// Sets a value by path. `undefined` removes the key, which leaves the field to the service's default.
export function set(object, path, value) {
  const keys = path.split('.');
  const last = keys.pop();
  let at = object;
  for (const key of keys) at = at[key] ??= {};
  if (value === undefined) delete at[last];
  else at[last] = value;
  return object;
}

const plain = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
const sorted = (value) => {
  if (Array.isArray(value)) return value.map(sorted);
  if (!plain(value)) return value;
  return Object.fromEntries(Object.keys(value).sort().map((key) => [key, sorted(value[key])]));
};
export const same = (a, b) => JSON.stringify(sorted(a)) === JSON.stringify(sorted(b));

// Every place two definitions differ: [{ field, before, after }]
export function changes(before, after, at = '') {
  if (plain(before) && plain(after)) {
    return [...new Set([...Object.keys(before), ...Object.keys(after)])]
      .flatMap((key) => changes(before[key], after[key], at ? `${at}.${key}` : key));
  }
  return same(before, after) ? [] : [{ field: at, before, after }];
}

// The control a problem belongs to: its own field, or the nearest one above it that has a control
export function fieldFor(problem, fields) {
  const parts = problem.split('.');
  while (parts.length) {
    const name = parts.join('.');
    if (fields.has(name)) return name;
    parts.pop();
  }
  return null;
}

// An agent's short name, from what a person calls it (the service: ^[a-z][a-z0-9-]{1,62}$)
export function slugify(name) {
  return name.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^[^a-z]+/, '').slice(0, 63).replace(/-+$/, '');
}

// Which of the approvals an agent may ask for: never less than the tool needs by itself
export const approvalsFrom = (order, needs) => order.slice(Math.max(order.indexOf(needs), 0));

// A workspace always has the same colour. No reds among them: red means something went wrong
const HUES = [255, 160, 310, 215, 130, 285, 190, 340];
export function hueOf(id) {
  let sum = 0;
  for (const letter of id) sum = (sum * 31 + letter.charCodeAt(0)) >>> 0;
  return HUES[sum % HUES.length];
}

// Server-sent events out of a text that arrives in pieces. Returns the frames that are complete.
export function sse() {
  let rest = '';
  return (text) => {
    rest += text.replace(/\r/g, '');
    const frames = rest.split('\n\n');
    rest = frames.pop();
    return frames.map((frame) => {
      const event = { type: 'message', id: null, data: {} };
      const data = [];
      for (const line of frame.split('\n')) {
        const cut = line.indexOf(':');
        if (cut < 1) continue; // a comment, or nothing
        const name = line.slice(0, cut);
        const value = line.slice(cut + 1).replace(/^ /, '');
        if (name === 'event') event.type = value;
        else if (name === 'id') event.id = value;
        else if (name === 'data') data.push(value);
      }
      if (data.length) { try { event.data = JSON.parse(data.join('\n')); } catch { event.data = {}; } }
      return data.length || event.id ? event : null;
    }).filter(Boolean);
  };
}

export const quietRun = () => ({ state: 'idle', text: '', notes: [], reason: null });

const NOTES = {
  'tool.completed': (p) => `${p.ok ? 'Used' : 'Tried'} ${p.tool}${p.ok ? '' : ', and it failed'}`,
  'tool.denied': (p) => `${p.tool} did not run: ${p.reason}`,
  'task.classified': (p) => `Sorted as ${p.category}, answered by ${p.profile}`,
  'model.downgraded': (p) => `Over a soft limit, so ${p.profile} answered`,
  'budget.warning': (p) => (p.hard ? 'A budget is used up' : 'A soft budget limit was passed'),
  'context.trimmed': () => 'Left out older text to fit the context limit',
  'guardrail.applied': (p) => `Safety check applied: ${String(p.check).replaceAll('_', ' ')}`,
  'answer.misshapen': (p) => `The answer did not fit the shape${p.again ? ', asked again' : ''}`,
  'answer.uncited': () => 'The answer named none of the documents found',
};

// One event of a conversation, folded into what its latest run looks like. The stream is replayed from its
// first event on every connection, so this must give the same result for the same events every time.
export function fold(run, { type, data }) {
  if (type === 'run.started') {
    // A later attempt is the same run going on, after an approval or on another instance
    const goesOn = (data.attempt ?? 1) > 1;
    return { ...quietRun(), state: 'answering', notes: goesOn ? run.notes : [] };
  }
  if (type === 'message.delta') return { ...run, state: 'answering', text: run.text + (data.text ?? '') };
  if (type === 'message.retracted') return { ...run, text: '' };
  if (type === 'message.completed') return { ...run, text: '', said: data };
  if (type === 'approval.requested') return { ...run, state: 'waiting', text: '' };
  if (type === 'run.completed') return { ...run, state: 'idle', text: '' };
  if (type === 'run.cancelled') return { ...run, state: 'cancelled', text: '' };
  if (type === 'run.failed') return { ...run, state: 'failed', text: '', reason: data.reason ?? null };
  const note = NOTES[type]?.(data);
  return note ? { ...run, notes: [...run.notes, note] } : run;
}

// Where the address points: #/t/<workspace>/<page>/<rest...>
export function route(hash) {
  const [mark, tenant, page, ...rest] = hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);
  return mark === 't' && tenant ? { tenant, page: page || 'agents', rest } : { tenant: null, page: null, rest: [] };
}
export const link = (tenant, ...parts) => `#/${['t', tenant, ...parts].map(encodeURIComponent).join('/')}`;
