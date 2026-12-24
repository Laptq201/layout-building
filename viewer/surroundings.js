// Things around the shelves that the pipeline has no class for, measured by hand on the camera images, and a door guessed from
// them. Pure functions: scene in, scene out.
import { toPolygon } from './engine.js';

export const KINDS = { counter: 'Quầy thu ngân', table: 'Bàn', desk: 'Bàn', crates: 'Thùng hàng', rail: 'Giá treo', cart: 'Xe đẩy', pickup: 'Kệ đơn đặt trước', gifts: 'Bàn quà tặng', baskets: 'Giỏ xách', trolley: 'Xe đẩy hàng', bar: 'Quầy nếm thử', kids: 'Góc trẻ em', books: 'Kệ sách', carton: 'Hộp sữa trưng bày', cow: 'Bò sữa trang trí', sign: 'Biển tên', divider: 'Vách ngăn', barrier: 'Dây chắn xếp hàng' };
export const rectOf = (f, m = 0) => [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([i, j]) => { const u = i * (f.w / 2 + m), v = j * (f.d / 2 + m), c = Math.cos(f.a), s = Math.sin(f.a); return [f.x + u * c - v * s, f.y + u * s + v * c]; });
const inside = (x, y, poly) => { let r = false; for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) { const [a, b] = poly[i], [c, d] = poly[j]; if (b > y !== d > y && x < ((c - a) * (y - b)) / (d - b) + a) r = !r; } return r; };

/** Adds the measured things: they block the floor they stand on, name the Zone X blocks they explain, and move the stock point. */
export function applySurroundings(scene, sur) {
  if (!sur?.scenes?.includes(scene.scene)) return { ...scene, fixtures: [] };
  const named = sur.zone_x?.[scene.scene] || [], fixtures = [...sur.fixtures, ...named.filter(Boolean)].map((f, i) => ({ ...f, id: `F${i + 1}`, polygon: rectOf(f) })), G = scene.grid;
  const rows = G.rows.map((r, iy) => [...r].map((ch, ix) => { const x = G.x0 + (ix + 0.5) * G.cell, y = G.y0 + (iy + 0.5) * G.cell; return ch !== '#' && fixtures.some((f) => inside(x, y, f.polygon)) ? '#' : ch; }).join(''));
  const out = { ...scene, grid: { ...G, rows }, fixtures, zone_x: (scene.zone_x || []).filter((_, i) => named[i] === undefined) };
  return addStorage({ ...out, entry: sur.door || guessDoor(out) || scene.entry }, sur.storage);
}

/** A closed stock room outside the +x wall, made up: no camera, no recorded person, only simulated staff walk in and out.
 *  The floor grid grows by the room; a lane from its doorway to the nearest floor a camera saw is opened. */
export function addStorage(scene, o) {
  if (!o) return scene;
  const G = scene.grid, B = scene.boundary, { E } = edgeTowards(B, 0); if (!E) return scene;
  const s0 = Math.max(o.w / 2, Math.min(E.L - o.w / 2, (o.at - E.p[1]) / (E.e[1] || 1e-9))), out = [-E.n[0], -E.n[1]], at = (s, t) => [E.p[0] + E.e[0] * (s0 + s) + out[0] * t, E.p[1] + E.e[1] * (s0 + s) + out[1] * t];
  const D = Math.max(-o.w / 2 + 0.7, Math.min(o.w / 2 - 0.7, ((o.door ?? o.at) - E.p[1]) / (E.e[1] || 1e-9) - s0)), polygon = [at(-o.w / 2, 0), at(o.w / 2, 0), at(o.w / 2, o.d), at(-o.w / 2, o.d)];
  const nx = Math.max(G.nx, Math.ceil((Math.max(...polygon.map((p) => p[0])) + 0.3 - G.x0) / G.cell)), rows = G.rows.map((r) => [...r.padEnd(nx, '#')]);
  const cell = (x, y) => rows[Math.floor((y - G.y0) / G.cell)]?.[Math.floor((x - G.x0) / G.cell)];
  let lane = 0; while (lane < 4 && cell(...at(D, -0.3 - lane)) !== '.') lane += 0.1;
  for (let iy = 0; iy < rows.length; iy++) for (let ix = 0; ix < nx; ix++) {
    const x = G.x0 + (ix + 0.5) * G.cell - E.p[0], y = G.y0 + (iy + 0.5) * G.cell - E.p[1], s = x * E.e[0] + y * E.e[1] - s0, t = x * out[0] + y * out[1], thing = (scene.fixtures || []).some((f) => inside(x + E.p[0], y + E.p[1], f.polygon));
    if (!thing && ((Math.abs(s) < o.w / 2 - 0.15 && t > 0.15 && t < o.d - 0.15) || (Math.abs(s - D) < 0.45 && t > -0.35 - lane && t <= 0.2))) rows[iy][ix] = '.';
  }
  return { ...scene, grid: { ...G, nx, rows: rows.map((r) => r.join('')) }, stock: at(D, o.d * 0.6), storage: { polygon, door: at(D, 0), doorAt: D, w: o.w, d: o.d, a: Math.atan2(out[1], out[0]), centre: at(0, o.d / 2) } };
}
export const inStorage = (scene, x, y) => !!scene.storage && inside(x, y, scene.storage.polygon);

