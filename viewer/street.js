// A made-up Vietnamese neighbourhood around the shop: row houses, trees, street lamps, scooters, cars and a few passers-by.
// Illustration only: nothing here was seen by a camera, and nothing carries a real name.
import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { applyPose, face, makePerson, poseOf } from './people.js';

const TINTS = ['#F6E3B4', '#F0C9A4', '#CFE3D2', '#F4D0C6', '#D5E1F0', '#F3ECDC', '#E3CB9C', '#C6DAC2'], AWN = ['#D2574A', '#2F8A66', '#2F62C8', '#E0A02E', '#8463B4'], LEAF = ['#5C9A4C', '#6FAE58', '#4C8A48', '#86BC62'], FH = 2.7;
const canvas = (w, h, draw) => { const c = Object.assign(document.createElement('canvas'), { width: w, height: h }); draw(c.getContext('2d'), w, h); const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.wrapS = t.wrapT = THREE.RepeatWrapping; t.anisotropy = 8; return t; };

/** Coloured parts merged into one mesh. */
function batch(m, shadow = true) {
  const list = [], add = (g, colour, x = 0, y = 0, z = 0, ry = 0) => { g = g.index ? g.toNonIndexed() : g; if (ry) g.rotateY(ry); g.translate(x, y, z); const c = new THREE.Color(colour), n = g.attributes.position.count, a = new Float32Array(n * 3); for (let i = 0; i < n; i++) c.toArray(a, i * 3); g.setAttribute('color', new THREE.BufferAttribute(a, 3)); list.push(g); return g; };
  return { add, box: (w, h, d, colour, x, y, z, ry) => add(new THREE.BoxGeometry(w, h, d), colour, x, y, z, ry), soft: (w, h, d, colour, x, y, z, ry, r = 0.06) => add(new RoundedBoxGeometry(w, h, d, 2, Math.min(r, w / 2.1, h / 2.1, d / 2.1)), colour, x, y, z, ry),
    done(to) { if (!list.length) return null; const o = new THREE.Mesh(mergeGeometries(list), m); o.castShadow = shadow; o.receiveShadow = true; to.add(o); for (const g of list) g.dispose(); return o; } };
}

