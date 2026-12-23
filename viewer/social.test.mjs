import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { analyse, sample } from './insights.js';
import { bestCam, bodyIn, eye } from './overlay.js';
import { cleanPlan } from './plan.js';
import { DEFAULT_RULES } from './rules.js';
import { episodes } from './social.js';
import { converse, doing, MAX_AT_ONCE } from './talk.js';

const path = (id, s, f) => ({ id, start: 0, xy: Array.from({ length: s * 5 }, (_, i) => f(i / 5)) });
const scene = (people) => ({ scene: 't', track_dt: 0.2, people, shelves: [{ id: 'S00', polygon: [[2, 3], [5, 3], [5, 3.5], [2, 3.5]] }], fixtures: [{ kind: 'counter', x: 8.5, y: 1, polygon: [[8, 0.7], [9, 0.7], [9, 1.3], [8, 1.3]] }] });
const read = (people) => { const s = scene(people); return episodes(sample(s, cleanPlan({ shelves: { S00: { up: [{ cat: 'yogurt' }] } } }, s), DEFAULT_RULES)); };
const kinds = (E) => E.filter((e) => e.ids.length > 1).map((e) => e.kind);

test('two people standing close are together, far apart or passing by they are not', () => {
  const E = read([path('1', 20, () => [3, 4]), path('2', 20, () => [4, 4])]); assert.deepEqual(kinds(E), ['together']); const e = E.find((q) => q.kind === 'together'); assert.ok(e.b - e.a >= 19 && e.cat === 'yogurt');
  assert.deepEqual(kinds(read([path('1', 20, () => [1, 6]), path('2', 20, () => [4, 6])])), []);
  assert.deepEqual(kinds(read([path('1', 10, (t) => [t, 6]), path('2', 10, (t) => [10 - t, 6.5])])), []);
});
test('side by side in the same direction is walking together; at the counter it is a meeting there', () => {
  assert.deepEqual(kinds(read([path('1', 8, (t) => [t, 6]), path('2', 8, (t) => [t, 7])])), ['walk']);
  assert.deepEqual(kinds(read([path('1', 15, () => [8.1, 1.7]), path('2', 15, () => [9.1, 1.7])])), ['counter']);
});
test('words are only spoken inside an episode, by its two people, never too many at once', () => {
  const E = read([path('1', 60, () => [3, 4]), path('2', 60, () => [4, 4]), path('3', 60, () => [8.1, 1.7]), path('4', 60, () => [9.1, 1.7]), path('5', 60, () => [1, 7]), path('6', 60, () => [1.8, 7])]), L = converse(E); assert.ok(L.length > 6);
  for (const l of L) { assert.ok(E.some((e) => e.kind !== 'shelf' && e.ids.includes(l.who) && e.ids.includes(l.to) && l.a >= e.a && l.b <= e.b)); assert.ok(L.filter((q) => q.a <= l.a && q.b > l.a).length <= MAX_AT_ONCE); assert.ok(!/[{}]/.test(l.text)); }
  assert.deepEqual(L, converse(E));
});
test('somebody marked as staff gets the staff words; the one at the register does the counting', () => {
  const E = read([path('1', 30, () => [8.1, 1.7]), path('2', 30, () => [9.1, 1.7])]), at = { 1: [8.1, 1.7], 2: [9.1, 1.7] };
  assert.ok(converse(E, { roleOf: (i) => (i === '2' ? 'staff' : 'customer') }).every((l) => l.set === 'staffCounter')); assert.equal(converse(E, { roleOf: (i) => (i === '2' ? 'staff' : 'customer') })[0].who, '2');
  const a = converse(E, { reg: [8.1, 1.7], posAt: (i) => at[i] }), b = converse(E, { reg: [9.1, 1.7], posAt: (i) => at[i] }); assert.notEqual(a[0].who, b[0].who); assert.equal(a[0].text, b[0].text);
});
test('the status names the other person', () => {
  const E = read([path('1', 20, () => [3, 4]), path('2', 20, () => [4, 4])]); assert.equal(doing('1', { v: 0 }, E, 10).text, 'Đứng cạnh Người 2'); assert.equal(doing('1', { v: 1 }, [], 10).text, 'Đang đi');
});
test('the best camera sees the person, and a shelf in between counts against it', () => {
  const C = JSON.parse(readFileSync(new URL('./surroundings/mmp_cameras.json', import.meta.url))).cameras; let n = 0;
  for (const c of C) { const e = eye(c.P); assert.ok(e[2] > 1.8 && e[2] < 5, `${c.id} at ${e}`); }
  for (let x = -1; x < 5; x++) for (let y = -1; y < 3; y++) { const i = bestCam(C, x, y); if (i < 0) continue; n++; assert.ok(bodyIn(C[i], x, y)); const e = eye(C[i].P), m = [x + (e[0] - x) * 0.05, y + (e[1] - y) * 0.05], wall = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, b]) => [m[0] + a * 0.2, m[1] + b * 0.2]); const j = bestCam(C, x, y, -1, { shelves: [wall] }); assert.ok(j >= 0); }
  assert.ok(n > 10);
});

test('standing still by a table with seats is sitting there, together with whoever is at the same table; a guessed counter counts nobody', () => {
  const s = { scene: 't', track_dt: 0.2, shelves: [], people: [path('1', 40, () => [1, 1]), path('2', 40, () => [3, 1]), path('3', 40, () => [6, 1]), path('4', 40, (t) => [t / 2, 0.2])], fixtures: [{ kind: 'table', seats: 'Bàn 1', x: 2, y: 1, w: 1.2, d: 1.2 }, { kind: 'counter', assumed: true, x: 6, y: 1.5, polygon: [[5, 1.2], [7, 1.2], [7, 2], [5, 2]] }] };
  const S = sample(s, { shelves: {} }, DEFAULT_RULES), E = episodes(S), A = analyse(S); assert.equal(S.counter, false); assert.equal(S.tables, true);
  assert.deepEqual(E.filter((e) => e.kind === 'seat').map((e) => e.ids), [['1', '2']]); assert.equal(A.use.counter, 0); assert.equal(A.use.table, 80); assert.deepEqual(A.seats, [{ name: 'Bàn 1', s: 80, who: 2 }]);
  assert.equal(doing('1', { v: 0 }, E, 10).text, 'Ngồi cùng bàn với Người 2'); assert.notEqual(doing('3', { v: 0 }, E, 10).state, 'counter');
});
