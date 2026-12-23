import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { toPolygon } from './engine.js';
import { blank, stage } from './scenario.mjs';
import { CASES, SERVICE, serviceFigures, serving, verdicts } from './service.js';
import { applySurroundings } from './surroundings.js';
import { Nav } from './nav.js';
import { createStore } from './engine.js';

const sur = JSON.parse(readFileSync(new URL('./surroundings/store_model.json', import.meta.url))), { scene, truth } = stage(sur);

test('the staged scene is the one in the repository, and nobody walks through the equipment', () => {
  assert.deepEqual(JSON.parse(JSON.stringify(scene)), JSON.parse(readFileSync(new URL('./scenes/store_model.json', import.meta.url))));
  const world = applySurroundings(blank(), sur), nav = new Nav(world.grid);
  for (const p of scene.people) for (const q of p.xy) if (q) { assert.ok(nav.isWalkable(...q), `${p.id} at ${q}`); for (const s of scene.shelves) assert.ok(toPolygon(...q, s.polygon).d > 0.1); }
});
test('people walk at a human pace and nobody jumps', () => {
  for (const p of scene.people) p.xy.forEach((q, i) => { const o = p.xy[i - 1]; if (q && o) assert.ok(Math.hypot(q[0] - o[0], q[1] - o[1]) <= 0.27, `${p.id} ${i}`); });
});
test('every case is described, every true event has a name, times lie inside the recording', () => {
  const end = scene.people[0].xy.length * scene.track_dt; for (const c of scene.staged.cases) assert.ok(CASES[c.id] && c.b > c.a);
  for (const e of truth.events) assert.ok(SERVICE[e.kind] && e.b > e.a && e.a >= 0 && e.b <= end, JSON.stringify(e));
  for (const k of Object.keys(SERVICE)) assert.ok(truth.events.some((e) => e.kind === k), `no case shows ${k}`);
});
test('verdicts: found, unsure, missed; and what a person is said to be doing', () => {
  const ev = (o) => ({ kind: 'consult', staff: 'NV1', customers: ['K1'], a: 2, b: 8, confidence: 'high', info: {}, ...o }), cs = [{ id: 'help', a: 0, b: 10 }], v = (events, missed = [], extra = []) => verdicts(cs, { events, score: { missed, extra } })[0].v;
  assert.equal(v([ev()]), 'right'); assert.equal(v([ev({ confidence: 'low' })]), 'unsure'); assert.equal(v([], [ev()]), 'wrong'); assert.equal(v([ev()], [], [ev()]), 'wrong');
  const n = (i) => `<${i}>`; assert.equal(serving('NV1', [ev()], 3, n).text, 'Tư vấn <K1>'); assert.equal(serving('K1', [ev({ confidence: 'low' })], 3, n).text, 'Có thể đang được <NV1> tư vấn'); assert.equal(serving('K1', [ev()], 9, n), null);
  assert.equal(serviceFigures([ev(), ev({ kind: 'greet' }), ev({ kind: 'not_greeted', staff: null })])[0][1], '1 / 2');
});
test('simulated staff in the model store do not take the place of the staged ones', () => {
  const st = createStore(applySurroundings(scene, sur)); st.setTracks(false); const a = st.addStaff(), b = st.addStaff(); for (let i = 0; i < 300; i++) st.step(0.1);
  for (const s of [a, b]) { assert.equal(st.actors.get(s.id).source, 'sim'); assert.ok(st.actors.get(s.id).visible); } assert.ok(!scene.people.some((p) => p.id === a.id));
});