/** Upper floors: 4 x 4 bays per picture, so windows differ; the second picture says which ones are lit after dark. */
function facades(rnd) {
  const S = 1024, B = S / 4, lit = Array.from({ length: 16 }, () => rnd() < 0.55), kind = Array.from({ length: 16 }, () => Math.floor(rnd() * 3));
  const draw = (on) => canvas(S, S, (g) => {
    g.fillStyle = on ? '#000' : '#FFFFFF'; g.fillRect(0, 0, S, S);
    for (let k = 0; k < 16; k++) {
      const x = (k % 4) * B, y = Math.floor(k / 4) * B, W = kind[k] === 2 ? 168 : 112, H = kind[k] === 1 ? 176 : 132, wx = x + (B - W) / 2, wy = y + (kind[k] === 1 ? 46 : 56);
      if (on) { if (!lit[k]) continue; const r = g.createLinearGradient(0, wy, 0, wy + H); r.addColorStop(0, '#FFE7B0'); r.addColorStop(1, '#F2A65A'); g.fillStyle = r; g.fillRect(wx, wy, W, H); g.fillStyle = 'rgba(60,30,10,.55)'; g.fillRect(wx + W / 2 - 3, wy, 6, H); continue; }
      g.fillStyle = 'rgba(80,60,40,.10)'; g.fillRect(x, y + B - 12, B, 12); g.fillStyle = 'rgba(70,50,40,.16)'; g.fillRect(wx - 6, wy + 6, W + 16, H + 6); g.fillStyle = '#FFFFFF'; g.fillRect(wx - 9, wy - 9, W + 18, H + 18);
      const r = g.createLinearGradient(wx, wy, wx + W * 0.4, wy + H); r.addColorStop(0, '#CDE6F5'); r.addColorStop(0.45, '#7FA6C0'); r.addColorStop(1, '#56788F'); g.fillStyle = r; g.fillRect(wx, wy, W, H); g.fillStyle = 'rgba(255,255,255,.35)'; g.beginPath(); g.moveTo(wx + W * 0.1, wy + H); g.lineTo(wx + W * 0.42, wy); g.lineTo(wx + W * 0.6, wy); g.lineTo(wx + W * 0.28, wy + H); g.fill();
      g.fillStyle = '#FFFFFF'; g.fillRect(wx + W / 2 - 4, wy, 8, H); g.fillRect(wx, wy + H * 0.4, W, 5);
      if (kind[k] === 0) for (const s of [wx - 46, wx + W + 10]) { g.fillStyle = '#5E8C7C'; g.fillRect(s, wy - 6, 36, H + 12); g.fillStyle = 'rgba(0,0,0,.16)'; for (let q = wy + 4; q < wy + H; q += 11) g.fillRect(s + 4, q, 28, 4); }
      if (kind[k] === 1) { g.fillStyle = 'rgba(48,52,62,.85)'; for (let q = x + 30; q < x + B - 28; q += 13) g.fillRect(q, wy + H - 62, 4, 62); g.fillRect(x + 24, wy + H - 66, B - 48, 7); g.fillStyle = '#EFE7D8'; g.fillRect(x + 18, wy + H, B - 36, 14); }
      if (kind[k] === 2) { g.fillStyle = '#5E9A50'; for (let q = 0; q < 9; q++) { g.beginPath(); g.arc(wx + 12 + q * 18, wy + H + 6, 13, 0, 7); g.fill(); } g.fillStyle = '#B4694A'; g.fillRect(wx, wy + H + 10, W, 14); }
    }
  });
  return [draw(false), draw(true)];
}

