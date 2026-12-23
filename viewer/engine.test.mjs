import assert from 'node:assert/strict';
import test from 'node:test';
import { createStore } from './engine.js';
import { Nav } from './nav.js';
import { cleanPlan, sectionAt, sectionCentre, shelfFrame } from './plan.js';
import { bodyIn, project } from './overlay.js';
import { analyse, heat, sample } from './insights.js';
import { applySurroundings, inStorage } from './surroundings.js';
import { DEFAULT_RULES } from './rules.js';

// 8 x 6 m, a shelf in the middle, the right-hand 1.5 m not seen by any camera
function scene(people = []) {
  const nx = 80, ny = 60, rows = [];
  for (let y = 0; y < ny; y++) { let r = ''; for (let x = 0; x < nx; x++) r += x < 1 || y < 1 || x > 78 || y > 58 || (x >= 25 && x < 50 && y >= 28 && y < 34) ? '#' : x >= 65 ? '?' : '.'; rows.push(r); }
  return { grid: { x0: 0, y0: 0, cell: 0.1, nx, ny, rows }, shelves: [{ id: 'S00', polygon: [[2.5, 2.8], [5, 2.8], [5, 3.4], [2.5, 3.4]] }], zone_x: [], entry: [1, 5], stock: [1, 1], home: [5.8, 5], track_dt: 0.2, people };
}
const still = (id, x, y, s = 120) => ({ id, start: 0, xy: Array.from({ length: s * 5 }, () => [x, y]) });
const rules = (o) => { const r = structuredClone(DEFAULT_RULES); for (const k in o) Object.assign(r[k], o[k]); return r; };
const run = (st, s, each) => { for (let i = 0; i < s * 10; i++) { st.step(0.1); each?.(st); } };
const types = (st) => st.events.map((e) => e.type);

test('paths keep to known floor', () => {
  const n = new Nav(scene().grid), p = n.path(3.5, 2, 3.5, 4.5);
  assert.ok(p.length > 2);
  for (let i = 1; i < p.length; i++) assert.ok(n.line(...p[i - 1], ...p[i]));
  assert.equal(n.isHidden(7, 3), true); assert.equal(n.isWalkable(7, 3), false);
  const g = scene().grid; g.rows = g.rows.map((r) => `${r.slice(0, 20)}#${r.slice(21)}`);
  assert.equal(new Nav(g).path(1, 1, 6, 1), null);
});
test('only recorded people reveal hidden floor, and seek reveals what stepping did', () => {
  const walkIn = { id: '1', start: 0, xy: Array.from({ length: 100 }, (_, i) => [5.5 + Math.min(2, i * 0.05), 1.5]) };
  const a = createStore(scene([walkIn])), b = createStore(scene([walkIn])); run(a, 15); b.seek(a.time);
  assert.ok(a.nav.isWalkable(7, 1.5)); assert.deepEqual(a.nav.state, b.nav.state); assert.ok(types(a).includes('revealed'));
  const c = createStore(scene()); c.addStaff(); c.addCustomer(); run(c, 90); assert.ok(!c.nav.state.includes(3));
});
test('a customer standing at a shelf is approached, advised and handed the product', () => {
  const st = createStore(scene([still('7', 3.5, 3.9)])); st.addStaff(); let offered = false;
  run(st, 60, (s) => { const c = s.actors.get('7'), n = s.actors.get('NV1'); assert.deepEqual([c.x, c.y, c.say], [3.5, 3.9, null]); offered ||= n.carry === 'product'; assert.ok(s.nav.isWalkable(n.x, n.y)); });
  assert.ok(offered); const t = types(st);
  assert.ok(t.indexOf('approach') < t.indexOf('consult_start') && t.indexOf('consult_start') < t.indexOf('consult_done'));
  assert.ok(st.events.find((e) => e.type === 'approach').t >= 6);
  assert.ok(!st.events.some((e) => e.type === 'line' && e.text.startsWith('Người 7')));
});
test('one staff member per customer, then a cooldown', () => {
  const st = createStore(scene([still('7', 3.5, 3.9, 200)])); st.addStaff(); st.addStaff();
  run(st, 50, (s) => assert.ok([...s.actors.values()].filter((a) => a.with === '7').length <= 1));
  assert.equal(types(st).filter((t) => t === 'approach').length, 1);
  run(st, 60); assert.equal(types(st).filter((t) => t === 'approach').length, 2);
});
test('idle staff restock: a box to the shelf, then empty hands', () => {
  const st = createStore(scene()); st.addStaff(); let box = false; run(st, 60, (s) => { box ||= s.actors.get('NV1').carry === 'box'; if (s.actors.get('NV1').state === 'restock') assert.equal(s.actors.get('NV1').carry, null); });
  assert.ok(box); assert.ok(types(st).includes('restock_done'));
});
test('the box is put down for a waiting customer', () => {
  const p = { ...still('7', 3.5, 3.9), start: 10 }, st = createStore(scene([p]), { rules: rules({ restock: { idleS: 1 }, approach: { dwellS: 2 } }) }); st.addStaff();
  // walk until the box is in hand, then the customer has been there long enough
  run(st, 40); const t = types(st); assert.ok(t.includes('approach')); if (t.indexOf('fetch') >= 0 && t.indexOf('fetch') < t.indexOf('approach') && !t.slice(0, t.indexOf('approach')).includes('restock_start')) assert.ok(t.includes('box_dropped'));
  const far = createStore(scene([still('7', 3.5, 2.3, 60)]), { rules: rules({ restock: { idleS: 0 }, approach: { on: false, dwellS: 2 } }) }); far.addStaff();
  for (let i = 0; i < 400 && far.actors.get('NV1').carry !== 'box'; i++) far.step(0.1);
  assert.equal(far.actors.get('NV1').carry, 'box'); far.rules.approach.on = true; far.step(0.1);
  assert.equal(far.actors.get('NV1').carry, null); assert.ok(types(far).includes('box_dropped'));
});
test('a real staff member is only observed', () => {
  const st = createStore(scene([still('1', 3.5, 3.9, 30), still('2', 4.3, 3.9, 30)])); st.setRole('1', 'staff'); run(st, 20);
  assert.equal(types(st).filter((t) => t === 'observed_contact').length, 1); assert.deepEqual([st.actors.get('1').x, st.actors.get('1').say], [3.5, null]);
});
test('a newcomer is greeted once; a customer who walks off is let go', () => {
  const st = createStore(scene([{ ...still('7', 5, 4.5, 20), start: 3 }])); st.addStaff(); run(st, 15); assert.equal(types(st).filter((t) => t === 'greet').length, 1);
  const xy = [...Array.from({ length: 35 }, () => [3, 2.2]), ...Array.from({ length: 60 }, (_, i) => [Math.max(0.5, 3 - i * 0.2), 2.2])];
  const go = createStore(scene([{ id: '7', start: 0, xy }]), { rules: rules({ restock: { on: false } }) }); go.addStaff(); run(go, 15); assert.ok(types(go).includes('missed')); assert.equal(go.actors.get('7').with, null);
});
test('simulated customers shop, talk and leave; same seed, same story', () => {
  const play = () => { const st = createStore(scene(), { seed: 3 }); st.addStaff(); st.addStaff(); for (let k = 0; k < 4; k++) { st.addCustomer(); run(st, 15); } run(st, 150); return st; };
  const a = play(), b = play(); assert.deepEqual(a.events, b.events); assert.equal([...a.actors.values()].filter((x) => x.role === 'customer').length, 0);
  assert.equal(types(a).filter((t) => t === 'customer_left').length, 4); assert.ok(a.events.some((e) => e.text.includes('mang theo sản phẩm')));
});
test('a rule switched off does nothing; tracks can be hidden', () => {
  const st = createStore(scene([still('7', 3.5, 3.9)]), { rules: rules({ approach: { on: false }, restock: { on: false }, greet: { on: false } }) }); st.addStaff(); run(st, 40); assert.deepEqual(types(st), []);
  st.setTracks(false); st.step(1); assert.equal(st.actors.get('7').visible, false);
});

