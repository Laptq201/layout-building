// Numbers from the recorded people only (simulated ones are never counted). Pure: no DOM, no three.js.
import { toPolygon } from './engine.js';
import { sectionAt } from './plan.js';

export const PLACES = { shelf: 'Xem kệ', counter: 'Ở quầy thu ngân', table: 'Ngồi ở bàn', other: 'Đi lại, chỗ khác' };
const DT = 0.5, GAP_S = 2, STOP_S = 3, VISIT_S = 5;
export const COUNTER_M = 1.0, SEAT_M = 0.65;
/** The table (a fixture with `seats`, its name) a point is at: within SEAT_M of its edge. Or undefined. */
export const tableAt = (scene, x, y) => { let best; for (const f of scene.fixtures || []) if (f.seats) { const d = Math.hypot(x - f.x, y - f.y) - f.w / 2; if (d <= SEAT_M && (!best || d < best.d)) best = { d, f }; } return best?.f; };

/** The recording as half-second samples per person: { id, s: [{ t, x, y, v, place, key }] }. key = shelf section or null. */
export function sample(scene, plan, { slowMps, shelfReachM }) {
  const counter = (scene.fixtures || []).find((f) => f.kind === 'counter' && !f.assumed), dt = scene.track_dt;
  const at = (p, t) => { const k = (t - p.start) / dt, i = Math.floor(k + 1e-6); if (i < 0 || i >= p.xy.length || !p.xy[i]) return null; const a = p.xy[i], b = p.xy[i + 1], u = Math.max(0, k - i); return b ? [a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u] : a; };
  const end = Math.max(0, ...scene.people.map((p) => p.start + (p.xy.length - 1) * dt));
  return { end, counter: !!counter, tables: (scene.fixtures || []).some((f) => f.seats), people: scene.people.map((p) => {
    const s = [];
    for (let t = 0; t <= end; t += DT) {
      const q = at(p, t); if (!q) continue;
      const f = at(p, t - DT) || q, g = at(p, t + DT) || q, span = (f !== q ? DT : 0) + (g !== q ? DT : 0), v = span ? Math.hypot(g[0] - f[0], g[1] - f[1]) / span : 0;
      let near = null; for (const x of scene.shelves) { const d = toPolygon(q[0], q[1], x.polygon).d; if (d <= shelfReachM && (!near || d < near.d)) near = { d, x }; }
      const c = counter ? toPolygon(q[0], q[1], counter.polygon).d : Infinity, slow = v < slowMps, atCounter = slow && c <= COUNTER_M && c < (near ? near.d : Infinity);
      const sec = slow && near && !atCounter ? sectionAt(near.x, plan.shelves[near.x.id], q[0], q[1]) : null;
      const seat = slow && !atCounter && !sec ? tableAt(scene, q[0], q[1])?.seats : null;
      s.push({ t, x: q[0], y: q[1], v, place: atCounter ? 'counter' : sec ? 'shelf' : seat ? 'table' : 'other', seat: seat || null, key: sec?.key || null, cat: sec?.cat || null, shelf: sec ? near.x.id : null });
    }
    return { id: p.id, s };
  }) };
}

/** Runs of samples with the same value of pick(sample), interruptions of up to GAP_S bridged. */
function runs(s, pick, gap = GAP_S) {
  const out = [];
  for (const q of s) { const k = pick(q); if (!k) continue; let r = null; for (let i = out.length - 1; i >= 0 && !r; i--) if (out[i].k === k) r = out[i]; if (r && r === out[out.length - 1] && q.t - r.b <= gap + DT) { r.b = q.t; r.s += DT; } else out.push({ k, a: q.t, b: q.t, s: DT }); }
  return out;
}

