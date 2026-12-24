// Packs, signs and a cow in the manner of Vinamilk's range. Everything is drawn here with canvas shapes and the page's own font after
// looking at vinamilk.com.vn (2026-12-24): no product photo, label scan or logo file is used, so details differ from the real packs.
import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';

export const BRAND = 'Vinamilk';
const W = 128, H = 256, BLUE = '#0F2BC0';
/* ---------- drawing on a 128 x 256 front (or 128 x 128 for lids) ---------- */
/** A heavy word fitted to a width, centred on x, its baseline at y. */
function word(g, text, x, y, width, size, color, edge) {
  g.save(); g.font = `800 ${size}px "Be Vietnam Pro", "Arial Black", sans-serif`; g.textAlign = 'center'; g.translate(x, y); g.scale(width / g.measureText(text).width, 1);
  if (edge) { g.lineWidth = size * 0.2; g.lineJoin = 'round'; g.strokeStyle = edge; g.strokeText(text, 0, 0); } g.fillStyle = color; g.fillText(text, 0, 0); g.restore();
}
const fill = (g, c, x = 0, y = 0, w = W, h = H) => { g.fillStyle = c; g.fillRect(x, y, w, h); };
const oval = (g, c, x, y, a, b = a, r = 0) => { g.fillStyle = c; g.beginPath(); g.ellipse(x, y, a, b, r, 0, 7); g.fill(); };
function hill(g, c, y, amp, h = H) { g.fillStyle = c; g.beginPath(); g.moveTo(0, y); g.bezierCurveTo(W * 0.3, y - amp, W * 0.65, y + amp, W, y - amp * 0.4); g.lineTo(W, h); g.lineTo(0, h); g.fill(); }
/** A black and white cow seen from the side, s = body length. */
function cow(g, x, y, s, flip = 1) {
  g.save(); g.translate(x, y); g.scale((s / 40) * flip, s / 40); g.fillStyle = '#FFFFFF'; for (const q of [-15, -9, 8, 14]) g.fillRect(q - 2, 4, 4, 14); g.beginPath(); g.roundRect(-20, -11, 38, 20, 7); g.fill(); g.beginPath(); g.roundRect(15, -18, 13, 13, 4); g.fill();
  oval(g, '#15171F', -9, -5, 8, 6); oval(g, '#15171F', 7, 0, 6, 7); g.fillStyle = '#15171F'; g.fillRect(21, -18, 7, 7); g.fillRect(12, -17, 5, 3); g.fillRect(-23, -8, 3, 14); oval(g, '#F3A9B5', 27, -7, 3.4, 3); g.restore();
}
const head = (g, c = '#FFFFFF', y = 42) => word(g, BRAND, W / 2, y, 108, 34, c);
const farm = (sky) => (g) => { fill(g, sky); head(g, '#FFFFFF', 34); word(g, 'GREEN', 64, 80, 96, 40, '#FFFFFF'); word(g, 'FARM', 64, 116, 96, 40, '#FFFFFF'); hill(g, '#5DBE3B', 142, 12); hill(g, '#1E9440', 164, 14); cow(g, 34, 186, 30); cow(g, 92, 200, 34, -1); cow(g, 46, 228, 30); };
const ART = {
  milk(g) { fill(g, '#15C6BE'); head(g, '#FFFFFF', 44); word(g, '100%', 64, 88, 84, 40, '#FFFFFF'); word(g, 'SỮA TƯƠI', 64, 108, 74, 15, BLUE); hill(g, '#1E9BEA', 132, 8, 172); cow(g, 40, 148, 44); hill(g, '#1E9BEA', 188, 8, 228); cow(g, 86, 204, 48, -1); fill(g, '#0E6FD0', 0, 236, W, 20); },
  farmPurple: farm('#46309C'), farmBlue: farm('#25A9E6'),
  yogurt(g) { fill(g, '#FFFFFF'); fill(g, '#DDF0FF', 0, 176, W, 80); word(g, BRAND, 64, 112, 122, 66, '#2C97E8'); word(g, 'SỮA CHUA', 64, 160, 96, 30, BLUE); hill(g, '#FFFFFF', 196, 14); fill(g, '#4FB0F2', 0, 0, W, 12); },
  yogurtBerry(g) { fill(g, '#FFFFFF'); fill(g, '#FFD0DE', 0, 170, W, 86); word(g, BRAND, 64, 112, 122, 66, '#E23D74'); word(g, 'DÂU', 64, 160, 60, 32, '#B51E52'); for (const x of [24, 62, 102]) { oval(g, '#E2304F', x, 210, 13, 16); oval(g, '#3E9B45', x, 195, 9, 4); } fill(g, '#F58FB0', 0, 0, W, 12); },
  susu(g) { fill(g, '#F0168F'); fill(g, '#FFD21F', 0, 44, W, 14); word(g, 'SUSU', 64, 110, 116, 62, '#17131C', '#FFFFFF'); oval(g, '#2BC4CF', 46, 176, 42, 24, -0.5); oval(g, '#FFFFFF', 76, 164, 34, 17, -0.4); oval(g, '#FFD21F', 90, 196, 18, 10, 0.4); word(g, BRAND, 64, 240, 76, 20, '#FFFFFF'); },
  susuOrange(g) { fill(g, '#FF7A1A'); fill(g, '#FFE14A', 0, 44, W, 14); word(g, 'SUSU', 64, 110, 116, 62, '#17131C', '#FFFFFF'); oval(g, '#FFE14A', 48, 176, 40, 23, -0.5); oval(g, '#FFFFFF', 78, 166, 33, 17, -0.4); word(g, BRAND, 64, 240, 76, 20, '#FFFFFF'); },
  probi(g) { fill(g, '#FFF6DC'); fill(g, BLUE, 0, 84, W, 8); word(g, BRAND, 64, 138, 116, 46, BLUE); word(g, 'PROBI', 64, 176, 90, 34, BLUE); fill(g, BLUE, 0, 192, W, 8); },
  nut(g) { fill(g, '#EBCF9C'); head(g, '#4A2816'); word(g, 'SỮA', 64, 88, 72, 38, '#4A2816'); word(g, 'HẠT', 64, 124, 72, 38, '#4A2816'); for (const [x, y, a, c] of [[34, 164, 15, '#B5652B'], [70, 156, 13, '#7B3F1D'], [98, 176, 15, '#C98A45'], [50, 200, 17, '#8A4A22'], [86, 214, 16, '#B5652B'], [24, 226, 12, '#D9A561']]) { oval(g, c, x, y, a, a * 0.66, x); oval(g, '#F3DDB4', x, y, a * 0.4, a * 0.16, x); } for (const [x, y] of [[112, 142], [16, 188], [66, 238]]) oval(g, '#4C9A3C', x, y, 13, 6, -0.7); },
  soy(g) { fill(g, '#2F9E4F'); head(g); word(g, 'ĐẬU NÀNH', 64, 88, 108, 32, '#FFF4C8'); hill(g, '#F6E6B4', 132, 12); for (const [x, y] of [[36, 170], [68, 160], [96, 184], [52, 204], [84, 222], [28, 232]]) { oval(g, '#E0B64C', x, y, 14, 12); oval(g, '#F4D987', x - 4, y - 4, 4, 3); } },
  tinRed(g) { fill(g, '#D3172E'); word(g, BRAND, 64, 50, 80, 26, '#FFFFFF'); word(g, 'ÔNG THỌ', 64, 102, 114, 42, '#FFE27A'); oval(g, '#FFF3D6', 64, 178, 40, 46); oval(g, '#2A5BC7', 64, 206, 25, 24); oval(g, '#F6D2B0', 64, 160, 13, 13); oval(g, '#FFFFFF', 64, 180, 9, 15); },
  tinGreen(g) { fill(g, '#0C8F48'); word(g, BRAND, 64, 50, 80, 26, '#FFFFFF'); word(g, 'NGÔI SAO', 64, 100, 114, 38, '#FFE27A'); hill(g, '#FFF3C4', 142, 10); g.fillStyle = '#F2B01E'; g.beginPath(); for (let i = 0; i < 10; i++) { const a = (i * Math.PI) / 5 - Math.PI / 2, r = i % 2 ? 15 : 36; g[i ? 'lineTo' : 'moveTo'](64 + Math.cos(a) * r, 194 + Math.sin(a) * r); } g.fill(); },
  powderPurple(g) { fill(g, '#E9E2FA'); fill(g, '#6A45BE', 0, 0, W, 62); word(g, BRAND, 64, 42, 90, 28, '#FFFFFF'); word(g, 'OPTIMUM', 64, 104, 116, 38, '#4A2A9C'); oval(g, '#9C7BE0', 64, 178, 44, 44); oval(g, '#FFFFFF', 64, 178, 30, 30); word(g, 'A2', 64, 192, 36, 36, '#4A2A9C'); },
  powderGold(g) { fill(g, '#F4BE2A'); fill(g, BLUE, 0, 0, W, 62); word(g, BRAND, 64, 42, 90, 28, '#FFFFFF'); word(g, 'DIELAC', 64, 106, 112, 42, BLUE); oval(g, '#FFFFFF', 64, 182, 42, 42); cow(g, 60, 182, 50); },
  cheese(g) { fill(g, '#FFD23C'); fill(g, BLUE, 0, 0, W, 104); word(g, BRAND, 64, 74, 112, 54, '#FFFFFF'); word(g, 'PHÔ MAI', 64, 168, 112, 46, BLUE); for (const [x, y, r] of [[26, 214, 14], [70, 222, 10], [104, 206, 15]]) oval(g, '#EDA514', x, y, r); },
  juice(g) { fill(g, '#FF8A1F'); head(g); word(g, 'CAM', 64, 96, 86, 50, '#FFFFFF'); oval(g, '#FFB43A', 64, 180, 50, 50); oval(g, '#FFE2A0', 64, 180, 42, 42); for (let i = 0; i < 8; i++) { const a = (i * Math.PI) / 4; oval(g, '#FF9A22', 64 + Math.cos(a) * 24, 180 + Math.sin(a) * 24, 15, 7, a); } },
  juiceApple(g) { fill(g, '#7CC242'); head(g); word(g, 'TÁO', 64, 96, 86, 50, '#FFFFFF'); oval(g, '#D92B2B', 46, 184, 32, 36); oval(g, '#D92B2B', 80, 184, 32, 36); oval(g, '#2C7A32', 78, 142, 16, 7, -0.6); },
  iceCoconut(g) { fill(g, '#12CDBB'); oval(g, '#FFFFFF', 64, 96, 46, 60); oval(g, '#FF7A1A', 64, 96, 40, 52); word(g, 'DỪA', 64, 112, 60, 50, '#FFFFFF'); word(g, BRAND, 64, 214, 112, 52, '#FFFFFF'); },
  iceBerry(g) { fill(g, '#FF8FB0'); oval(g, '#FFFFFF', 64, 96, 50, 60); word(g, 'DÂU', 64, 118, 74, 58, '#E0315F'); word(g, BRAND, 64, 214, 112, 52, '#FFFFFF'); },
  iceChoco(g) { fill(g, '#5B35A8'); oval(g, '#4A2414', 64, 96, 50, 60); word(g, 'SÔCÔLA', 64, 112, 88, 36, '#FFE2B0'); word(g, BRAND, 64, 214, 112, 52, '#FFFFFF'); },
  plain(g) { fill(g, '#DCE3F1'); hill(g, '#C3CEE4', 160, 14); }, plain2(g) { fill(g, '#EDF1F8'); hill(g, '#D3DBEA', 160, 14); },
};

