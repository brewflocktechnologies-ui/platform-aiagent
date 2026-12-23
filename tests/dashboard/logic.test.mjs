// node --test tests/dashboard        (run by tests/unit/test_dashboard.py as well)
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { approvalsFrom, changes, fieldFor, fold, hueOf, link, quietRun, route, same, set, slugify, sse } from '../../aidashboard/js/logic.js';

test('events are read whole, however the text is cut', () => {
  const wire = 'id: 7\r\nevent: message.delta\r\ndata: {"text":"a: b"}\r\n\r\n: ping\r\n\r\nid: 8\nevent: run.completed\ndata: {}\n\n';
  const whole = sse()(wire);
  assert.deepEqual(whole.map((e) => [e.id, e.type, e.data]), [['7', 'message.delta', { text: 'a: b' }], ['8', 'run.completed', {}]]);
  for (let cut = 1; cut < wire.length; cut += 1) {
    const read = sse();
    assert.deepEqual([...read(wire.slice(0, cut)), ...read(wire.slice(cut))], whole, `cut at ${cut}`);
  }
});

const play = (...events) => events.reduce((run, [type, data = {}]) => fold(run, { type, data }), quietRun());

test('a finished run leaves nothing being written', () => {
  const run = play(['run.started', { attempt: 1 }], ['message.delta', { text: 'Hel' }], ['message.delta', { text: 'lo' }], ['message.completed', { text: 'Hello' }], ['run.completed']);
  assert.equal(run.text, '');
  assert.equal(run.state, 'idle');
});
test('text taken back is not shown', () => assert.equal(play(['run.started'], ['message.delta', { text: 'no' }], ['message.retracted'], ['message.delta', { text: 'yes' }]).text, 'yes'));
test('a new run forgets the notes of the one before, a run that goes on after an approval keeps them', () => {
  const asked = [['run.started', { attempt: 1 }], ['tool.completed', { tool: 'clock_now', ok: true }], ['approval.requested', { calls: ['1'] }]];
  assert.equal(play(...asked).state, 'waiting');
  assert.equal(play(...asked, ['run.started', { attempt: 2 }]).notes.length, 1);
  assert.equal(play(...asked, ['run.started', { attempt: 1 }]).notes.length, 0);
});
test('an event of a newer release changes nothing', () => assert.deepEqual(play(['something.new', { a: 1 }]), quietRun()));

test('the order of keys is no change', () => assert.ok(same({ a: 1, b: { c: [1], d: 2 } }, { b: { d: 2, c: [1] }, a: 1 })));
test('changes name the field', () => assert.deepEqual(changes({ limits: { a: 1, b: 2 }, tools: ['x'] }, { limits: { a: 1, b: 3 }, tools: ['x', 'y'] }),
  [{ field: 'limits.b', before: 2, after: 3 }, { field: 'tools', before: ['x'], after: ['x', 'y'] }]));
test('an emptied field is left out, so the default applies', () => assert.deepEqual(set({ sampling: { temperature: 1 } }, 'sampling.temperature', undefined), { sampling: {} }));
test('a problem finds its field, or the one around it', () => {
  const fields = new Set(['routing.simple', 'profile']);
  assert.equal(fieldFor('routing.simple.profile', fields), 'routing.simple');
  assert.equal(fieldFor('nowhere.at.all', fields), null);
});
test('approval can be raised, never lowered', () => assert.deepEqual(approvalsFrom(['NONE', 'USER_CONFIRM', 'STAFF_APPROVAL'], 'USER_CONFIRM'), ['USER_CONFIRM', 'STAFF_APPROVAL']));
test('short names are what the service takes', () => {
  assert.equal(slugify('  Crème & Billing 2 '), 'creme-billing-2');
  assert.equal(slugify('24/7 help'), 'help');
  for (const name of ['A very '.repeat(30), 'x--', 'Ünï'] ) assert.match(slugify(name), /^[a-z][a-z0-9-]{0,62}$/);
});
test('an address carries its workspace', () => {
  assert.deepEqual(route(link('t-1', 'agents', 'billing', 'versions', 3)), { tenant: 't-1', page: 'agents', rest: ['billing', 'versions', '3'] });
  assert.equal(route('').tenant, null);
  assert.equal(route('#/x/1').tenant, null);
});
test('a workspace keeps its colour, and none is red', () => {
  assert.equal(hueOf('abc'), hueOf('abc'));
  for (let n = 0; n < 200; n += 1) { const hue = hueOf(`tenant-${n}`); assert.ok(hue > 60 && hue < 345); }
});