/** Everything the panel shows for t0 <= t <= t1. skip: ids left out (people marked as staff). */
export function analyse(S, { t0 = 0, t1 = S.end, skip = new Set() } = {}) {
  const people = [], sections = new Map(), n = Math.floor((t1 - t0) / DT) + 1, present = new Array(Math.max(0, n)).fill(0), use = { shelf: 0, counter: 0, table: 0, other: 0 }, seats = new Map();
  for (const p of S.people) {
    if (skip.has(p.id)) continue;
    const s = p.s.filter((q) => q.t >= t0 && q.t <= t1); if (!s.length) continue;
    const mine = { shelf: 0, counter: 0, table: 0, other: 0 }; let m = 0;
    for (const q of s) if (q.seat) { const e = seats.get(q.seat) || { name: q.seat, s: 0, who: new Set() }; e.s += DT; e.who.add(p.id); seats.set(q.seat, e); }
    s.forEach((q, i) => { present[Math.round((q.t - t0) / DT)]++; mine[q.place] += DT; const l = s[i - 1]; if (l && q.t - l.t <= DT * 1.5) { const d = Math.hypot(q.x - l.x, q.y - l.y); if (q.v > 0.15) m += d; } });
    for (const k in use) use[k] += mine[k];
    const looks = runs(s, (q) => q.key);
    for (const r of looks) { const e = sections.get(r.k) || { key: r.k, cat: s.find((q) => q.key === r.k).cat, shelf: r.k.split('/')[0], s: 0, stops: 0, who: new Set() }; e.s += r.s; if (r.s >= STOP_S) { e.stops++; e.who.add(p.id); } sections.set(r.k, e); }
    const bands = []; for (const q of s) { const l = bands[bands.length - 1]; if (l && l.place === q.place && q.t - l.b <= DT * 1.5) l.b = q.t; else bands.push({ place: q.place, a: q.t, b: q.t }); }
    for (const b of bands) b.b += DT;
    people.push({ id: p.id, seen: s.length * DT, m, ...mine, stops: looks.filter((r) => r.s >= STOP_S).length, visits: runs(s, (q) => (q.place === 'counter' ? 'c' : null)).filter((r) => r.s >= VISIT_S).length, bands });
  }
  let peak = { n: 0, t: t0 }; present.forEach((v, i) => { if (v > peak.n) peak = { n: v, t: t0 + i * DT }; });
  const total = use.shelf + use.counter + use.table + use.other, list = [...sections.values()].map((e) => ({ ...e, who: e.who.size })).sort((a, b) => b.s - a.s), sum = (k) => people.reduce((a, p) => a + p[k], 0);
  return { t0, t1, dt: DT, people, present, peak, use, total, sections: list, seats: [...seats.values()].map((e) => ({ ...e, who: e.who.size })).sort((a, b) => b.s - a.s), stops: sum('stops'), visits: sum('visits'), avgPresent: present.length ? present.reduce((a, b) => a + b, 0) / present.length : 0, avgSeen: people.length ? total / people.length : 0, avgWalk: people.length ? sum('m') / people.length : 0 };
}

/** Seconds spent per cell, smoothed: { x0, y0, cell, nx, ny, v, max }. Standing and walking both count. */
export function heat(S, { t0 = 0, t1 = S.end, skip = new Set(), only = null } = {}, box, cell = 0.1, sigma = 0.22) {
  const [x0, y0, x1, y1] = box, nx = Math.ceil((x1 - x0) / cell), ny = Math.ceil((y1 - y0) / cell), v = new Float32Array(nx * ny), r = Math.ceil((sigma * 3) / cell), K = []; let ks = 0;
  for (let j = -r; j <= r; j++) for (let i = -r; i <= r; i++) { const w = Math.exp(-((i * i + j * j) * cell * cell) / (2 * sigma * sigma)); K.push([i, j, w]); ks += w; }
  for (const p of S.people) if (!skip.has(p.id) && (!only || only === p.id)) for (const q of p.s) if (q.t >= t0 && q.t <= t1) {
    const cx = Math.floor((q.x - x0) / cell), cy = Math.floor((q.y - y0) / cell); for (const [i, j, w] of K) { const a = cx + i, b = cy + j; if (a >= 0 && b >= 0 && a < nx && b < ny) v[b * nx + a] += (DT * w) / ks; }
  }
  let max = 0; for (const a of v) if (a > max) max = a; return { x0, y0, cell, nx, ny, v, max };
}

export function toCsv(A, catName) {
  const q = (s) => `"${String(s).replaceAll('"', '""')}"`, r1 = (n) => Math.round(n * 10) / 10;
  return ['\ufeffMã người,Có mặt (giây),Quãng đường (m),Xem kệ (giây),Lượt dừng xem,Ở quầy (giây),Lượt tới quầy,Ngồi ở bàn (giây)', ...A.people.map((p) => [q(p.id), p.seen, r1(p.m), p.shelf, p.stops, p.counter, p.visits, p.table].join(',')), '', 'Ô kệ,Nhóm hàng (bảng mẫu),Xem (giây),Lượt dừng,Số mã người', ...A.sections.map((s) => [q(s.key), q(catName(s.cat)), s.s, s.stops, s.who].join(','))].join('\r\n');
}
