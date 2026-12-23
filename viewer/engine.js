// The store's rule engine: no DOM, no three.js. People come from recorded tracks (their positions are data, the engine
// never moves them and never puts words in their mouth) or from the simulation (the engine walks them).
import { Nav, pathLength } from './nav.js';
import { CATS, cleanPlan, sectionAt } from './plan.js';
import { DEFAULT_RULES, DEFAULT_SCRIPTS, GREETINGS, personName } from './rules.js';

const STEP = 0.1, REVEAL_M = 0.45, APART_M = 0.5, dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
const SERVABLE = new Set(['idle', 'return', 'restock', 'fetch']), INTERRUPTIBLE = new Set(['idle', 'return', 'restock']);

/** Distance from a point to a polygon's edge (0 inside) and the closest point of the edge. */
export function toPolygon(x, y, poly) {
  let best = Infinity, at = poly[0], inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [ax, ay] = poly[j], [bx, by] = poly[i], dx = bx - ax, dy = by - ay;
    const k = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy || 1))), px = ax + dx * k, py = ay + dy * k, d = Math.hypot(x - px, y - py);
    if (d < best) { best = d; at = [px, py]; }
    if (ay > y !== by > y && x < ((bx - ax) * (y - ay)) / (by - ay) + ax) inside = !inside;
  }
  return { d: inside ? 0 : best, at };
}
const mulberry = (a) => () => { a = (a + 0x6d2b79f5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };

export function createStore(scene, { rules: R0 = DEFAULT_RULES, scripts = DEFAULT_SCRIPTS, plan: P0 = null, seed = 1 } = {}) {
  let plan = P0 && cleanPlan(P0, scene), stats = new Map();     // stats: section -> seconds customers stood there, and stops of 3 s or more
  const rules = structuredClone(R0), nav = new Nav(scene.grid), actors = new Map(), events = [];
  let rnd, time = 0, tracksOn = true, count, scriptNo, restocked, contacts, fresh, freshAt;
  const roles = new Map(), pick = (a) => a[Math.floor(rnd() * a.length)], all = () => [...actors.values()];
  const name = (a) => (a.source === 'track' ? personName(a.id) : a.role === 'staff' ? `NV ảo ${a.id.slice(2)}` : `Khách ${a.id.slice(2)}`);
  const log = (type, text, o = {}) => { events.push({ t: Math.round(time * 100) / 100, type, ...o, text }); if (events.length > 400) events.splice(0, events.length - 400); };
  const setState = (a, s) => { if (a.state !== s) { a.state = s; a.sinceState = time; } };
  const face = (a, x, y) => { if (Math.hypot(x - a.x, y - a.y) > 0.02) a.heading = Math.atan2(y - a.y, x - a.x); };
  const make = (o) => ({ x: 0, y: 0, heading: Math.PI / 2, speed: 0, visible: true, state: 'idle', carry: null, say: null, dwellS: 0, shelf: null, with: null, sinceState: time, lapse: 0, greeted: false, coolUntil: 0, path: null, goal: null, job: null, ...o });

  /* ---------- recorded people ---------- */
  function trackAt(p, t) {
    const k = (t - p.start) / scene.track_dt, i = Math.floor(k + 1e-6); if (i < 0 || k > p.xy.length - 1 + 1e-6) return null;
    const a = p.xy[i], b = p.xy[Math.min(p.xy.length - 1, i + 1)]; if (!a) return null;
    const u = Math.max(0, k - i); return b ? [a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u] : a;
  }
  function moveTracks() {
    for (const p of scene.people) {
      const a = actors.get(p.id), q = tracksOn ? trackAt(p, time) : null, was = a.visible; a.visible = !!q;
      if (!q) { a.speed = 0; a.dwellS = 0; a.shelf = null; continue; }
      [a.x, a.y] = q; if (!was) a.dwellS = 0;
      const from = trackAt(p, time - 0.5), to = trackAt(p, time + 0.5), f = from || q, g = to || q, span = (from ? 0.5 : 0) + (to ? 0.5 : 0);
      const d = Math.hypot(g[0] - f[0], g[1] - f[1]); a.speed = span ? d / span : 0;
      if (d > 0.12) a.heading = Math.atan2(g[1] - f[1], g[0] - f[0]);
      const n = nav.reveal(...q, REVEAL_M).length; fresh += n;
      setState(a, a.with ? 'talk' : a.speed < rules.slowMps && a.dwellS > 0 ? 'browse' : 'walk');
      if (!was && a.role === 'customer') newcomer(a);
    }
    if (fresh * nav.cell ** 2 > 0.05 && time - freshAt >= 5) { log('revealed', `Hiện thêm ${(fresh * nav.cell ** 2).toFixed(1).replace('.', ',')} m² sàn vì có người đi qua`); fresh = 0; freshAt = time; }
  }

  /* ---------- walking (simulated people only) ---------- */
  const crowd = (me) => all().filter((b) => b !== me && b.visible && b.speed < 0.2).map((b) => [b.x, b.y]);
  const taken = (x, y, me) => all().some((b) => b !== me && b.visible && Math.hypot((b.goal ? b.goal[0] : b.x) - x, (b.goal ? b.goal[1] : b.y) - y) < APART_M);
  function goTo(a, x, y) { const p = nav.path(a.x, a.y, x, y, crowd(a)); a.path = p ? p.slice(1) : null; a.goal = p ? p[p.length - 1] : null; return !!p; }
  function halt(a) { a.path = null; a.goal = null; a.speed = 0; }
  function walk(a, dt) {                          // true once there
    if (!a.path) { a.speed = 0; return true; }
    const v = rules.walkMps[a.role]; let left = v * dt;
    while (left > 0 && a.path.length) {
      const [x, y] = a.path[0], d = Math.hypot(x - a.x, y - a.y);
      if (d > 0.02) face(a, x, y);
      if (d <= left) { a.x = x; a.y = y; left -= d; a.path.shift(); } else { a.x += ((x - a.x) / d) * left; a.y += ((y - a.y) / d) * left; left = 0; }
    }
    if (a.path.length) { a.speed = v; return false; }
    a.path = null; a.speed = 0; return true;
  }
  /** A free place to stand at a shelf: {spot, at} (at = the point of the shelf's edge it faces). */
  function shelfSpot(a, shelf) {
    const P = shelf.polygon; let best = null;
    for (let k = 0; k < 24 && !best; k++) {
      const i = Math.floor(rnd() * P.length), [ax, ay] = P[i], [bx, by] = P[(i + 1) % P.length], L = Math.hypot(bx - ax, by - ay), u = 0.1 + rnd() * 0.8;
      if (L < 0.6) continue;
      const ex = ax + (bx - ax) * u, ey = ay + (by - ay) * u;
      for (const s of [-1, 1]) {
        const x = ex + (s * (by - ay) / L) * 0.55, y = ey - (s * (bx - ax) / L) * 0.55;
        if (toPolygon(x, y, P).d < 0.4 || !nav.isWalkable(x, y) || taken(x, y, a)) continue;
        if (nav.path(a.x, a.y, x, y)) { best = { spot: [x, y], at: [ex, ey] }; break; }
      }
    }
    return best;
  }

  /* ---------- staff ---------- */
  const goHome = (a) => { halt(a); a.job = null; a.with = null; a.carry = null; a.say = null; const s = homeSpot(a); setState(a, goTo(a, ...s) ? 'return' : 'idle'); };
  function homeSpot(a) {
    for (let r = 0; r < 2.5; r += 0.6) for (let k = 0; k < 8; k++) { const x = scene.home[0] + Math.cos(k * 0.785) * r, y = scene.home[1] + Math.sin(k * 0.785) * r; if (nav.isWalkable(x, y) && !taken(x, y, a)) return [x, y]; }
    return scene.home;
  }
  function newcomer(c) {
    if (c.greeted) return; c.greeted = true; if (!rules.greet.on) return;
    const s = all().filter((a) => a.source === 'sim' && a.role === 'staff' && INTERRUPTIBLE.has(a.state) && dist(a, c) <= rules.greet.radiusM).sort((a, b) => dist(a, c) - dist(b, c))[0];
    if (!s) return;
    s.greet = { until: time + rules.greet.forS, who: c.id, back: s.state }; s.speed = 0; setState(s, 'greet'); s.say = { text: pick(GREETINGS), until: s.greet.until };
    log('greet', `${name(s)} chào ${name(c)}`, { staff: s.id, customer: c.id });
  }
  /** Where to stand by a customer: about standM away, on their side of the shelves, nobody there. */
  function besideOf(s, c) {
    const out = [];
    for (let k = 0; k < 16; k++) {
      const h = (k * Math.PI) / 8, m = rules.approach.standM, x = c.x + Math.cos(h) * m, y = c.y + Math.sin(h) * m;
      if (!nav.isWalkable(x, y) || taken(x, y, s) || !nav.line(x, y, c.x + Math.cos(h) * 0.3, c.y + Math.sin(h) * 0.3)) continue;
      out.push([x, y, Math.hypot(x - s.x, y - s.y) + (nav.clearance()[nav.index(x, y)] ? 0.6 : 0)]);
    }
    return out.sort((p, q) => p[2] - q[2])[0] || null;
  }
  function planTo(s, c) { const p = besideOf(s, c); return !!p && goTo(s, p[0], p[1]); }
  function callStaff() {
    if (!rules.approach.on) return;
    const waiting = all().filter((c) => c.role === 'customer' && c.visible && !c.with && time >= c.coolUntil && c.dwellS >= rules.approach.dwellS).sort((a, b) => b.dwellS - a.dwellS);
    for (const c of waiting) {
      let best = null;
      for (const s of all()) if (s.source === 'sim' && s.role === 'staff' && SERVABLE.has(s.state)) { const p = nav.path(s.x, s.y, c.x, c.y), d = p && pathLength(p); if (p && (!best || d < best.d)) best = { s, d }; }
      if (!best) return;                          // nobody free (or nobody who can get there)
      const { s } = best, old = { path: s.path, goal: s.goal }; if (!planTo(s, c)) { Object.assign(s, old); continue; }
      if (s.carry === 'box') { s.carry = null; log('box_dropped', `${name(s)} đặt thùng hàng xuống để ra với khách`, { staff: s.id }); }
      s.job = { customer: c.id, from: [c.x, c.y], seen: [c.x, c.y] }; s.with = c.id; c.with = s.id; setState(s, 'approach');
      log('approach', `${name(s)} tới chỗ ${name(c)}, đã đứng ở kệ ${c.shelf}${c.section ? ` (${CATS[c.section.cat].name})` : ''} ${Math.round(c.dwellS)} giây`, { staff: s.id, customer: c.id, shelf: c.shelf, section: c.section?.key });
    }
  }
  function release(s, c, cooldown) { if (c) { c.with = null; if (cooldown) c.coolUntil = time + rules.approach.cooldownS; } goHome(s); }
  function startConsult(s, c) {
    if (!rules.consult.on || !scripts.length) { release(s, c, true); return; }
    const cat = c.section?.cat, fit = cat ? scripts.filter((x) => x.cats?.includes(cat)) : [], pool = fit.length ? fit : cat ? scripts.filter((x) => !x.cats) : scripts, from = pool.length ? pool : scripts;
    const what = cat && cat !== 'other' ? CATS[cat].name.toLowerCase() : 'các sản phẩm sữa', sc = from[scriptNo++ % from.length];
    const lines = sc.lines.filter((l) => c.source === 'sim' || l.who === 'staff').map((l) => ({ ...l, text: l.text.replaceAll('{nhóm}', what) }));
    s.job = { ...s.job, lines, k: -1, next: time, handed: false }; halt(s); s.goal = [s.x, s.y]; setState(s, 'consult');
    if (c.source === 'sim') { halt(c); setState(c, 'talk'); }
    log('consult_start', `${name(s)} tư vấn ${name(c)}: ${sc.title}`, { staff: s.id, customer: c.id });
  }
  function consult(s, c) {
    const J = s.job; face(s, c.x, c.y); if (c.source === 'sim') face(c, s.x, s.y);
    if (!c.visible || dist(s, c) > rules.approach.leaveM) { log('consult_cut', `${name(c)} rời đi khi ${name(s)} đang tư vấn`, { staff: s.id, customer: c.id }); if (c.source === 'sim') c.say = null; release(s, c, true); return; }
    if (time < J.next) return;
    J.k++; const l = J.lines[J.k];
    if (!l) {
      log('consult_done', `${name(s)} tư vấn xong cho ${name(c)}`, { staff: s.id, customer: c.id });
      if (c.source === 'sim') { if (J.handed) c.carry = 'product'; c.browseTill = time + 3; setState(c, 'browse'); }
      release(s, c, true); return;
    }
    J.next = time + rules.consult.lineS; const who = l.who === 'staff' ? s : c;
    if (l.who === 'staff') { if (l.action === 'offer' && rules.offer.on) { s.carry = 'product'; J.handed = true; J.after = 1; } else if (s.carry === 'product' && J.after-- <= 0) s.carry = null; }
    who.say = { text: l.text, until: J.next - 0.15 }; log('line', `${name(who)}: ${l.text}`, { staff: s.id, customer: c.id });
  }
  function staffStep(s, dt) {
    if (s.greet) {
      const c = actors.get(s.greet.who); if (c?.visible) face(s, c.x, c.y);
      if (time < s.greet.until) { s.speed = 0; return; }
      const back = s.greet.back; s.greet = null; setState(s, back);
    }
    const J = s.job, c = J?.customer && actors.get(J.customer);
    if (s.state === 'approach') {
      if (!c || !c.visible) { release(s, c, false); return; }
      if (Math.hypot(c.x - J.from[0], c.y - J.from[1]) > rules.approach.leaveM && c.speed >= rules.slowMps) { log('missed', `${name(c)} đi mất trước khi ${name(s)} tới`, { staff: s.id, customer: c.id }); release(s, c, false); return; }
      if (Math.hypot(c.x - J.seen[0], c.y - J.seen[1]) > 0.5) { J.seen = [c.x, c.y]; if (!planTo(s, c)) { release(s, c, false); return; } }
      if (walk(s, dt)) { if (dist(s, c) <= rules.approach.standM + 0.6) startConsult(s, c); else if (!planTo(s, c)) release(s, c, false); }
    } else if (s.state === 'consult') { if (c) consult(s, c); else release(s, null, false); }
    else if (s.state === 'return') { if (walk(s, dt)) { setState(s, 'idle'); s.goal = [s.x, s.y]; } }
    else if (s.state === 'fetch') {
      if (!walk(s, dt)) return;
      if (!s.carry) {                              // at the stock: take a box to the shelf that has waited longest
        const busy = new Set(all().filter((b) => b !== s && b.job?.shelf).map((b) => b.job.shelf));
        const next = scene.shelves.filter((x) => !busy.has(x.id)).sort((a, b) => (restocked.get(a.id) ?? -1) - (restocked.get(b.id) ?? -1));
        for (const x of next) { const p = shelfSpot(s, x); if (p && goTo(s, ...p.spot)) { s.carry = 'box'; s.job = { shelf: x.id, at: p.at }; log('fetch', `${name(s)} ôm thùng hàng ra kệ ${x.id}`, { staff: s.id, shelf: x.id }); return; } }
        goHome(s);
      } else { s.carry = null; setState(s, 'restock'); s.job.until = time + rules.restock.workS; log('restock_start', `${name(s)} xếp hàng lên kệ ${J.shelf}`, { staff: s.id, shelf: J.shelf }); }
    } else if (s.state === 'restock') {
      s.speed = 0; face(s, ...J.at);
      if (time >= J.until) { restocked.set(J.shelf, time); log('restock_done', `${name(s)} xếp xong kệ ${J.shelf}`, { staff: s.id, shelf: J.shelf }); goHome(s); }
    } else if (rules.restock.on && scene.shelves.length && time - s.sinceState >= rules.restock.idleS) {
      const free = all().filter((b) => b.job?.shelf || (b !== s && b.state === 'fetch')).length < scene.shelves.length;
      if (free && goTo(s, ...scene.stock)) setState(s, 'fetch'); else s.sinceState = time;
    }
  }

  /* ---------- simulated customers ---------- */
  function nextVisit(c) {
    while (c.visits.length) { const x = scene.shelves.find((q) => q.id === c.visits[0]), p = shelfSpot(c, x); c.visits.shift(); if (p && goTo(c, ...p.spot)) { c.at = p.at; setState(c, 'walk'); return; } }
    setState(c, 'leave'); if (!goTo(c, ...scene.entry)) c.path = null;
  }
  function customerStep(c, dt) {
    if (c.state === 'talk') { c.speed = 0; if (!c.with) { c.browseTill = time + 2; setState(c, 'browse'); } return; }
    if (c.state === 'enter') nextVisit(c);
    if (c.state === 'walk') { if (walk(c, dt)) { setState(c, 'browse'); c.browseTill = time + 10 + rnd() * 10; } }
    else if (c.state === 'browse') { c.speed = 0; if (!c.with) face(c, ...c.at); if (time >= c.browseTill && !c.with) nextVisit(c); }
    else if (c.state === 'leave' && walk(c, dt)) { log('customer_left', `${name(c)} ra về${c.carry ? ', mang theo sản phẩm' : ''}`, { customer: c.id }); actors.delete(c.id); }
  }

  /* ---------- what a camera could tell ---------- */
  function nearShelf(x, y) { let near = null; for (const s of scene.shelves) { const d = toPolygon(x, y, s.polygon).d; if (d <= rules.shelfReachM && (!near || d < near.d)) near = { d, id: s.id, s }; } return near; }
  /** Adds dt of looking (sec = the section, or null while walking on) to the counts of what customers stop at. */
  function look(a, sec, dt) {
    if (!sec) { if (a.look && (a.look.off += dt) > 2) a.look = null; return; }
    if (a.look?.key !== sec.key) a.look = { key: sec.key, s: 0, off: 0 };
    const k = stats.get(sec.key) || { s: 0, stops: 0 }, was = a.look.s; stats.set(sec.key, k);
    a.look.off = 0; a.look.s += dt; k.s += dt; if (was < 3 && a.look.s >= 3) k.stops++;
  }
  function dwell(a, dt) {
    const near = nearShelf(a.x, a.y), at = near && a.speed < rules.slowMps ? near : null; a.section = at && plan ? sectionAt(at.s, plan.shelves[at.id], a.x, a.y) : null;
    if (a.role === 'customer') look(a, a.section, dt);
    if (near && a.speed < rules.slowMps) { a.dwellS += dt; a.lapse = 0; a.shelf = near.id; } else { a.shelf = null; if ((a.lapse += dt) > 1) a.dwellS = 0; }
  }
  function observe(dt) {
    if (!rules.observe.on) return;
    for (const s of all()) if (s.source === 'track' && s.role === 'staff' && s.visible) {
      const c = all().filter((x) => x.role === 'customer' && x.visible && x.speed < rules.slowMps && dist(s, x) <= rules.observe.nearM).sort((a, b) => dist(a, s) - dist(b, s))[0];
      const k = contacts.get(s.id) || { s: 0, off: 0, told: false }; contacts.set(s.id, k);
      if (c && s.speed < rules.slowMps) { k.s += dt; k.off = 0; if (!k.told && k.s >= rules.observe.forS) { k.told = true; log('observed_contact', `${name(s)} (nhân viên thật) đứng cạnh ${name(c)}, có thể đang tư vấn`, { staff: s.id, customer: c.id }); } }
      else if ((k.off += dt) > 1) Object.assign(k, { s: 0, told: false });
    }
  }

  function tick(dt) {
    time += dt; moveTracks();
    for (const a of all()) { if (a.say && time >= a.say.until) a.say = null; if (a.source === 'sim') (a.role === 'staff' ? staffStep : customerStep)(a, dt); }
    for (const a of actors.values()) if (a.visible) dwell(a, dt);
    observe(dt); callStaff();
  }
  function newStaff(id) { const a = make({ id, role: 'staff', source: 'sim' }); [a.x, a.y] = nav.nearestFree(...homeSpot(a)) || scene.home; a.goal = [a.x, a.y]; actors.set(id, a); return a; }
  function seek(t) {
    const staff = all().filter((a) => a.source === 'sim' && a.role === 'staff').map((a) => a.id);
    actors.clear(); events.length = 0; nav.resetReveal(); rnd = mulberry(seed); time = Math.max(0, t); scriptNo = 0; fresh = 0; freshAt = time; restocked = new Map(); contacts = new Map(); stats = new Map(); count = { ...count, c: 0 };
    for (const p of scene.people) {
      actors.set(p.id, make({ id: p.id, role: roles.get(p.id) || (p.role === 'staff' ? 'staff' : 'customer'), job: p.job || null, child: !!p.child, source: 'track', visible: false, state: 'walk' }));
      if (tracksOn) for (let k = 0, n = Math.round(time / STEP); k <= n; k++) { const q = trackAt(p, k * STEP); if (q) { nav.reveal(...q, REVEAL_M); } }
    }
    if (tracksOn && plan) for (const p of scene.people) {      // what the recording showed before this moment, in half seconds
      const a = actors.get(p.id); if (a.role !== 'customer') continue;
      for (let t = 0; t < time - 0.25; t += 0.5) {
        const q = trackAt(p, t), f = trackAt(p, t - 0.5) || q, g = trackAt(p, t + 0.5) || q; if (!q) { a.look = null; continue; }
        const span = (f !== q ? 0.5 : 0) + (g !== q ? 0.5 : 0), slow = !span || Math.hypot(g[0] - f[0], g[1] - f[1]) / span < rules.slowMps, n = slow && nearShelf(...q);
        look(a, n ? sectionAt(n.s, plan.shelves[n.id], ...q) : null, 0.5);
      }
    }
    if (tracksOn) for (const p of scene.people) if (trackAt(p, time)) actors.get(p.id).greeted = true;   // was there already
    moveTracks(); fresh = 0; for (const id of staff) newStaff(id);
  }
  count = { s: 0, c: 0 }; seek(0);

  return {
    get time() { return time; }, get plan() { return plan; }, get stats() { return stats; },
    setPlan(p) { plan = cleanPlan(p, scene); stats = new Map(); for (const a of all()) a.look = null; }, nav, actors, events, rules, seek, reset: () => seek(0),
    step(dt) { for (let left = dt; left > 1e-9; left -= STEP) tick(Math.min(STEP, left)); },
    setRole(id, role) { const a = actors.get(id); if (a?.source !== 'track') return; roles.set(id, role); a.role = role; const s = a.with && actors.get(a.with); if (s) release(s, a, false); },
    setTracks(on) { tracksOn = on; seek(time); },
    addStaff: () => newStaff(`${scene.people.some((p) => /^NV/.test(p.id)) ? 'NA' : 'NV'}${++count.s}`),      // staged staff are NV1, NV2 already
    addCustomer() {
      const id = `KH${++count.c}`, a = make({ id, role: 'customer', source: 'sim', state: 'enter', visits: [], browseTill: 0 }); [a.x, a.y] = nav.nearestFree(...scene.entry) || scene.entry;
      const ids = scene.shelves.map((s) => s.id); for (let k = 0, n = ids.length ? 2 + Math.floor(rnd() * 2) : 0; k < n; k++) a.visits.push(ids[(k + Math.floor(rnd() * ids.length)) % ids.length]);
      actors.set(id, a); log('customer_in', `${name(a)} vào cửa hàng`, { customer: id }); newcomer(a); return a;
    },
    remove(id) {
      const a = actors.get(id); if (a?.source !== 'sim') return; const o = a.with && actors.get(a.with); actors.delete(id);
      if (o) { if (o.role === 'staff') goHome(o); else o.with = null; }
    },
  };
}