const PLAN = { shelves: { S00: { up: [{ cat: 'fresh', items: ['A'] }, { cat: 'nut', items: [] }], down: [{ cat: 'yogurt', items: [] }] } } };
test('a place in front of a shelf maps to the goods there, whatever the corner order', () => {
  const S = scene().shelves[0], F = PLAN.shelves.S00, at = (s, x, y) => sectionAt(s, F, x, y);
  for (let k = 0; k < 4; k++) for (const rev of [false, true]) {
    let p = [...S.polygon.slice(k), ...S.polygon.slice(0, k)]; if (rev) p = p.slice().reverse(); const s = { id: 'S00', polygon: p };
    assert.deepEqual([at(s, 2.8, 3.9).cat, at(s, 4.7, 3.9).cat, at(s, 4.7, 2.3).cat], ['fresh', 'nut', 'yogurt']);
    assert.equal(shelfFrame(p).w, 2.5); for (const i of [0, 1]) assert.equal(at(s, ...sectionCentre(s, F, 'up', i)).key, `S00/up/${i}`);
  }
  assert.equal(sectionAt(S, { up: [{ cat: 'nut', items: [] }] }, 3, 2.3).cat, 'nut');
});
test('a broken plan is repaired', () => {
  const p = cleanPlan({ shelves: { S00: { up: [{ cat: 'constructor', items: 'x' }, null] }, S99: { up: [] } } }, scene());
  assert.deepEqual(p.shelves, { S00: { up: [{ cat: 'other', items: [] }, { cat: 'other', items: [] }] } });
  assert.deepEqual(cleanPlan(null, scene()).shelves.S00.up[0].cat, 'other');
});
test('advice follows the goods, stops are counted, and seeking counts the same', () => {
  const go = (x, y) => { const st = createStore(scene([still('7', x, y)]), { plan: PLAN }); st.addStaff(); run(st, 30); return st; };
  const said = (st) => st.events.filter((e) => e.type === 'line').map((e) => e.text).join(' ');
  assert.match(said(go(4.7, 3.9)), /khu này là sữa hạt/); assert.match(go(4.7, 2.3).events.find((e) => e.type === 'consult_start').text, /Bữa sáng/);
  const a = go(2.8, 3.9), b = createStore(scene([still('7', 2.8, 3.9)]), { plan: PLAN }); b.seek(a.time);
  assert.match(a.events.find((e) => e.type === 'approach').text, /Sữa tươi/);
  for (const s of [a, b]) { assert.deepEqual([...s.stats.keys()], ['S00/up/0']); assert.equal(s.stats.get('S00/up/0').stops, 1); assert.ok(Math.abs(s.stats.get('S00/up/0').s - 30) < 0.6); }
});