export function createStreet(scn, light, { x0, x1, z0, z1, doorX }) {
  let sd = 91; const rnd = (a = 0, b = 1) => { sd = (sd * 16807) % 2147483647; return a + (sd / 2147483647) * (b - a); }, pick = (l) => l[Math.floor(rnd() * l.length)];
  const g = new THREE.Group(), Y = -0.02; scn.add(g);
  const cx = (x0 + x1) / 2, bx0 = Math.min(x0 - 9.5, cx - 13), bx1 = Math.max(x1 + 9, cx + 13), bz0 = z0 - 4.4, bz1 = z1 + 9.5, ROAD = 7, WALK = 2.2;   // our block, and the streets around it
  const vm = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.86, envMapIntensity: 0.45 }), solid = batch(vm), flat = batch(vm, false);
  /* ground: a disc that fades into the page */
  const far = 62, ground = new THREE.Mesh(new THREE.CircleGeometry(far, 72).rotateX(-Math.PI / 2), new THREE.MeshStandardMaterial({ color: '#6E7482', roughness: 0.95, envMapIntensity: 0.3, transparent: true, alphaMap: canvas(256, 256, (c) => { const r = c.createRadialGradient(128, 128, 78, 128, 128, 127); r.addColorStop(0, '#FFF'); r.addColorStop(1, '#000'); c.fillStyle = r; c.fillRect(0, 0, 256, 256); }) }));
  ground.position.set(cx, Y - 0.17, (bz0 + bz1) / 2); ground.receiveShadow = true; ground.renderOrder = -2; g.add(ground);
  const pave = canvas(256, 256, (c) => { c.fillStyle = '#E9DFCC'; c.fillRect(0, 0, 256, 256); for (let i = 0; i < 4; i++) for (let j = 0; j < 4; j++) { c.fillStyle = ['#E4D8C2', '#EEE5D4', '#E0D2BA', '#EBE0CD'][(i * 3 + j * 5 + ((i * j) % 3)) % 4]; c.fillRect(i * 64 + 1.5, j * 64 + 1.5, 61, 61); } }); pave.repeat.set(0.5, 0.5);
  const paveM = new THREE.MeshStandardMaterial({ map: pave, roughness: 0.9, envMapIntensity: 0.4 });
  const block = (a, b, c, d) => { const w = b - a, h = d - c, r = 0.9, s = new THREE.Shape(); s.moveTo(r, 0); s.lineTo(w - r, 0); s.absarc(w - r, r, r, -Math.PI / 2, 0); s.lineTo(w, h - r); s.absarc(w - r, h - r, r, 0, Math.PI / 2); s.lineTo(r, h); s.absarc(r, h - r, r, Math.PI / 2, Math.PI); s.lineTo(0, r); s.absarc(r, r, r, Math.PI, Math.PI * 1.5);
    const m = new THREE.Mesh(new THREE.ExtrudeGeometry(s, { depth: 0.15, bevelEnabled: false }), paveM); m.rotation.x = -Math.PI / 2; m.position.set(a, Y - 0.165, d); m.receiveShadow = true; g.add(m); };
  const cols = [[bx0 - ROAD - 26, bx0 - ROAD], [bx0, bx1], [bx1 + ROAD, bx1 + ROAD + 26]], rows = [[bz0 - ROAD - 20, bz0 - ROAD], [bz0, bz1], [bz1 + ROAD, bz1 + ROAD + 22]];
  for (const [a, b] of cols) for (const [c, d] of rows) block(a, b, c, d);
  /* road paint */
  const ry = Y - 0.16, line = (w, d, x, z, c = '#F4F1E8') => flat.box(w, 0.012, d, c, x, ry, z), HX = [bz0 - ROAD / 2, bz1 + ROAD / 2], VX = [bx0 - ROAD / 2, bx1 + ROAD / 2];
  const inCross = (v, list) => list.some((q) => Math.abs(v - q) < ROAD / 2 + 1.7);
  for (const z of HX) for (let x = bx0 - 32; x < bx1 + 32; x += 2.4) if (!inCross(x, VX)) line(1.3, 0.12, x, z, '#F2C65A'); for (const x of VX) for (let z = bz0 - 26; z < bz1 + 28; z += 2.4) if (!inCross(z, HX)) line(0.12, 1.3, x, z, '#F2C65A');
  for (const x of VX) for (const z of HX) for (let i = -3; i <= 3; i++) { for (const s of [-1, 1]) { line(0.46, 1.5, x + i * 0.92, z + s * (ROAD / 2 + 0.85)); line(1.5, 0.46, x + s * (ROAD / 2 + 0.85), z + i * 0.92); } }
  /* houses */
  const [dayT, litT] = facades(rnd), wallM = light.window(new THREE.MeshStandardMaterial({ map: dayT, vertexColors: true, roughness: 0.88, envMapIntensity: 0.4, emissive: '#FFFFFF', emissiveMap: litT })), walls = batch(wallM), glassM = light.window(new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.2, envMapIntensity: 0.9, emissive: '#E8964A' })), glass = batch(glassM);
  function house(a, b, c, d, floors, side) {        // side: where its shop front is: 'z' (+z), '-z' or 'x' (+x)
    const w = b - a, dp = d - c, mx = (a + b) / 2, mz = (c + d) / 2, tint = pick(TINTS), aw = pick(AWN), top = Y + floors * FH, B = new THREE.BoxGeometry(w, (floors - 1) * FH, dp).toNonIndexed(), uv = B.attributes.uv, n = B.attributes.normal, ou = Math.floor(rnd() * 4) / 4, ov = Math.floor(rnd() * 4) / 4;
    for (let i = 0; i < uv.count; i++) { if (Math.abs(n.getY(i)) > 0.5) { uv.setXY(i, 0.004, 0.996); continue; } const bays = Math.max(1, Math.round((Math.abs(n.getX(i)) > 0.5 ? dp : w) / 2.3)); uv.setXY(i, ou + (uv.getX(i) * bays) / 4, ov + (uv.getY(i) * (floors - 1)) / 4); }
    if (floors > 1) walls.add(B, tint, mx, Y + FH + ((floors - 1) * FH) / 2, mz); solid.box(w, FH, dp, tint, mx, Y + FH / 2, mz); solid.box(w + 0.14, 0.12, dp + 0.14, '#FFFFFF', mx, Y + FH, mz); solid.box(w + 0.04, 0.3, dp + 0.04, '#C9B79C', mx, Y + 0.15, mz);
    const onX = side === 'x', s = side === '-z' ? -1 : 1, L = onX ? dp : w, at = (len, h, t, u, y, off, col, to = solid) => (onX ? to.box(t, h, len, col, b + off, Y + y, mz + u) : to.box(len, h, t, col, mx + u, Y + y, (s > 0 ? d : c) + s * off));
    at(L - 0.8, 1.75, 0.05, 0, 1.0, 0.02, '#6E8DA3', glass); for (let u = -(L - 0.8) / 2; u <= (L - 0.8) / 2 + 0.01; u += (L - 0.8) / Math.max(2, Math.round(L / 1.1))) at(0.07, 1.8, 0.07, u, 1.0, 0.03, '#FFFFFF'); at(L - 0.4, 0.42, 0.1, 0, 2.35, 0.05, aw);
    for (let i = 0, m = Math.round((L - 0.4) / 0.36); i < m; i++) at((L - 0.4) / m, 0.06, 0.8, -(L - 0.4) / 2 + ((i + 0.5) * (L - 0.4)) / m, 2.05, 0.42, i % 2 ? '#FFFFFF' : aw);
    if (rnd() < 0.4) { const r = new THREE.Shape([[-w / 2 - 0.25, 0], [w / 2 + 0.25, 0], [0, 1.15]].map((p) => new THREE.Vector2(...p))); solid.add(new THREE.ExtrudeGeometry(r, { depth: dp + 0.4, bevelEnabled: false }), pick(['#C9634A', '#B8573F', '#D67A58']), mx, top, c - 0.2); return; }
    solid.box(w - 0.24, 0.06, dp - 0.24, '#D9C6A8', mx, top + 0.02, mz); for (const q of [-1, 1]) { solid.box(w, 0.42, 0.13, tint, mx, top + 0.2, mz + q * (dp / 2 - 0.065)); solid.box(0.13, 0.42, dp, tint, mx + q * (w / 2 - 0.065), top + 0.2, mz); }
    solid.box(1.5, 1.35, 1.5, '#F5EFE2', a + 1.1, top + 0.68, c + 1.1); solid.box(1.75, 0.1, 1.75, '#C9634A', a + 1.1, top + 1.4, c + 1.1); solid.add(new THREE.CylinderGeometry(0.36, 0.36, 0.95, 18).rotateZ(Math.PI / 2), '#DCE3EA', b - 0.95, top + 0.75, c + 0.95); solid.box(0.8, 0.36, 0.45, '#8E95A2', b - 0.95, top + 0.2, c + 0.95);
    for (let i = 0; i < 5; i++) { const px = a + 0.5 + rnd() * (w - 1), pz = d - 0.45 - rnd() * 0.3; solid.add(new THREE.CylinderGeometry(0.17, 0.13, 0.24, 12), '#C0704E', px, top + 0.16, pz); solid.add(new THREE.IcosahedronGeometry(rnd(0.2, 0.3), 1), pick(LEAF), px, top + 0.46, pz); }
  }
  const row = (from, to, size, fn) => { let a = from, i = 0; while (a < to - 2.5) { let b = a + size + rnd(-0.6, 0.6); if (to - b < 2.8) b = to; fn(a, Math.min(b, to) - 0.05, i++); a = b; } };
  // the viewer looks from +z and a little +x: tall houses stand behind and to the left, low ones in front and to the right
  row(bz0 + 1.6, bz1 - 1.6, 4.4, (a, b) => house(bx0 + 1.5, x0 - 1.7, a, b, a > z1 ? 2 : pick([3, 4, 3]), 'x'));
  for (const [a0, a1] of [cols[0], cols[1], cols[2]]) row(a0 + 1.7, a1 - 1.7, 4.6, (a, b) => { house(a, b, rows[0][1] - 8.5, rows[0][1] - WALK, pick([3, 4, 5, 3]), 'z'); });
  row(rows[1][0] + 1.7, rows[1][1] - 1.7, 4.6, (a, b) => house(cols[0][1] - 9, cols[0][1] - WALK, a, b, pick([3, 4, 5]), 'x')); row(rows[1][0] + 1.7, rows[1][1] - 1.7, 4.8, (a, b) => house(cols[2][0] + WALK, cols[2][0] + 9, a, b, pick([2, 2, 3]), 'z'));
  for (const [a0, a1] of cols) row(a0 + 1.7, a1 - 1.7, 4.8, (a, b) => house(a, b, rows[2][0] + WALK, rows[2][0] + 8.8, pick([1, 2, 2]), '-z'));
  /* green: trees along the kerb, a small garden in front of the shop */
  const tree = (x, z, s = 1) => { solid.add(new THREE.CylinderGeometry(0.09 * s, 0.14 * s, 1.5 * s, 9), '#8A6244', x, Y + 0.75 * s, z); flat.add(new THREE.CylinderGeometry(0.5, 0.5, 0.03, 20), '#A98A62', x, Y + 0.0, z); for (const [dx, y, dz, r] of [[0, 2.0, 0, 0.82], [0.45, 2.35, -0.15, 0.6], [-0.42, 2.3, 0.2, 0.58], [0.05, 2.75, 0.05, 0.55]]) solid.add(new THREE.IcosahedronGeometry(r * s, 2), pick(LEAF), x + dx * s, Y + y * s, z + dz * s); };
  for (let x = bx0 + 2.6; x < bx1 - 1.5; x += 4.3) { if (Math.abs(x - doorX) > 1.7) tree(x, bz0 + 0.75, 0.86); tree(x + 1.2, rows[0][1] - 0.8, 0.95); tree(x + 0.6, rows[2][0] + 0.8, 0.8); } for (let z = bz0 + 5; z < bz1 - 2; z += 4.6) { tree(cols[0][1] - 0.8, z, 0.95); tree(bx1 - 0.9, z, 0.85); }
  const gz0 = z1 + 2.3, gz1 = bz1 - 1.6, gx0 = x0 - 0.6, gx1 = x1 + 3; if (gz1 - gz0 > 2) {
    flat.soft(gx1 - gx0, 0.06, gz1 - gz0, '#8CBF6E', (gx0 + gx1) / 2, Y + 0.01, (gz0 + gz1) / 2, 0, 0.02); flat.box(1.3, 0.07, gz1 - gz0 + 0.02, '#EFE4CF', (gx0 + gx1) / 2, Y + 0.012, (gz0 + gz1) / 2); flat.add(new THREE.CylinderGeometry(1.35, 1.35, 0.075, 40), '#EFE4CF', (gx0 + gx1) / 2, Y + 0.012, (gz0 + gz1) / 2);
    const fx = (gx0 + gx1) / 2, fz = (gz0 + gz1) / 2; solid.add(new THREE.CylinderGeometry(0.72, 0.8, 0.26, 36), '#F4EEE0', fx, Y + 0.17, fz); solid.add(new THREE.CylinderGeometry(0.6, 0.6, 0.02, 36), '#7CC3DE', fx, Y + 0.3, fz); solid.add(new THREE.CylinderGeometry(0.07, 0.12, 0.42, 16), '#F4EEE0', fx, Y + 0.45, fz); solid.add(new THREE.SphereGeometry(0.13, 18, 12), '#F4EEE0', fx, Y + 0.7, fz);
    for (let i = 0; i < 26; i++) { const x = rnd(gx0 + 0.4, gx1 - 0.4), z = rnd(gz0 + 0.3, gz1 - 0.3); if (Math.abs(x - fx) < 1.1 || Math.hypot(x - fx, z - fz) < 1.8) continue; if (i % 3) { solid.add(new THREE.IcosahedronGeometry(rnd(0.16, 0.32), 2).scale(1.1, 0.8, 1), pick(LEAF), x, Y + 0.18, z); } else for (let k = 0; k < 4; k++) solid.add(new THREE.SphereGeometry(0.055, 10, 8), pick(['#F2789A', '#FFD25E', '#FFFFFF', '#B78BE0']), x + rnd(-0.2, 0.2), Y + 0.16, z + rnd(-0.2, 0.2)); }
    for (const s of [-1, 1]) { const x = fx + s * 2.2; for (let k = 0; k < 3; k++) solid.box(1.3, 0.04, 0.11, '#C98F57', x, Y + 0.36, fz + 0.9 + k * 0.14); solid.box(1.3, 0.3, 0.05, '#C98F57', x, Y + 0.58, fz + 1.28); for (const e of [-0.5, 0.5]) solid.box(0.06, 0.36, 0.42, '#3D4358', x + e, Y + 0.18, fz + 1.05); }
  }
  /* street lamps, with a pool of light after dark */
  const poolM = light.glow(new THREE.MeshBasicMaterial({ transparent: true, depthWrite: false, toneMapped: false, blending: THREE.AdditiveBlending, map: canvas(128, 128, (c) => { const r = c.createRadialGradient(64, 64, 2, 64, 64, 63); r.addColorStop(0, 'rgba(255,190,110,.75)'); r.addColorStop(0.5, 'rgba(255,170,90,.26)'); r.addColorStop(1, 'rgba(255,160,80,0)'); c.fillStyle = r; c.fillRect(0, 0, 128, 128); }) }), 0.75), bulbM = light.window(new THREE.MeshStandardMaterial({ color: '#FFF6E0', emissive: '#FFC777' })), bulbs = batch(bulbM), pools = [];
  bulbM.vertexColors = true; const lamp = (x, z) => { solid.add(new THREE.CylinderGeometry(0.035, 0.055, 2.7, 10), '#39415A', x, Y + 1.35, z); solid.add(new THREE.CylinderGeometry(0.1, 0.12, 0.14, 12), '#39415A', x, Y + 0.07, z); solid.add(new THREE.ConeGeometry(0.22, 0.14, 18), '#39415A', x, Y + 2.92, z); bulbs.add(new THREE.SphereGeometry(0.15, 18, 12), '#FFFFFF', x, Y + 2.76, z); pools.push(new THREE.PlaneGeometry(4.6, 4.6).rotateX(-Math.PI / 2).translate(x, Y + 0.03, z)); };
  for (let x = bx0 + 0.9; x < bx1; x += 8.4) { lamp(x, bz0 + 0.5); lamp(x + 3, bz1 - 0.5); lamp(x + 2, rows[0][1] - 0.45); } for (let z = bz0 + 7; z < bz1 - 3; z += 8) lamp(bx1 - 0.45, z);
  { const p = new THREE.Mesh(mergeGeometries(pools), poolM); p.renderOrder = 1; g.add(p); }
  /* vehicles */
  const carM = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.32, metalness: 0.12, envMapIntensity: 0.8 }), headM = light.glow(new THREE.MeshBasicMaterial({ transparent: true, depthWrite: false, toneMapped: false, blending: THREE.AdditiveBlending, map: poolM.map }), 0.6);
  const wheel = (b, x, y, z, r, w) => { b.add(new THREE.CylinderGeometry(r, r, w, 20).rotateX(Math.PI / 2), '#2A2C36', x, y, z); b.add(new THREE.CylinderGeometry(r * 0.55, r * 0.55, w + 0.02, 14).rotateX(Math.PI / 2), '#D5DAE4', x, y, z); };
  function car(c) {                                // drives towards +x
    const o = new THREE.Group(), b = batch(carM); b.soft(3.1, 0.52, 1.4, c, 0, 0.5, 0, 0, 0.2); b.soft(1.75, 0.5, 1.24, '#2E3C52', -0.12, 0.93, 0, 0, 0.2); b.soft(1.5, 0.1, 1.2, c, -0.14, 1.17, 0, 0, 0.05); for (const x of [-0.98, 0.98]) for (const z of [-0.64, 0.64]) wheel(b, x, 0.27, z, 0.27, 0.2); for (const z of [-0.46, 0.46]) { b.soft(0.06, 0.13, 0.26, '#FFF6D8', 1.54, 0.56, z, 0, 0.03); b.soft(0.06, 0.12, 0.26, '#D2414A', -1.54, 0.56, z, 0, 0.03); } b.box(0.05, 0.1, 0.6, '#E9EDF4', 1.55, 0.4, 0); b.done(o);
    const h = new THREE.Mesh(new THREE.PlaneGeometry(3.4, 2.2).rotateX(-Math.PI / 2), headM); h.position.set(3, 0.04, 0); o.add(h); return o;
  }
  const bikeParts = (b, c, x = 0, z = 0, a = 0) => { const q = batch(vm), l = []; const put = (geo, col, px, py, pz) => l.push([geo, col, px, py, pz]); put(new RoundedBoxGeometry(0.62, 0.2, 0.24, 2, 0.08), c, -0.2, 0.44, 0); put(new RoundedBoxGeometry(0.52, 0.09, 0.22, 2, 0.04), '#2C2E3A', -0.2, 0.585, 0); put(new RoundedBoxGeometry(0.4, 0.07, 0.26, 2, 0.03), c, 0.17, 0.26, 0); put(new RoundedBoxGeometry(0.09, 0.5, 0.26, 2, 0.04).rotateZ(0.28), c, 0.42, 0.5, 0); put(new RoundedBoxGeometry(0.16, 0.13, 0.17, 2, 0.05), c, 0.36, 0.82, 0); put(new THREE.CapsuleGeometry(0.018, 0.4, 4, 8).rotateX(Math.PI / 2), '#2C2E3A', 0.3, 0.86, 0); put(new THREE.SphereGeometry(0.05, 12, 8), '#FFF6D8', 0.45, 0.82, 0); for (const w of [-0.46, 0.52]) { put(new THREE.TorusGeometry(0.17, 0.055, 10, 24), '#2A2C36', w, 0.21, 0); put(new THREE.CylinderGeometry(0.1, 0.1, 0.05, 14).rotateX(Math.PI / 2), '#D5DAE4', w, 0.21, 0); }
    for (const [geo, col, px, py, pz] of l) b.add(geo.translate(px, py, pz), col, x, Y, z, a); void q; };
  const paints = ['#E2604F', '#F4F1EA', '#3D7BE0', '#40455A', '#3BA06A', '#F0B23C']; for (let i = 0; i < 6; i++) { const x = x0 + 0.8 + i * 0.82; if (Math.abs(x - doorX) > 1.5) bikeParts(solid, paints[i % 6], x, z0 - 1.9, Math.PI / 2 - 0.18); }
  flat.box(1.9, 0.02, z0 - bz0 - 0.1, '#F4ECDB', doorX, Y + 0.006, (z0 + bz0) / 2);
  const movers = [], lane = (o, axis, at, dir, v, from, to, s0) => { o.scale.setScalar(o.userData.k || 1); g.add(o); o.rotation.y = axis === 'x' ? (dir > 0 ? 0 : Math.PI) : dir > 0 ? -Math.PI / 2 : Math.PI / 2; movers.push({ o, axis, at, dir, v, from, to, s: s0 }); };
  const E0 = bx0 - 33, E1 = bx1 + 33, Z0 = bz0 - 27, Z1 = bz1 + 29, rider = (c, look) => { const o = new THREE.Group(), b = batch(carM); bikeParts(b, c); b.done(o); const p = makePerson({ ...look, acc: 'cap', cap: pick(['#E2604F', '#3D7BE0', '#F0B23C', '#F4F1EA']) }); applyPose(p, { ...poseOf(p, 'counter', 0, { t: 0, sit: true }), lsz: 0.16, rsz: 0.16 }, 1); p.root.rotation.y = Math.PI / 2; p.root.position.set(-0.16, 0.36, 0); o.add(p.root); o.userData.k = 1.15; return o; };
  lane(car('#E2604F'), 'x', bz0 - ROAD * 0.26, -1, 4.2, E0, E1, 12); lane(car('#F4F1EA'), 'x', bz0 - ROAD * 0.74, 1, 4.8, E0, E1, 30); lane(car('#3D7BE0'), 'z', bx1 + ROAD * 0.74, 1, 4, Z0, Z1, 20); lane(car('#F0B23C'), 'x', bz1 + ROAD * 0.74, 1, 4.4, E0, E1, 44); lane(car('#7FA08A'), 'z', bx0 - ROAD * 0.26, -1, 4.1, Z0, Z1, 35);
  lane(rider('#3BA06A', { shirt: '#F2A65A' }), 'x', bz0 - ROAD * 0.4, -1, 3.4, E0, E1, 34); lane(rider('#E2604F', { shirt: '#5C9AD0', style: 'ponytail' }), 'x', bz0 - ROAD * 0.6, 1, 3.6, E0, E1, 10); lane(rider('#F4F1EA', { shirt: '#C98BC0', style: 'bob' }), 'z', bx1 + ROAD * 0.3, -1, 3.2, Z0, Z1, 40);
  /* passers-by, on the pavements */
  const walkers = [[{ shirt: '#E8A24A', style: 'bob', outfit: 'dress', hair: '#5A3A2A' }, 'x', bz0 + 1.75, 1, 0.9], [{ shirt: '#5B8FC9', style: 'plain', pants: '#3E4458' }, 'x', bz0 + 2.3, -1, 1.05], [{ shirt: '#79B07A', style: 'ponytail', acc: 'tote' }, 'x', bz1 - 1.1, 1, 0.85], [{ shirt: '#D9785F', style: 'crop', outfit: 'hoodie' }, 'x', rows[0][1] - 1.5, -1, 0.95], [{ shirt: '#B58AD0', style: 'long', outfit: 'dress' }, 'x', rows[2][0] + 1.5, 1, 0.9]].map(([c, , z, dir, v], i) => {
    const p = makePerson({ name: `w${i}`, ...c }), o = new THREE.Group(); p.root.rotation.y = (dir * Math.PI) / 2; o.add(p.root, p.shadow); o.scale.setScalar(1.25); g.add(o); return { p, o, z, dir, v, s: rnd(0, bx1 - bx0 - 3), ph: i };
  });
  walls.done(g); glass.done(g); solid.done(g); flat.done(g); bulbs.done(g);
  return {
    group: g,
    update(dt, t) {
      if (!g.visible) return;
      for (const m of movers) { const L = m.to - m.from; m.s = (m.s + m.v * dt) % L; const v = m.dir > 0 ? m.from + m.s : m.to - m.s; if (m.axis === 'x') m.o.position.set(v, Y - 0.16, m.at); else m.o.position.set(m.at, Y - 0.16, v); }
      for (const w of walkers) { const L = bx1 - bx0 - 3; w.s = (w.s + w.v * dt) % L; w.o.position.set(w.dir > 0 ? bx0 + 1.5 + w.s : bx1 - 1.5 - w.s, 0, w.z); w.ph += (dt * w.v * 7.6) / 1.25; applyPose(w.p, poseOf(w.p, 'walk', w.ph, { t, v: 0.9 }), dt); face(w.p, t, false); }
    },
    setVisible(on) { g.visible = !!on; },
  };
}