/* ---------- shapes ---------- */
const V = (list) => list.map(([x, y]) => new THREE.Vector2(x, y));
/** Paints the faces that look up or down with one texel of the art, so a lid is a lid and not a squeezed label. */
function lids(geo, u = 0.03, v = 0.985) { const n = geo.attributes.normal, t = geo.attributes.uv; for (let i = 0; i < n.count; i++) if (Math.abs(n.getY(i)) > 0.9) t.setXY(i, u, v); return geo; }
/** The label follows the height, whatever the profile. */
function byHeight(geo) { geo.computeBoundingBox(); const { min, max } = geo.boundingBox, p = geo.attributes.position, t = geo.attributes.uv; for (let i = 0; i < p.count; i++) t.setY(i, (p.getY(i) - min.y) / (max.y - min.y)); return geo; }
/** A milk carton, its bottom at 0: folded top edge and a screw cap when it is a big one. */
export function cartonGeometry(w, h, d, cap = true) {
  const bare = (g) => { const q = g.index ? g.toNonIndexed() : g; q.clearGroups(); return q; }, one = (g, u, v) => { const t = g.attributes.uv; for (let i = 0; i < t.count; i++) t.setXY(i, u, v); return bare(g); };
  const parts = [bare(new RoundedBoxGeometry(w, h, d, 2, w * 0.07).translate(0, h / 2, 0))];
  if (cap) parts.push(one(new THREE.CylinderGeometry(w * 0.17, w * 0.17, w * 0.2, 20).translate(0, h + w * 0.09, d * 0.12), 0.5, 0.86), one(new THREE.BoxGeometry(w * 0.98, w * 0.05, w * 0.05).translate(0, h + w * 0.01, -d * 0.36), 0.03, 0.985));
  return mergeGeometries(parts);
}
export function createGoods({ env, light, canvas }) {
  const drawn = [], maps = new Map();
  /** A texture that is drawn again once the page's font is there. */
  function paint(w, h, draw) { const c = canvas(w, h), t = new THREE.CanvasTexture(c), go = () => { const g = c.getContext('2d'); g.setTransform(1, 0, 0, 1, 0, 0); g.clearRect(0, 0, w, h); draw(g, w, h); t.needsUpdate = true; }; t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8; go(); drawn.push(go); return t; }
  const art = (name, k = 1) => { const id = `${name}${k}`; if (!maps.has(id)) maps.set(id, paint(W * k, H * k, (g) => { g.scale(k, k); ART[name](g); })); return maps.get(id); };
  const lit = []; light.on((n) => { for (const m of lit) m.emissiveIntensity = 0.05 + n.win * 0.3; });
  /** round: the label is on the front and again on the back. */
  const look = (name, { round, k } = {}) => { let map = art(name, k); if (round) { map = paint(W, H, ART[name]); map.wrapS = THREE.RepeatWrapping; map.repeat.x = 2; map.offset.x = 0.5; } const m = new THREE.MeshStandardMaterial({ map, roughness: 0.42, envMapIntensity: env, emissive: '#FFFFFF', emissiveMap: map, emissiveIntensity: 0.05 }); lit.push(m); return m; };
  // small packs stand on their board at y = -0.1
  const carton = cartonGeometry(0.094, 0.18, 0.08).translate(0, -0.1, 0), brick = cartonGeometry(0.088, 0.145, 0.066, false).translate(0, -0.1, 0), cup = lids(new THREE.CylinderGeometry(0.052, 0.04, 0.1, 20)).translate(0, -0.045, 0), tin = lids(new THREE.CylinderGeometry(0.05, 0.05, 0.13, 22)).translate(0, -0.035, 0), can = lids(new THREE.CylinderGeometry(0.056, 0.056, 0.17, 22)).translate(0, -0.015, 0), box = new RoundedBoxGeometry(0.108, 0.075, 0.08, 2, 0.014).translate(0, -0.062, 0), tub = new RoundedBoxGeometry(0.118, 0.07, 0.118, 3, 0.026);
  const bottle = byHeight(new THREE.LatheGeometry(V([[0, 0], [0.04, 0], [0.045, 0.01], [0.045, 0.115], [0.026, 0.145], [0.026, 0.155], [0.032, 0.155], [0.032, 0.18], [0, 0.18]]), 20)).translate(0, -0.1, 0);
  const R = { round: true }, P = (geo, name, o) => ({ geo, m: look(name, o) });
  const GOODS = {
    fresh: [P(carton, 'milk'), P(brick, 'farmPurple'), P(carton, 'milk'), P(brick, 'farmBlue')], yogurt: [P(cup, 'yogurt', R), P(cup, 'yogurtBerry', R)], drinkyo: [P(bottle, 'susu', R), P(bottle, 'probi', R), P(brick, 'susuOrange')],
    nut: [P(carton, 'nut'), P(carton, 'soy')], condensed: [P(tin, 'tinRed', R), P(tin, 'tinGreen', R)], powder: [P(can, 'powderPurple', R), P(can, 'powderGold', R)], cheese: [P(box, 'cheese')], juice: [P(carton, 'juice'), P(carton, 'juiceApple')],
    icecream: [P(tub, 'iceCoconut'), P(tub, 'iceBerry'), P(tub, 'iceChoco')], other: [P(brick, 'plain'), P(brick, 'plain2')],
  };
  const BIG = { fresh: ['milk', 'farmPurple', 'farmBlue'], yogurt: ['yogurt', 'yogurtBerry'], drinkyo: ['susu', 'probi'], nut: ['nut', 'soy'], cheese: ['cheese'], juice: ['juice', 'juiceApple'], powder: ['powderPurple', 'powderGold'], condensed: ['tinRed', 'tinGreen'], icecream: ['iceCoconut', 'iceBerry'], other: ['plain'] };
  const mesh = (geo, m) => { const o = new THREE.Mesh(geo, m); o.castShadow = o.receiveShadow = true; return o; }, looks = new Map();
  /** A display carton of height h, standing at y = 0. */
  function bigCarton(name, h, w = h * 0.46, d = w * 0.82) { if (!looks.has(name)) looks.set(name, look(name, { k: 4 })); return mesh(cartonGeometry(w, h, d, ART[name] === ART.milk || h > 0.8), looks.get(name)); }
  /** A flat lettered board w x h m, blue with cream letters unless told otherwise; it reads from +z. */
  function board(text, w, h, { back = BLUE, ink = '#FFFFF1', small = '', fit = 0.86 } = {}) {
    const px = 256, map = paint(Math.min(2048, Math.round((w / h) * px)), px, (g, a, b) => { g.fillStyle = back; g.fillRect(0, 0, a, b); const s = b * (small ? 0.62 : 0.8); g.font = `800 ${s}px "Be Vietnam Pro", sans-serif`; word(g, text, a / 2, b * (small ? 0.62 : 0.76), Math.min(a * fit, g.measureText(text).width * 0.86), s, ink); if (small) { g.font = `600 ${b * 0.17}px "Be Vietnam Pro", sans-serif`; g.textAlign = 'center'; g.fillStyle = ink; g.fillText(small, a / 2, b * 0.88); } });
    const m = new THREE.MeshStandardMaterial({ map, roughness: 0.5, envMapIntensity: env, emissive: '#FFFFFF', emissiveMap: map, emissiveIntensity: 0.05 }); lit.push(m); const o = new THREE.Mesh(new THREE.PlaneGeometry(w, h), m); o.receiveShadow = true; return o;
  }
  /** A standing cow, about 1 m long, head to +x. */
  function cow3d() {
    const g = new THREE.Group(), M = (color) => new THREE.MeshStandardMaterial({ color, roughness: 0.55, envMapIntensity: env }), white = M('#FFFFFF'), black = M('#1A1C26'), pink = M('#F3A9B5'), gold = M('#F2C230'), blue = M(BLUE), put = (geo, m, x, y, z, r = 0) => { const o = mesh(geo, m); o.position.set(x, y, z); o.rotation.z = r; g.add(o); return o; }, ball = (a, b, c) => new THREE.SphereGeometry(1, 28, 20).scale(a, b, c);
    put(new RoundedBoxGeometry(0.72, 0.4, 0.36, 5, 0.16), white, 0, 0.5, 0); for (const x of [-0.25, 0.25]) for (const z of [-0.11, 0.11]) { put(new THREE.CylinderGeometry(0.05, 0.045, 0.32, 16), white, x, 0.2, z); put(new THREE.CylinderGeometry(0.052, 0.056, 0.07, 16), black, x, 0.035, z); }
    for (const z of [-1, 1]) { put(ball(0.15, 0.12, 0.05), black, -0.16, 0.56, z * 0.15); put(ball(0.1, 0.13, 0.05), black, 0.14, 0.46, z * 0.15); } put(ball(0.13, 0.04, 0.12), black, 0, 0.69, 0); put(ball(0.09, 0.06, 0.09), pink, -0.13, 0.3, 0);
    put(new RoundedBoxGeometry(0.24, 0.27, 0.26, 5, 0.1), white, 0.44, 0.78, 0); put(ball(0.1, 0.085, 0.12), pink, 0.55, 0.7, 0); for (const z of [-1, 1]) { put(ball(0.05, 0.075, 0.025), black, 0.5, 0.83, z * 0.115); put(ball(0.016, 0.02, 0.012), white, 0.55, 0.85, z * 0.125); put(ball(0.035, 0.05, 0.09), black, 0.38, 0.87, z * 0.18); put(new THREE.ConeGeometry(0.025, 0.09, 12), gold, 0.41, 0.95, z * 0.07); }
    const collar = put(new THREE.TorusGeometry(0.15, 0.022, 12, 32), blue, 0.33, 0.68, 0, 0); collar.rotation.y = Math.PI / 2; put(ball(0.045, 0.05, 0.045), gold, 0.4, 0.53, 0); const tail = put(new THREE.CylinderGeometry(0.012, 0.012, 0.3, 8), white, -0.4, 0.5, 0, -0.25); tail.castShadow = false; put(ball(0.03, 0.05, 0.03), black, -0.44, 0.34, 0); return g;
  }
  document.fonts?.load(`800 40px "Be Vietnam Pro"`, `${BRAND}ữơọ`).then(() => drawn.forEach((go) => go())).catch(() => {});
  return { GOODS, BIG, bigCarton, board, cow3d };
}