const ROOM = () => ({ ...scene(), scene: 'T', boundary: [[0.1, 0.1], [7.9, 0.1], [7.9, 5.9], [0.1, 5.9]] });
test('measured things block their floor, and the guessed door keeps clear of them', () => {
  const S = ROOM(), f = { kind: 'desk', x: 4, y: 5, w: 2, d: 0.8, a: 0 }, A = applySurroundings(S, { scenes: ['T'], fixtures: [f] }), nav = new Nav(A.grid);
  assert.ok(!nav.isWalkable(4, 5) && !nav.isHidden(4, 5)); assert.ok(A.entry[1] > 5 && Math.abs(A.entry[0] - 4) > 1.7);
  assert.deepEqual(applySurroundings(S, { scenes: ['other'], fixtures: [f] }).entry, S.entry); assert.equal(S.grid.rows.length, A.grid.rows.length);
});
test('staff fetch boxes in the closed stock room, customers never go in', () => {
  const S = applySurroundings(ROOM(), { scenes: ['T'], fixtures: [], storage: { at: 3, w: 3, d: 2.5 } }), nav = new Nav(S.grid);
  assert.ok(S.stock[0] > 7.9 && inStorage(S, ...S.stock) && nav.isWalkable(...S.stock)); assert.ok(!inStorage(S, 7, 3));
  const st = createStore(S, { seed: 3 }); st.setTracks(false); st.addStaff(); let went = 0, back = 0, left = 0;
  for (let i = 0; i < 6000; i++) {
    if (i % 900 === 0) st.addCustomer(); st.step(0.05);
    for (const a of st.actors.values()) if (inStorage(S, a.x, a.y)) { assert.equal(a.role, 'staff'); went++; } else if (went && a.role === 'staff' && a.carry === 'box') back++;
    left += st.events.length && st.events.at(-1).type === 'customer_out' ? 1 : 0;
  }
  assert.ok(went > 0 && back > 0);
});

test('analysis of recorded people: presence, looks, counter visits, heat', () => {
  const S0 = ROOM(), P = S0.shelves[0].polygon, sx = (P[0][0] + P[2][0]) / 2, y1 = Math.max(...P.map((p) => p[1])), dt = 0.2, stay = (x, y, s) => Array.from({ length: s / dt }, () => [x, y]);
  const scene = { ...S0, track_dt: dt, fixtures: [{ kind: 'counter', polygon: [[1, 5], [2, 5], [2, 5.5], [1, 5.5]] }], people: [{ id: 'a', start: 0, xy: [...stay(sx, y1 + 0.5, 20), ...stay(1.5, 4.6, 10)] }, { id: 'b', start: 10, xy: [...stay(7, 5.5, 5), null, ...stay(7, 5.5, 5)] }] };
  const s = sample(scene, cleanPlan(null, scene), DEFAULT_RULES), A = analyse(s);
  assert.equal(A.people.length, 2); assert.equal(A.peak.n, 2); assert.ok(Math.abs(A.people[0].shelf - 20) <= 1 && Math.abs(A.people[0].counter - 10) <= 1);
  assert.equal(A.stops, 1); assert.equal(A.visits, 1); assert.equal(A.people[1].m, 0); assert.ok(Math.abs(A.total - A.present.reduce((x, y) => x + y, 0) * A.dt) < 1e-6);
  assert.equal(analyse(s, { skip: new Set(['a']) }).people.length, 1); assert.ok(analyse(s, { t1: 5 }).total < 6);
  const h = heat(s, {}, [0, 0, 8, 6]); assert.ok(Math.abs(h.v.reduce((x, y) => x + y, 0) - A.total) < A.total * 0.05);
});

test('map points land on the right pixel of a camera', () => {
  const cam = { P: [[800, 0, -320, 1600], [0, -800, -180, 900], [0, 0, -1, 5]], size: [640, 360] };   // 5 m up, looking straight down at (0, 0)
  assert.deepEqual(project(cam.P, 0, 0).map(Math.round), [320, 180]); assert.equal(project(cam.P, 0, 0, 6), null);
  assert.ok(bodyIn(cam, 0.5, 0.2)); assert.equal(bodyIn(cam, 9, 0), null);
});
