// People and shelves of the map drawn on the camera video: if the map is right, every marker sits on a person and moves with them.
const HEAD_M = 1.7;

/** World point (metres) -> [u, v] in the camera's own pixels, or null behind it. */
export function project(P, x, y, z = 0) {
  const w = P[2][0] * x + P[2][1] * y + P[2][2] * z + P[2][3]; if (w <= 0.05) return null;
  return [(P[0][0] * x + P[0][1] * y + P[0][2] * z + P[0][3]) / w, (P[1][0] * x + P[1][1] * y + P[1][2] * z + P[1][3]) / w];
}
/** Feet and head of a standing person in one camera; null when the middle of the body is outside its image. */
export function bodyIn(cam, x, y) {
  const a = project(cam.P, x, y, 0), b = project(cam.P, x, y, HEAD_M); if (!a || !b) return null;
  const u = (a[0] + b[0]) / 2, v = (a[1] + b[1]) / 2, [W, H] = cam.size; return u < 0 || v < 0 || u >= W || v >= H ? null : { foot: a, head: b };
}

/** Where the camera hangs: the point its 3x4 matrix sends nowhere. */
export function eye(P) {
  const [a, b, c] = P, X = (u, v) => [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]], bc = X(b, c), ca = X(c, a), ab = X(a, b), det = a[0] * bc[0] + a[1] * bc[1] + a[2] * bc[2];
  return [0, 1, 2].map((i) => -(bc[i] * a[3] + ca[i] * b[3] + ab[i] * c[3]) / det);
}
const within = (x, y, poly) => { let r = false; for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) { const [a, b] = poly[i], [c, d] = poly[j]; if (b > y !== d > y && x < ((c - a) * (y - b)) / (d - b) + a) r = !r; } return r; };
const SHELF_M = 1.7, CHEST_M = 1.2;
/** The camera that shows this person best: large, whole, not behind a shelf or somebody else. Index into cams, or -1.
 *  keep = the one on screen, left only for a clearly better one. */
export function bestCam(cams, x, y, keep = -1, { shelves = [], others = [] } = {}) {
  const size = cams.map((c) => {
    const b = bodyIn(c, x, y); if (!b) return 0; const [W, H] = c.size, ins = ([u, v]) => u > W * 0.03 && u < W * 0.97 && v > 0 && v < H, h = Math.hypot(b.foot[0] - b.head[0], b.foot[1] - b.head[1]), e = (c.eye ||= eye(c.P)), far = Math.hypot(e[0] - x, e[1] - y);
    const mid = (b.foot[0] + b.head[0]) / 2 / W; let k = (ins(b.foot) ? 1 : 0.85) * (ins(b.head) ? 1 : 0.5) * (mid > 0.1 && mid < 0.9 ? 1 : 0.4);
    for (let i = 1; i < 40; i++) { const u = i / 40, z = CHEST_M + (e[2] - CHEST_M) * u; if (z < SHELF_M && shelves.some((s) => within(x + (e[0] - x) * u, y + (e[1] - y) * u, s))) { k *= 0.3; break; } }
    for (const [ox, oy] of others) { const o = bodyIn(c, ox, oy); if (o && Math.hypot(e[0] - ox, e[1] - oy) < far && Math.abs((o.foot[0] + o.head[0] - b.foot[0] - b.head[0]) / 2) < 0.28 * h) { k *= 0.5; break; } }
    return Math.min(h, H * 0.7) * k;
  });
  const i = size.indexOf(Math.max(...size)); return size[i] <= 0 ? -1 : keep >= 0 && size[keep] * 1.35 >= size[i] ? keep : i;
}

/** cams: in the order of the tiles, two per row. people: [{ id, x, y, color, on, dim }], shapes: [{ polygon, color }].
 *  Returns where each marker was put, in canvas pixels: [{ id, x, y, r }]. */
export function drawOverlay(cv, cams, people, shapes, zoom = 1) {
  const g = cv.getContext('2d'), tw = cv.width / 2, th = cv.height / Math.ceil(cams.length / 2), hits = []; g.clearRect(0, 0, cv.width, cv.height);
  cams.forEach((cam, i) => {
    const ox = (i % 2) * tw, oy = Math.floor(i / 2) * th, k = tw / cam.size[0], px = Math.max(1, tw / (420 * zoom)); g.save(); g.beginPath(); g.rect(ox, oy, tw, th); g.clip(); g.translate(ox, oy);
    for (const s of shapes) { const q = s.polygon.map((p) => project(cam.P, p[0], p[1])); if (q.some((p) => !p)) continue; g.beginPath(); q.forEach((p, j) => g[j ? 'lineTo' : 'moveTo'](p[0] * k, p[1] * k)); g.closePath(); g.lineWidth = 2 * px; g.strokeStyle = s.color; g.stroke(); }
    const put = [], seen = people.map((p) => ({ p, b: bodyIn(cam, p.x, p.y) })).filter((q) => q.b).sort((a, b) => !!b.p.on - !!a.p.on || a.b.head[0] - b.b.head[0]);
    for (const { p, b } of seen) {
      const [fx, fy] = b.foot.map((v) => v * k), [hx, hy] = b.head.map((v) => v * k), H = Math.hypot(fx - hx, fy - hy), r = Math.max(6.5, Math.min(11, H * 0.1)) * px * (p.on ? 1.3 : 1), w = H * 0.17;
      let x = Math.max(r, Math.min(tw - r, hx)); const y = Math.max(r + 1, hy - r); for (let n = 0, d = 1; n < 6; n++) { const c = put.find((q) => Math.hypot(q.x - x, q.y - y) < q.r + r); if (!c) break; x = c.x + (x >= c.x ? 1 : -1) * d * (c.r + r + px); if (x < r || x > tw - r) d = -1; }
      put.push({ x, y, r }); hits.push({ id: p.id, x: ox + x, y: oy + y, r }); g.globalAlpha = p.dim ? 0.45 : 1; g.lineWidth = (p.on ? 3 : 1.75) * px; g.strokeStyle = p.color;
      g.beginPath(); g.ellipse(fx, fy, w, w * 0.42, 0, 0, 7); g.stroke(); if (p.on) { g.globalAlpha = 0.28; g.fillStyle = p.color; g.fill(); g.globalAlpha = 1; }
      g.beginPath(); g.moveTo(hx, hy + H * 0.06); g.lineTo(x, y); g.stroke();
      g.fillStyle = p.color; g.beginPath(); g.arc(x, y, r, 0, 7); g.fill(); g.lineWidth = 1.5 * px; g.strokeStyle = '#FFF'; g.stroke(); g.fillStyle = '#FFF'; g.font = `700 ${r * 1.25}px 'Be Vietnam Pro', sans-serif`; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(p.id, x, y + r * 0.08); g.globalAlpha = 1;
    }
    g.restore();
  });
  return hits;
}
