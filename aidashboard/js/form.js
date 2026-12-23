// The form for what an agent is. It edits a copy of the whole definition by path, so a field this form does
// not know (a newer release has one) is kept as it is. What may be chosen comes from GET /admin/catalogue;
// whether it is right is the service's to say (POST /admin/agents/validate), shown at the field it names.
import { APPROVAL, button, count, field, fill, h, select } from './dom.js';
import { approvalsFrom, clone, fieldFor, get, set } from './logic.js';

const LIMITS = [
  ['max_run_cost', 'Cost of one answer, in US dollars'],
  ['max_model_calls', 'Model calls for one answer'],
  ['max_tool_calls', 'Tool calls for one answer'],
  ['max_run_seconds', 'Seconds one answer may take'],
  ['max_input_chars', 'Characters in one message'],
  ['max_output_tokens', 'Tokens in one answer'],
  ['max_context_tokens', 'Tokens the model is given'],
  ['history_messages', 'Earlier messages it reads'],
];
const WORDING = [
  ['too_long', 'When a message is too long'],
  ['limit', 'When it runs out of steps, time or cost'],
  ['withheld', 'When it must not share something'],
  ['unsupported', 'When no document supports an answer'],
  ['budget', 'When the budget is used up'],
];

export function definitionForm(given, catalogue, onChange) {
  const definition = clone(given);
  const defaults = catalogue.definition_schema.$defs ?? {};
  const fields = new Map();
  const changed = () => onChange();

  const put = (path, value) => { set(definition, path, value); changed(); };
  const keep = (path, wrapped) => { fields.set(path, wrapped); return wrapped; };

  const text = (path, label, { rows, hint, max, required } = {}) => keep(path, field(label,
    h('textarea', { rows, maxlength: max, required, oninput: (e) => put(path, e.target.value), value: get(definition, path) ?? '' }),
    { hint, name: path }));

  // An empty number means "the default", so the field is left out of the definition
  const number = (path, label, { hint, min = 0, max, step = 1, decimal = false } = {}) => keep(path, field(label,
    h('input', { type: decimal ? 'text' : 'number', inputmode: 'decimal', min, max, step: decimal ? null : step,
      value: get(definition, path) ?? '',
      oninput: (e) => {
        const typed = e.target.value.trim();
        put(path, typed === '' ? undefined : decimal ? typed : Number(typed));
      } }), { hint, name: path }));

  const choice = (path, label, options, { hint } = {}) => keep(path, field(label,
    select(options, get(definition, path) ?? options[0][0], { onchange: (e) => put(path, e.target.value) }),
    { hint, name: path }));

  const tick = (path, label, hint) => {
    const box = h('input', { type: 'checkbox', checked: Boolean(get(definition, path)), onchange: (e) => put(path, e.target.checked) });
    return keep(path, h('div', { class: 'field tick', data: { field: path } },
      h('label', {}, box, h('span', {}, label)), hint && h('p', { class: 'hint' }, hint), h('p', { class: 'field-problem' })));
  };

  const section = (title, about, ...inside) =>
    h('fieldset', {}, h('legend', {}, title), about && h('p', { class: 'about' }, about), inside);

  // --- model --------------------------------------------------------------------------------------------
  const profiles = catalogue.profiles.map((p) => [p.name, `${p.name} (${p.models.join(', then ')})`]);
  const routes = h('div', { class: 'rows' });
  function drawRoutes() {
    for (const path of [...fields.keys()]) if (path.startsWith('routing.')) fields.delete(path);
    fill(routes, Object.entries(definition.routing ?? {}).map(([category, rule]) => {
      const path = `routing.${category}`;
      const rename = h('input', { value: category, 'aria-label': 'Kind of task', required: true, onchange: (e) => {
        const next = e.target.value.trim();
        if (!next || next === category || definition.routing[next]) { e.target.value = category; return; }
        definition.routing = Object.fromEntries(Object.entries(definition.routing)
          .map(([key, value]) => [key === category ? next : key, value]));
        drawRoutes(); changed();
      } });
      return keep(path, h('div', { class: 'row', data: { field: path } }, rename,
        h('input', { value: rule.when, class: 'grow', 'aria-label': `When a task is ${category}`,
          placeholder: 'When a request belongs here', oninput: (e) => { rule.when = e.target.value; changed(); } }),
        select(profiles.map(([name]) => [name, name]), rule.profile, { 'aria-label': `Model profile for ${category}`,
          onchange: (e) => { rule.profile = e.target.value; changed(); } }),
        button('Remove', () => { delete definition.routing[category]; drawRoutes(); changed(); }, 'quiet'),
        h('p', { class: 'field-problem' })));
    }));
  }
  drawRoutes();
  const addRoute = button('Add a kind of task', () => {
    definition.routing ??= {};
    let at = Object.keys(definition.routing).length + 1;
    while (definition.routing[`kind-${at}`]) at += 1;
    definition.routing[`kind-${at}`] = { profile: definition.profile, when: '' };
    drawRoutes(); changed();
  });

  // --- tools --------------------------------------------------------------------------------------------
  const rule = (tool, key, value) => {
    const rules = definition.tool_rules ??= {};
    const next = { ...rules[tool], [key]: value };
    if (value === null) delete next[key];
    if (Object.values(next).some((v) => v !== null && v !== undefined)) rules[tool] = next;
    else delete rules[tool];
    changed();
  };
  const tools = catalogue.tools.map((tool) => {
    const own = () => definition.tool_rules?.[tool.name] ?? {};
    const allowed = approvalsFrom(catalogue.approvals, tool.approval);
    const options = h('div', { class: 'tool-options' });
    // Drawn anew each time: taking a tool away takes away what was asked of it
    const drawOptions = () => fill(options, definition.tools.includes(tool.name) && [
      field('Who agrees first', select(allowed.map((mode) => [mode, APPROVAL[mode] ?? mode]), own().approval ?? tool.approval,
        { onchange: (e) => rule(tool.name, 'approval', e.target.value === tool.approval ? null : e.target.value) })),
      !tool.writes && field('Seconds it may take', h('input', { type: 'number', min: 1, max: 60, placeholder: tool.timeout,
        value: own().timeout ?? '', oninput: (e) => rule(tool.name, 'timeout', e.target.value === '' ? null : Number(e.target.value)) }))]);
    drawOptions();
    const box = h('input', { type: 'checkbox', checked: definition.tools.includes(tool.name), onchange: (e) => {
      if (e.target.checked) definition.tools.push(tool.name);
      else {
        definition.tools = definition.tools.filter((name) => name !== tool.name);
        delete definition.tool_rules?.[tool.name];
      }
      drawOptions();
      changed();
    } });
    return keep(`tool_rules.${tool.name}`, h('div', { class: 'tool', data: { field: `tool_rules.${tool.name}` } },
      h('label', {}, box, h('span', {}, h('strong', {}, tool.name), tool.writes && h('span', { class: 'badge wait' }, 'Changes data'))),
      h('p', { class: 'hint' }, tool.description), options, h('p', { class: 'field-problem' })));
  });
  // Tools an older release had: they cannot be offered, only taken away
  const known = new Set(catalogue.tools.map((t) => t.name));
  const gone = definition.tools.filter((name) => !known.has(name));
  const goneRows = gone.map((name) => {
    const line = h('p', { class: 'gone' }, `${name} is not in this release. `, button('Remove', () => {
      definition.tools = definition.tools.filter((other) => other !== name);
      delete definition.tool_rules?.[name];
      line.remove(); changed();
    }, 'quiet'));
    return keep(`tool_rules.${name}`, line);
  });

  // --- the rest -----------------------------------------------------------------------------------------
  const audiences = keep('retrieval.audiences', h('div', { class: 'field', data: { field: 'retrieval.audiences' } },
    h('span', { class: 'label' }, 'Documents it may read'),
    [['customer', 'Written for customers'], ['staff', 'Written for your own staff']].map(([key, label]) => {
      const chosen = () => get(definition, 'retrieval.audiences') ?? ['customer', 'staff'];
      return h('label', { class: 'inline' }, h('input', { type: 'checkbox', checked: chosen().includes(key),
        onchange: (e) => put('retrieval.audiences', e.target.checked ? [...chosen(), key].sort() : chosen().filter((a) => a !== key)) }), label);
    }), h('p', { class: 'field-problem' })));

  const hosts = keep('link_hosts', field('Websites its links may point to',
    h('textarea', { rows: 3, value: (definition.link_hosts ?? []).join('\n'), placeholder: 'help.example.com',
      oninput: (e) => put('link_hosts', e.target.value.split(/\s+/).filter(Boolean)) }),
    { hint: 'One per line. Every other address is taken out of an answer.', name: 'link_hosts' }));

  const shape = h('textarea', { rows: 8, class: 'code', spellcheck: 'false',
    value: get(definition, 'output.response_schema') ? JSON.stringify(definition.output.response_schema, null, 2) : '' });
  const shapeField = keep('output.response_schema', field('Shape of the answer, as JSON Schema', shape,
    { hint: 'Leave empty for ordinary text. With a shape, every answer is one JSON object and is not streamed.', name: 'output.response_schema' }));
  let unreadable = null;
  shape.addEventListener('input', () => {
    unreadable = null;
    let parsed = null;
    if (shape.value.trim()) {
      try { parsed = JSON.parse(shape.value); } catch { unreadable = { field: 'output.response_schema', problem: 'This is not JSON yet' }; }
    }
    if (!unreadable) put('output.response_schema', parsed); else changed();
  });

  const limitDefault = (name) => defaults.Limits?.properties?.[name]?.default;
  const limits = LIMITS.map(([name, label]) => {
    const most = catalogue.ceilings[name] ?? defaults.Limits?.properties?.[name]?.maximum;
    const usual = limitDefault(name);
    return number(`limits.${name}`, label, { decimal: name === 'max_run_cost',
      hint: [most !== undefined && `At most ${name === 'max_run_cost' ? `$${most}` : count(most)}`, usual !== undefined && `${count(usual)} if empty`]
        .filter(Boolean).join('. ') });
  });

  const node = h('div', { class: 'definition' },
    section('Instructions', 'What it is for, how it should answer, and what it must not do.',
      text('instructions', 'What it is told', { rows: 14, max: 8000, required: true })),
    section('Model', 'A profile is a list of models: the next one answers when the one before cannot.',
      choice('profile', 'Answers with', profiles),
      choice('triage_profile', 'Sorts and summarises with', profiles, { hint: 'Must be of the same provider as the profile above.' }),
      h('div', { class: 'two' },
        number('sampling.temperature', 'Temperature', { max: 2, step: 0.1, hint: 'Not every model takes one. Empty is its own default.' }),
        number('sampling.top_p', 'Top P', { max: 1, step: 0.05 })),
      h('h3', {}, 'Different models for different tasks'),
      h('p', { class: 'hint' }, 'With none, every task is answered by the profile above.'), routes, addRoute),
    section('Tools', 'What it can do beyond talking. You can ask for more approval than a tool needs, never for less.', tools, goneRows),
    section('Knowledge', 'How it searches your documents, when knowledge_search is among its tools.',
      audiences, h('div', { class: 'two' },
        number('retrieval.top_k', 'Passages for one search', { min: 1, max: 20 }),
        number('retrieval.min_score', 'Lowest score that counts', { max: 1, step: 0.01, hint: 'Between 0 and 1. A weaker match is not shown to the model.' }))),
    section('Limits', 'One answer stops at the first of these it reaches.', h('div', { class: 'two' }, limits)),
    section('Memory', 'What it remembers about a person from one conversation to the next.',
      tick('memory.episodes', 'Write a summary when a conversation ends'),
      h('div', { class: 'two' },
        number('memory.recall_facts', 'Facts it is reminded of', { max: 50 }),
        number('memory.recall_episodes', 'Past conversations it is reminded of', { max: 10 }),
        number('memory.episode_days', 'Days a summary is kept', { min: 1 }),
        number('memory.idle_close_hours', 'Hours until a quiet conversation ends', { hint: 'Empty: it stays open.' }))),
    section('Safety', 'Checks beside those that are always on.',
      choice('guardrails.personal_data', 'E-mail addresses and phone numbers people write', [['allow', 'Give them to the model'], ['redact', 'Hide them from the model']]),
      choice('guardrails.citations', 'An answer that names none of the documents it found', [['record', 'Let it through and record it'],
        ['retry', 'Ask once more, then let it through'], ['require', 'Ask once more, then decline to answer']]), hosts),
    section('What it says when it does not answer', null, WORDING.map(([name, label]) => text(`wording.${name}`, label, { rows: 2, max: 500 }))),
    section('Answer format', null, shapeField));

  return {
    node,
    value: () => clone(definition),
    // What the form itself cannot read, before the service is asked
    unreadable: () => unreadable,
    showProblems(problems) {
      for (const at of node.querySelectorAll('.field-problem')) at.textContent = '';
      for (const at of node.querySelectorAll('[aria-invalid]')) at.removeAttribute('aria-invalid');
      const jumps = [];
      for (const problem of problems) {
        // "tools.2" names a place in a list; the form shows tools by name
        const tool = /^tools\.(\d+)$/.exec(problem.field);
        const name = tool ? `tool_rules.${definition.tools[tool[1]]}` : problem.field;
        const at = fields.get(fieldFor(name, new Set(fields.keys())));
        const said = at?.querySelector(':scope > .field-problem');
        if (said) said.textContent = [said.textContent, problem.problem].filter(Boolean).join('. ');
        const control = at?.querySelector('input, textarea, select, button');
        control?.setAttribute('aria-invalid', 'true');
        // Named as the form names it. What the service calls it is for the JSON
        const label = name.startsWith('tool_rules.') ? name.split('.')[1] : at?.querySelector('label, .label')?.textContent;
        jumps.push({ ...problem, label: label || problem.field, go: control ? () => { control.focus(); control.scrollIntoView({ block: 'center' }); } : null });
      }
      return jumps;
    },
  };
}

// Where an agent made from nothing starts. Every limit without a default of its own has to be given
export const starter = (catalogue) => ({
  instructions: '',
  tools: [],
  profile: catalogue.profiles[0]?.name ?? '',
  triage_profile: catalogue.profiles.some((p) => p.name === 'economy') ? 'economy' : catalogue.profiles[0]?.name ?? '',
  limits: { max_input_chars: 4000, max_model_calls: 4, max_tool_calls: 4, max_output_tokens: 800, history_messages: 10, max_context_tokens: 8000, max_run_cost: '0.20' },
});