/** The outline's edge that faces most to +x (axis 0) or +y (axis 1), with its inward normal n * 1. */
function edgeTowards(B, axis) {
  const turn = Math.sign(B.reduce((s, p, i) => { const q = B[(i + 1) % B.length]; return s + p[0] * q[1] - q[0] * p[1]; }, 0)) || 1;
  const edges = B.map((p, i) => { const q = B[(i + 1) % B.length], L = Math.hypot(q[0] - p[0], q[1] - p[1]) || 1e-9, e = [(q[0] - p[0]) / L, (q[1] - p[1]) / L]; return { p, e, L, n: [-e[1] * turn, e[0] * turn] }; }).filter((e) => e.L > 2);
  return { turn, E: edges.length ? edges.reduce((a, b) => (b.n[axis] < a.n[axis] ? b : a)) : null };
}

/** No camera shows a door. The likeliest place on the street wall (+y): a free lane 1.6 m wide and 1.8 m deep, away from what stands
 *  there, near where people really walked, on floor a camera has seen. Returns a point 0.45 m inside the wall, or null. */
export function guessDoor(scene) {
  const B = scene.boundary, G = scene.grid, { E } = edgeTowards(B, 1); if (!E) return null;
  const things = [...(scene.fixtures || []).map((f) => f.polygon), ...scene.shelves.map((s) => s.polygon)];
  const walked = scene.people.flatMap((p) => p.xy.filter((q, i) => q && i % 10 === 0)), cell = (x, y) => G.rows[Math.floor((y - G.y0) / G.cell)]?.[Math.floor((x - G.x0) / G.cell)] ?? '#';
  let best = null;
  for (let u = 1.1; u <= E.L - 1.1; u += 0.1) {
    const at = (s, t) => [E.p[0] + E.e[0] * (u + s) + E.n[0] * t, E.p[1] + E.e[1] * (u + s) + E.n[1] * t];
    let room = Infinity, seen = 0, all = 0;
    for (let s = -0.8; s <= 0.81; s += 0.2) for (let t = 0.3; t <= 1.8; t += 0.25) { const [x, y] = at(s, t), c = cell(x, y); all++; if (c === '.') seen++; room = c === '#' ? 0 : Math.min(room, ...things.map((P) => toPolygon(x, y, P).d)); }
    if (room < 0.15) continue;
    const [x, y] = at(0, 0.45), near = walked.length ? Math.min(...walked.map((q) => Math.hypot(q[0] - x, q[1] - y))) : 0, score = Math.min(room, 1) + 0.6 * (seen / all) - 0.25 * near;
    if (!best || score > best.score + 1e-9) best = { score, x, y };
  }
  return best && [Math.round(best.x * 100) / 100, Math.round(best.y * 100) / 100];
}
