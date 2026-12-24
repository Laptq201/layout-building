// Stages the model store: a made-up shop with the equipment a Vinamilk store needs, and people acting out the service
// situations we want to recognise. Writes the same scene file a real recording gives (positions + roles), so the detector
// (pipeline/src/camera2d/interactions.py) runs on it unchanged, and the true events to score it against.
//   node scenario.mjs        -> scenes/store_model.json, scenes/store_model_truth.json
import { writeFileSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { Nav } from './nav.js';
import { applySurroundings } from './surroundings.js';

const X0 = -3.6, DT = 0.2, V = { staff: 1.15, customer: 0.85 }, r2 = (v) => Math.round(v * 100) / 100;
const rect = (x0, y0, x1, y1) => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
// goods stand along the walls, ice cream chests lie in the middle of the floor
const SHELVES = [
  { id: 'S00', kind: 'fridge', polygon: rect(0.06, 1.2, 0.78, 5.2) }, { id: 'S01', kind: 'wall', polygon: rect(1.4, 0.06, 5.4, 0.5) },
  { id: 'S02', kind: 'freezer', polygon: rect(2.1, 2.0, 4.9, 2.9) }, { id: 'S03', kind: 'freezer', polygon: rect(2.1, 4.0, 4.9, 4.9) },
  { id: 'S04', kind: 'wall', polygon: rect(5.6, 0.06, 7.9, 0.5) }, { id: 'S05', kind: 'wall', polygon: rect(0.3, 6.5, 3.1, 6.94) }];
const ZONES = [
  { id: 'door', kind: 'door', polygon: rect(3.8, 5.9, 5.4, 7) }, { id: 'till_staff', kind: 'till_staff', polygon: rect(7.3, 3.9, 8.45, 5.9) },
  { id: 'till_customer', kind: 'till_customer', polygon: rect(5.5, 4.3, 6.5, 5.8) }, { id: 'queue', kind: 'queue', polygon: rect(5.5, 1.5, 6.5, 4.3) },
  { id: 'stock', kind: 'stock', polygon: rect(8.1, 1.6, 9, 2.8) },
  { id: 'tasting_staff', kind: 'tasting_staff', polygon: rect(-3.2, 2.5, -0.5, 3.55) }, { id: 'tasting_customer', kind: 'tasting_customer', polygon: rect(-3.1, 4.25, -0.7, 5.3) },
  { id: 'seats', kind: 'seats', polygon: rect(-3.6, 5.35, -1.5, 7) }, { id: 'kids', kind: 'kids', polygon: rect(-3.3, 0.3, -0.9, 2.3) }];

export function blank() {                          // the empty shop: 12.6 x 7 m, 0.1 m cells; x < 0 is the sitting and tasting area
  const inShelf = (x, y) => SHELVES.some(({ polygon: [[a, b], , [c, d]] }) => x > a && x < c && y > b && y < d);
  const rows = Array.from({ length: 70 }, (_, j) => Array.from({ length: 126 }, (_, i) => (inShelf(X0 + (i + 0.5) / 10, (j + 0.5) / 10) ? '#' : '.')).join(''));
  return { schema: 'store_scene/1', scene: 'store_model', units: 'm', fps_assumed: 15, track_dt: DT, track_source: 'mô phỏng theo kịch bản', boundary: rect(X0, 0, 9, 7),
    shelves: SHELVES, zone_x: [], entry: [4.6, 6.55], stock: [8.6, 2.2], home: [5.7, 6.2], assumed_points: [], zones: ZONES, grid: { x0: X0, y0: 0, cell: 0.1, nx: 126, ny: 70, rows }, people: [] };
}

export function stage(sur) {
  const scene = blank(), world = applySurroundings(scene, sur), nav = new Nav(world.grid), people = [], truth = [], lines = [], props = [], cases = [], jobs = [];
  let t = 0;
  const add = (id, role, x, y, more) => { const p = { id, role, ...more, x, y, on: true, start: r2(t), xy: [] }; people.push(p); return p; };
  const record = () => { for (const p of people) if (!p.gone) p.xy.push(p.on ? [r2(p.x), r2(p.y)] : null); };
  function* wait(s) { for (let k = Math.round(s / DT); k > 0; k--) yield; }
  function* go(p, x, y, v = V[p.role]) {
    const path = nav.path(p.x, p.y, x, y, people.filter((q) => q !== p && q.on && !q.gone).map((q) => [q.x, q.y])); if (!path) throw new Error(`${p.id}: no way to ${x}, ${y} at ${t.toFixed(1)} s`);
    path[path.length - 1] = [x, y];
    for (const way = path.slice(1); way.length;) {
      for (let left = v * DT; left > 1e-9 && way.length;) { const [a, b] = way[0], d = Math.hypot(a - p.x, b - p.y); if (d <= left) { p.x = a; p.y = b; left -= d; way.shift(); } else { p.x += ((a - p.x) / d) * left; p.y += ((b - p.y) / d) * left; left = 0; } }
      yield;
    }
  }
  function* both(...g) { let live = g; while (live.length) { live = live.filter((q) => !q.next().done); if (live.length) yield; } }
  const ev = (kind, staff, customers, a, b = t) => truth.push({ kind, staff: staff?.id || null, customers: customers.map((c) => c.id), a: r2(a), b: r2(b) });
  function* talk(...said) { for (const [p, to, text] of said) { lines.push({ who: p.id, to: to.id, text, a: r2(t), b: r2(t + 2.8) }); yield* wait(3); } }
  const enter = (id, more) => add(id, 'customer', 4.6, 6.6, more), hold = (p, item, a, b = t) => props.push({ who: p.id, item, a: r2(a), b: r2(b) });
  function* leave(...cs) { yield* both(...cs.map((c, i) => (function* () { yield* wait(i * 0.8); yield* go(c, 4.4 + i * 0.4, 6.6); c.gone = true; })())); }
  function* pay(c, s, said = []) {                 // from standing at the till to walking away
    yield* go(c, 6.05, 4.95); const a = t; yield* (said.length ? talk(...said) : wait(7)); yield* wait(1.5); ev('checkout', s, [c], a);
  }
  function* stock(s, hold) { yield* go(s, 8.75, 2.2); s.on = false; yield* wait(hold); s.on = true; }
  function* scene_(id, fn) { const c = { id, a: r2(t) }; cases.push(c); yield* fn(); c.b = r2(t); yield* wait(3); }

  function* play() {
    const N1 = add('NV1', 'staff', 7.7, 4.9), N2 = add('NV2', 'staff', 5.65, 6.5), HOME = [5.65, 6.5], N3 = add('NV3', 'staff', -1.9, 3.1, { job: 'tasting' }), TILL = [7.7, 4.9]; yield* wait(2);
    yield* scene_('greet', function* () {
      const c = enter('K1'), e = t; yield* both(go(c, 4.6, 5.5), (function* () { yield* wait(0.8); yield* go(N2, 5.5, 6.1); })());
      yield* talk([N2, c, 'Dạ, em chào anh/chị ạ!']); ev('greet', N2, [c], e, t);
      yield* go(c, 1.35, 3.9); yield* wait(12); yield* pay(c, N1, [[N1, c, 'Dạ của mình hai lốc sữa chua ạ.'], [c, N1, 'Cho mình một túi nhé.'], [N1, c, 'Em gửi hóa đơn, cảm ơn anh/chị.']]); yield* leave(c);
    });
    yield* stock(N2, 1);                            // nobody on the floor
    let K2, stood; yield* scene_('not_greeted', function* () { N2.on = false; K2 = enter('K2'); const e = t; yield* go(K2, 2.2, 1.05); stood = t; yield* wait(Math.max(0, e + 15 - t)); ev('not_greeted', null, [K2], e, e + 15); });
    yield* scene_('help', function* () {
      const e = stood; yield* wait(16); N2.on = true; yield* go(N2, 3.1, 1.15); ev('unserved', null, [K2], e); const a = t;
      yield* talk([N2, K2, 'Dạ anh/chị cần em tìm giúp loại nào không ạ?'], [K2, N2, 'Mình tìm sữa chua ít đường.'], [N2, K2, 'Dạ sữa chua ở tủ mát, em dẫn mình qua ạ.']); ev('consult', N2, [K2], a);
    });
    yield* scene_('escort', function* () {
      const a = t; yield* both(go(N2, 1.35, 4.9, 0.85), (function* () { yield* wait(0.6); yield* go(K2, 1.35, 3.9); })()); ev('escort', N2, [K2], a);
      const b = t; yield* talk([N2, K2, 'Dạ loại ít đường ở ngăn này ạ.'], [K2, N2, 'Còn lốc nguyên không em?'], [N2, K2, 'Để em vào kho xem, mình chờ em chút nhé.']); ev('consult', N2, [K2], b);
    });
    yield* scene_('fetch', function* () {
      const a = t; yield* stock(N2, 9); yield* go(N2, 1.35, 4.9); ev('fetch', N2, [K2], a); const b = t;
      yield* talk([N2, K2, 'Dạ em gửi mình lốc mới ạ.'], [K2, N2, 'Cảm ơn em nhiều.']); ev('consult', N2, [K2], b); yield* both(go(N2, ...HOME), pay(K2, N1)); yield* leave(K2);
    });
    yield* scene_('lost', function* () {
      yield* stock(N2, 1); N2.on = false; const c = enter('K3'), e = t; yield* go(c, 3.4, 3.45); const a = t; yield* wait(27); ev('not_greeted', null, [c], e, e + 15); ev('unserved', null, [c], a); yield* leave(c); N2.on = true;
    });
    yield* go(N2, 3.0, 1.45); const busy = t;         // one stretch of restocking through the next two cases
    yield* scene_('ask_busy', function* () {
      const c = enter('K4'), e = t; yield* go(c, 4.6, 5.45); yield* wait(4); yield* go(c, 3.9, 1.4); ev('not_greeted', null, [c], e, e + 15); const a = t;
      yield* talk([c, N2, 'Em ơi, sữa hạt để ở đâu?'], [N2, c, 'Dạ cũng dãy sát tường này, phía gần quầy ạ.'], [c, N2, 'Cảm ơn em.']); ev('consult', N2, [c], a); yield* both(pay(c, N1), wait(9)); yield* leave(c);
    });
    yield* scene_('beside', function* () {          // the trap: near each other, nothing to do with each other
      const c = enter('K5'), e = t; yield* go(c, 4.6, 5.45); yield* wait(4); yield* go(c, 4.1, 1.4); ev('not_greeted', null, [c], e, e + 15); yield* wait(12); ev('restock', N2, [], busy); yield* leave(c);
    });
    yield* go(N2, ...HOME);
    yield* scene_('pass_by', function* () {         // the other trap: staff only walks past
      const c = enter('K6'), e = t; yield* both(go(c, 4.6, 5.5), go(N2, 5.5, 6.1)); yield* talk([N2, c, 'Dạ em chào anh/chị ạ!']); ev('greet', N2, [c], e); yield* go(c, 3.4, 3.4); yield* go(N2, 5.3, 3.5); yield* go(N2, 1.5, 3.55); yield* go(N2, 1.4, 5.7); yield* go(N2, ...HOME); yield* wait(2); yield* leave(c);
    });
    yield* scene_('family', function* () {
      const a = enter('K7'), e = t; yield* go(a, 4.4, 5.9); const b = enter('K8'), e2 = t; yield* both(go(a, 4.2, 5.4), go(b, 5.0, 5.5), go(N2, 5.6, 6.2)); yield* talk([N2, a, 'Dạ em chào cả nhà ạ!']); ev('greet', N2, [a], e); ev('greet', N2, [b], e2);
      yield* both(go(a, 1.4, 4.5), go(b, 1.4, 3.6)); yield* wait(6); yield* go(N2, 2.0, 5.3, 1.15); yield* go(N2, 1.65, 5.2); yield* go(N2, 1.75, 4.05); const s = t;
      yield* talk([N2, a, 'Dạ nhà mình chọn sữa chua cho mấy người ạ?'], [a, N2, 'Bốn người, bé thích vị dâu.'], [N2, a, 'Dạ vị dâu ở ngăn này ạ.']); ev('consult', N2, [a, b], s);
      yield* both(go(N2, ...HOME), (function* () { yield* go(a, 6.05, 5.35); })(), go(b, 6.05, 4.6)); const p = t; yield* wait(8); ev('checkout', N1, [a], p); ev('checkout', N1, [b], p); yield* leave(a, b); ev('group', null, [a, b], e);
    });
    yield* scene_('queue', function* () {
      const C = ['K9', 'K10', 'K11', 'K12'], c = [], at = [[6.05, 4.95], [6.05, 3.9], [6.05, 3.0], [6.05, 2.1]], E = [];
      for (const id of C) { const k = enter(id); E.push(t); c.push(k); jobs.push(go(k, ...at[c.length - 1])); yield* wait(7); ev('greet', N2, [k], E.at(-1), t); }
      yield* wait(5); const q = t - 7; let a = q - 14;
      for (let i = 0; i < 4; i++) { yield* wait(5); ev('checkout', N1, [c[i]], a); if (i === 1) ev('queue', null, c.slice(0, 4), q); const out = c[i]; jobs.push(leave(out)); yield* wait(1.4); yield* both(...c.slice(i + 1).map((k, j) => go(k, ...at[j]))); a = t; }
      yield* wait(3);
    });
    yield* scene_('no_cashier', function* () {
      yield* go(N1, 8.75, 2.2); N1.on = false; const c = enter('K13'), e = t; yield* wait(3); ev('greet', N2, [c], e); yield* go(c, 6.05, 4.95); const a = t; yield* wait(11); yield* go(N2, 7.0, 6.35); yield* go(N2, ...TILL); ev('till_unattended', null, [c], a); const b = t;
      yield* talk([N2, c, 'Dạ em xin lỗi để mình chờ, em tính tiền ngay ạ.'], [c, N2, 'Không sao em.']); yield* wait(3); ev('checkout', N2, [c], b); yield* leave(c); yield* go(N2, ...HOME); N1.on = true; yield* go(N1, ...TILL);
    });
    yield* scene_('pickup', function* () {
      const c = enter('K14'), e = t; yield* wait(3); ev('greet', N2, [c], e); yield* go(c, 6.05, 4.95); const a = t; yield* talk([c, N1, 'Mình tới lấy đơn đặt trên mạng.'], [N1, c, 'Dạ anh/chị cho em xin mã đơn ạ.']);
      yield* go(N1, 8.2, 5.2); yield* wait(3); yield* go(N1, ...TILL); yield* talk([N1, c, 'Dạ đơn của mình đây ạ.']); ev('checkout', N1, [c], a); yield* leave(c);
    });
    let K15; yield* scene_('tasting', function* () {
      K15 = enter('K15'); const e = t; yield* both(go(K15, 4.6, 5.6), (function* () { yield* wait(0.8); yield* go(N2, 5.5, 6.1); })());
      yield* talk([N2, K15, 'Dạ em chào anh/chị, bên em đang mời nếm thử sữa chua mới ạ.']); ev('greet', N2, [K15], e); yield* both(go(K15, -1.9, 4.65), go(N2, ...HOME)); const a = t;
      yield* talk([N3, K15, 'Dạ mời anh/chị nếm thử vị mới ạ.'], [K15, N3, 'Vị này ít ngọt nhỉ, ngon đấy.'], [N3, K15, 'Dạ loại này ở tủ mát, ngay phía bên kia vách ạ.']); yield* wait(2); ev('tasting', N3, [K15], a);
    });
    yield* scene_('rest', function* () { yield* go(K15, -1.95, 6.1); const a = t; yield* wait(30); ev('rest', null, [K15], a); yield* leave(K15); });
    yield* scene_('kids', function* () {
      const p = enter('K16'), e = t; yield* go(p, 4.4, 5.9); const k = enter('K17', { child: true }), e2 = t; yield* both(go(p, 4.2, 5.4), go(k, 5.0, 5.6), go(N2, 5.6, 6.2)); yield* talk([N2, p, 'Dạ em chào anh/chị và bé ạ! Bé qua góc tô màu chơi nhé.']); ev('greet', N2, [p], e); ev('greet', N2, [k], e2);
      yield* both(go(k, -1.95, 0.75), (function* () { yield* wait(0.8); yield* go(p, -1.05, 0.75); })()); const r = t; yield* wait(3); yield* go(p, 3.4, 3.45); yield* wait(6);
      yield* go(N2, 3.4, 6.1); const g = t; yield* wait(1); yield* go(N2, 4.35, 3.45); const b = t; yield* talk([N2, p, 'Dạ em gửi mình cái giỏ cho tiện ạ.'], [p, N2, 'Cảm ơn em, mình đang cần.']); yield* wait(1); hold(N2, 'basket', g, b + 3); ev('consult', N2, [p], b);
      yield* both(go(N2, ...HOME), wait(8)); yield* pay(p, N1); hold(p, 'basket', b + 3); yield* go(p, -1.05, 0.75); yield* wait(2); ev('rest', null, [k], r); yield* leave(p, k); ev('group', null, [p, k], e);
    });
    yield* wait(2);
  }
  const main = play(); for (let end = false; !end;) { end = main.next().done; for (let i = jobs.length - 1; i >= 0; i--) if (jobs[i].next().done) jobs.splice(i, 1); record(); t += DT; }
  scene.people = people.map(({ id, role, job, child, start, xy }) => ({ id, role, job, child, start, xy }));
  scene.staged = { cases, lines, props };
  return { scene, truth: { schema: 'interactions_truth/1', scene: scene.scene, events: truth.sort((a, b) => a.a - b.a) } };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const here = fileURLToPath(new URL('.', import.meta.url)), { scene, truth } = stage(JSON.parse(readFileSync(`${here}surroundings/store_model.json`, 'utf8')));
  writeFileSync(`${here}scenes/store_model.json`, JSON.stringify(scene)); writeFileSync(`${here}scenes/store_model_truth.json`, `${JSON.stringify(truth, null, 1)}\n`);
  console.log(`${scene.people.length} people, ${scene.staged.cases.length} cases, ${truth.events.length} true events, ${Math.round(scene.people[0].xy.length * DT)} s`);
}
