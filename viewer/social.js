// What recorded people do WITH each other and with the shop, read from their positions alone. Pure: no DOM, no three.js.
// A position says "stood side by side for 12 s", never "talked": the wording everywhere keeps to that.
const DT = 0.5;
export const SOCIAL = { nearM: 1.25, nearS: 4, walkM: 1.6, walkS: 3, walkMps: 0.45, gapS: 1.5, shelfS: 5, counterS: 5, counterPairM: 2.2 };
export const EPISODES = { together: 'Đứng cạnh nhau', counter: 'Gặp nhau ở quầy', walk: 'Đi cùng nhau', shelf: 'Dừng xem kệ', till: 'Ở quầy thu ngân', seat: 'Ngồi cùng bàn', sit: 'Ngồi ở bàn' };

/** S = insights.sample(). Returns episodes [{ kind, ids, a, b, x, y, cat, key }] sorted by start. */
export function episodes(S, o = SOCIAL) {
  const at = S.people.map((p) => new Map(p.s.map((q) => [Math.round(q.t / DT), q]))), n = Math.round(S.end / DT), out = [];
  const collect = (kind, ids, min, test) => {
    let r = null; const close = () => { if (r && r.b - r.a >= min - 1e-9) { const m = r.pts[Math.floor(r.pts.length / 2)], cats = {}; for (const p of r.pts) if (p.cat) cats[p.key] = (cats[p.key] || 0) + 1; const key = Object.keys(cats).sort((x, y) => cats[y] - cats[x])[0] || null; out.push({ kind, ids, a: r.a, b: r.b, x: m.x, y: m.y, key, cat: key ? r.pts.find((p) => p.key === key).cat : null }); } r = null; };
    for (let i = 0; i <= n; i++) { const p = test(i), t = i * DT; if (p) { if (!r) r = { a: t, b: t, pts: [] }; r.b = t + DT; r.pts.push(p); } else if (r && t - r.b > o.gapS) close(); }
    close();
  };
  S.people.forEach((p, i) => {
    collect('till', [p.id], o.counterS, (k) => { const q = at[i].get(k); return q?.place === 'counter' ? q : null; });
    collect('shelf', [p.id], o.shelfS, (k) => { const q = at[i].get(k); return q?.place === 'shelf' ? q : null; });
    collect('sit', [p.id], o.counterS, (k) => { const q = at[i].get(k); return q?.place === 'table' ? q : null; });
    for (let j = i + 1; j < S.people.length; j++) {
      const ids = [p.id, S.people[j].id], pair = (k) => { const a = at[i].get(k), b = at[j].get(k); return a && b ? { a, b, d: Math.hypot(a.x - b.x, a.y - b.y), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 } : null; };
      const still = (q) => q.a.v < o.walkMps && q.b.v < o.walkMps;
      collect('counter', ids, o.nearS, (k) => { const q = pair(k); return q && q.d <= o.counterPairM && still(q) && q.a.place === 'counter' && q.b.place === 'counter' ? q : null; });
      collect('together', ids, o.nearS, (k) => { const q = pair(k); return q && q.d <= o.nearM && still(q) && !(q.a.place === 'counter' && q.b.place === 'counter') && !(q.a.seat && q.a.seat === q.b.seat) ? { x: q.x, y: q.y, cat: q.a.cat || q.b.cat, key: q.a.key || q.b.key } : null; });
      collect('seat', ids, o.nearS, (k) => { const q = pair(k); return q && q.a.seat && q.a.seat === q.b.seat ? q : null; });
      collect('walk', ids, o.walkS, (k) => { const q = pair(k), f = pair(k - 1), g = pair(k + 1); if (!q || !f || !g || q.d > o.walkM || q.a.v < o.walkMps || q.b.v < o.walkMps) return null; const ax = g.a.x - f.a.x, ay = g.a.y - f.a.y, bx = g.b.x - f.b.x, by = g.b.y - f.b.y; return ax * bx + ay * by > 0.6 * Math.hypot(ax, ay) * Math.hypot(bx, by) ? q : null; });
    }
  });
  return out.sort((x, y) => x.a - y.a || x.b - y.b);
}
/** Who most likely serves at the till: at the counter for the longest, at least 40% of the time seen and twice the next. Or null. */
export function likelyCashier(S) {
  const r = S.people.map((p) => ({ id: p.id, s: p.s.filter((q) => q.place === 'counter').length * DT, seen: p.s.length * DT })).sort((a, b) => b.s - a.s);
  return r[0] && r[0].s >= 20 && r[0].s >= 0.4 * r[0].seen && r[0].s >= 2 * (r[1]?.s || 0) ? { id: r[0].id, s: r[0].s, share: r[0].s / r[0].seen } : null;
}
