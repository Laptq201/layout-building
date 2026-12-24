// The 3D side of the store view: floor with hidden parts, shelves and people. World metres (x, y) -> three (x, 0, -y).
// Seen from straight above it is the 2D plan; tilted, the same scene is a small dollhouse shop.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { createLight } from './light.js';
import { applyPose, face, makePerson, outline as edgeM, poseOf } from './people.js';
import { CATS, shelfFrame } from './plan.js';
import { createStreet } from './street.js';

const LEAN = 0.95, TALL = 1.2;              // plan view only: figures lean back so faces, uniforms and hands show, not just hair
const TURN = 1.75;               // plan view only: a figure turns its back no further than this, the ring's nose shows the true direction
// Look taken from photos of Vinamilk's stores since 12/2023 (read by eye, no logo copied): cream terrazzo, light oak, royal blue.
// Blue and cream are the colours vinamilk.com.vn itself uses (#0213B0, #FFFFF1); the rest is read off photos by eye.
const C = { blue: '#1430C4', cream: '#FFFFF1', wall: '#FFF6E2', oak: '#DDB780', oakDark: '#B98E58', veil: '#C3CFE8', revealed: '#1FB5A8' };
const ENV = 0.38;                 // how much of the studio room's light lands on things
const mat = (color, o = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.8, envMapIntensity: ENV, ...o });
const box = (w, h, d, m, r = 0.02) => { const o = new THREE.Mesh(new RoundedBoxGeometry(w, h, d, 2, Math.min(r, w / 2.1, h / 2.1, d / 2.1)), m); o.castShadow = o.receiveShadow = true; return o; };
/** One mesh per look instead of one per plank: hundreds of small still things become a few draw calls. */
function bake(group) {
  group.updateMatrixWorld(true); const plain = new Map(), many = new Map(), out = new THREE.Group(), I = new THREE.Matrix4(), M = new THREE.Matrix4(), root = group.matrixWorld.clone().invert(), gone = [];
  group.traverse((o) => {
    if (!o.isMesh) return; const W = new THREE.Matrix4().multiplyMatrices(root, o.matrixWorld), m = o.material; gone.push(o);
    if (o.isInstancedMesh) {
      const k = o.geometry.uuid + m.uuid; if (!many.has(k)) many.set(k, { o, at: [] });
      for (let i = 0; i < o.count; i++) { o.getMatrixAt(i, I); many.get(k).at.push(M.multiplyMatrices(W, I).clone()); }
    } else {
      const k = [m.type, m.color?.getHex(), m.roughness, m.metalness, m.opacity, m.map?.uuid, o.castShadow, o.receiveShadow].join(); if (!plain.has(k)) plain.set(k, { o, geos: [] });
      let g = o.geometry.index ? o.geometry.toNonIndexed() : o.geometry.clone(); for (const a of Object.keys(g.attributes)) if (!['position', 'normal', 'uv'].includes(a)) g.deleteAttribute(a);
      g.clearGroups(); plain.get(k).geos.push(g.applyMatrix4(W));
    }
  });
  for (const { o, geos } of plain.values()) { const m = new THREE.Mesh(mergeGeometries(geos), o.material); m.castShadow = o.castShadow; m.receiveShadow = o.receiveShadow; out.add(m); for (const g of geos) g.dispose(); }
  for (const { o, at } of many.values()) { const m = new THREE.InstancedMesh(o.geometry, o.material, at.length); at.forEach((x, i) => m.setMatrixAt(i, x)); m.castShadow = o.castShadow; m.receiveShadow = o.receiveShadow; m.frustumCulled = false; out.add(m); }
  for (const o of gone) { o.removeFromParent(); if (o.isInstancedMesh) o.dispose(); }
  group.add(out); return group;
}
export const HAIRS = ['#4A3128', '#33282A', '#6A4530', '#3A3040', '#7A5638'];
export const SHIRTS = ['#C95F4A', '#6E8F5A', '#8A6BB0', '#C99A3C', '#4E8C8A', '#B0567E', '#7A6A58'];

export function createWorld(stage, scene, looks = {}) {
  const { grid: G } = scene, scn = new THREE.Scene();
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, stencil: true });   // stencil: the figures' outline (people.js)
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
  renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  stage.prepend(renderer.domElement);
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  const cx = G.x0 + (G.nx * G.cell) / 2, cz = -(G.y0 + (G.ny * G.cell) / 2);
  const light = createLight(scn, renderer, [cx, cz], [[-0.25, -0.22], [0.25, -0.22], [-0.25, 0.25], [0.25, 0.25]].map(([a, b]) => [cx + a * G.nx * G.cell, 2.3, cz + b * G.ny * G.cell])); light.reach(8.5);
  light.on((n) => { edgeM.color.copy(n.edge); });

  /* ---------- floor: one smooth terrazzo floor; a mist lies on what no camera has seen ---------- */
  const W = G.nx * G.cell, H = G.ny * G.cell, B = scene.boundary;
  const canvas = (w, h) => Object.assign(document.createElement('canvas'), { width: w, height: h });
  const tex = (w, h, draw) => { const c = canvas(w, h); draw(c.getContext('2d'), w, h); const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8; return t; };
  let sd = 5; const rnd = (a = 0, b = 1) => { sd = (sd * 16807) % 2147483647; return a + (sd / 2147483647) * (b - a); };
  const terrazzo = tex(1024, 1024, (g, w) => {      // 2.4 m of floor: four slabs of 1.2 m
    g.fillStyle = '#F7EDD9'; g.fillRect(0, 0, w, w);
    const chips = ['#D9C7A8', '#C8B08A', '#E9DDC6', '#B9C3DA', '#FFFFFF', '#CDBFA9'];
    for (let i = 0; i < 2600; i++) { g.fillStyle = chips[i % chips.length]; g.globalAlpha = rnd(0.35, 0.9); g.beginPath(); g.ellipse(rnd(0, w), rnd(0, w), rnd(1.5, 6), rnd(1, 4), rnd(0, 3), 0, 7); g.fill(); }
    g.globalAlpha = 1; g.fillStyle = 'rgba(150,130,100,.35)'; for (const k of [0, w / 2]) { g.fillRect(k, 0, 2.5, w); g.fillRect(0, k, w, 2.5); }
  });
  terrazzo.wrapS = terrazzo.wrapT = THREE.RepeatWrapping; terrazzo.repeat.set(1 / 2.4, 1 / 2.4);
  const outline = (pts) => new THREE.Shape(pts.map(([x, y]) => new THREE.Vector2(x, y)));
  const flat = (shape, m, h) => { const o = new THREE.Mesh(new THREE.ShapeGeometry(shape), m); o.rotation.x = -Math.PI / 2; o.position.y = h; scn.add(o); return o; };
  flat(outline(B), new THREE.MeshStandardMaterial({ map: terrazzo, roughness: 0.4, envMapIntensity: 0.3 }), 0).receiveShadow = true;
  { const K = 90, px = (x, y) => [(x - G.x0) * K, (G.y0 + H - y) * K], ink = (g, pts, blur, a, line) => { const D = 5000; g.save(); g.shadowColor = `rgba(74,48,30,${a})`; g.shadowBlur = blur * K; g.shadowOffsetX = D; g.beginPath(); pts.forEach((q, i) => { const [x, y] = px(...q); g[i ? 'lineTo' : 'moveTo'](x - D, y); }); g.closePath(); if (line) { g.lineWidth = line * K; g.stroke(); } else g.fill(); g.restore(); };
    const box4 = (f) => { const c = Math.cos(f.a), q = Math.sin(f.a); return [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, b]) => { const u = (a * f.w) / 2, v = (b * f.d) / 2; return [f.x + u * c - v * q, f.y + u * q + v * c]; }); };
    const ao = tex(Math.round(W * K), Math.round(H * K), (g) => { ink(g, B, 0.55, 0.5, 0.16); ink(g, B, 0.14, 0.45, 0.06); for (const sh of scene.shelves) { ink(g, sh.polygon, 0.42, 0.62); ink(g, sh.polygon, 0.1, 0.6); } for (const f of scene.fixtures || []) { const q = f.kind === 'table' ? Array.from({ length: 28 }, (_, i) => [f.x + Math.cos(i * 0.2244) * f.w * 0.44, f.y + Math.sin(i * 0.2244) * f.w * 0.44]) : box4(f); ink(g, q, 0.3, 0.4); ink(g, q, 0.08, 0.35); } for (const z of scene.zone_x || []) ink(g, z.polygon, 0.25, 0.4); });
    const m = new THREE.Mesh(new THREE.PlaneGeometry(W, H).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({ map: ao, transparent: true, depthWrite: false, toneMapped: false })); m.position.set(cx, 0.004, cz); m.renderOrder = 0.5; scn.add(m); }
  // R = hidden, G = revealed by a person; the shader rounds the 10 cm cells into soft contours
  const cells = new Uint8Array(G.nx * G.ny * 4), cellTex = new THREE.DataTexture(cells, G.nx, G.ny); cellTex.magFilter = cellTex.minFilter = THREE.LinearFilter;
  const mist = { value: 0.6 };
  const coverage = flat(outline(B), new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, toneMapped: false,
    uniforms: { t: { value: cellTex }, o: { value: new THREE.Vector2(G.x0, G.y0) }, s: { value: new THREE.Vector2(W, H) }, px: { value: new THREE.Vector2(1 / G.nx, 1 / G.ny) }, hid: { value: new THREE.Color(C.veil) }, rev: { value: new THREE.Color(C.revealed) }, mist },
    vertexShader: 'varying vec2 w; void main(){ w = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }',
    fragmentShader: `varying vec2 w; uniform sampler2D t; uniform vec2 o, s, px; uniform vec3 hid, rev; uniform float mist;
      void main(){
        vec2 u = (w - o) / s, a = vec2(0.);
        for (int j = -2; j <= 2; j++) for (int i = -2; i <= 2; i++) a += texture2D(t, u + vec2(i, j) * px * .8).rg;
        a /= 25.;
        float h = smoothstep(.40, .56, a.r), r = smoothstep(.35, .6, a.g) * (1. - h), rim = smoothstep(.36, .46, a.r) * (1. - smoothstep(.5, .62, a.r));
        float hatch = smoothstep(.46, .5, abs(fract((w.x + w.y) / .22) - .5));
        vec3 c = mix(rev, hid * (1. - .07 * hatch), h); c = mix(c, vec3(1.), rim * .55);
        gl_FragColor = vec4(c, max(h * mist, r * .26));
        #include <colorspace_fragment>
      }`,
  }), 0.008);
  coverage.visible = false;                        // which floor the cameras saw: shown on request (setCoverage)
  const fading = new Map();      // cell -> how much mist is left while it lifts
  let known = null;
  function setFloor(state, animate) {              // state: Nav.state (0 blocked, 1 seen, 2 hidden, 3 revealed)
    if (known && known.every((v, i) => v === state[i])) return;
    for (let i = 0; i < state.length; i++) {
      let s = state[i];
      if (s === 0) {                               // under a shelf or the wall line: mist only where all the floor around is mist
        let h = 0, v = 0; for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) { const n = state[i + dy * G.nx + dx]; if (n === 2) h++; else if (n) v++; }
        s = h && !v ? 2 : 0;
      }
      cells[i * 4 + 1] = s === 3 ? 255 : 0;
      if (s === 3 && animate && known && known[i] !== 3) { fading.set(i, 1); cells[i * 4] = 255; }
      else if (s !== 3 || !fading.has(i)) cells[i * 4] = s === 2 ? 255 : 0;
      if (s !== 3 || !animate) fading.delete(i), cells[i * 4] = s === 2 ? 255 : 0;
    }
    known = state.slice(); cellTex.needsUpdate = true;
  }

  /* ---------- the shell: walls on the measured boundary (their height is not measured), a door at the assumed entry ---------- */
  const deco = new THREE.Group(); scn.add(deco);   // stands on nothing but the page: hidden once the street is there
  const wallM = mat(C.wall, { roughness: 0.9 }), capM = mat(C.blue, { roughness: 0.4 }), oakM = mat(C.oak, { roughness: 0.6 }), T = 0.12;
  const glass = new THREE.MeshStandardMaterial({ color: '#CFE4FF', transparent: true, opacity: 0.32, roughness: 0.08, metalness: 0.1 });
  const creamM = mat('#FFFFFF', { roughness: 0.55 }), arch = (w, h, r = w / 2) => { const a = new THREE.Shape(); a.moveTo(-w / 2, 0); a.lineTo(w / 2, 0); a.lineTo(w / 2, h - r); a.absarc(0, h - r, r, 0, Math.PI); a.lineTo(-w / 2, 0); return a; };
  const archFrame = (() => { const a = arch(0.88, 0.94); a.holes.push(new THREE.Path(arch(0.74, 0.87).getPoints(20))); return new THREE.ExtrudeGeometry(a, { depth: 0.035, bevelEnabled: false, curveSegments: 24 }); })(), archGlass = new THREE.ShapeGeometry(arch(0.76, 0.88), 24);
  { const u = archGlass.attributes.uv, q = archGlass.attributes.position; for (let i = 0; i < u.count; i++) u.setXY(i, q.getX(i) / 0.76 + 0.5, q.getY(i) / 0.88); }
  const skyM = new THREE.MeshBasicMaterial({ map: tex(128, 160, (g, w, h) => { const q = g.createLinearGradient(0, 0, 0, h); q.addColorStop(0, '#A9D2F6'); q.addColorStop(0.6, '#DCEEFB'); q.addColorStop(1, '#F7F3E6'); g.fillStyle = q; g.fillRect(0, 0, w, h); g.fillStyle = 'rgba(255,255,255,.85)'; for (const [x, y, k] of [[34, 70, 1], [52, 64, 1.3], [70, 72, 1], [94, 100, 0.8], [108, 96, 1]]) { g.beginPath(); g.arc(x, y, 11 * k, 0, 7); g.fill(); } g.fillStyle = 'rgba(112,170,110,.9)'; for (const [x, k] of [[8, 1], [34, 1.35], [66, 1], [96, 1.45], [122, 1.1]]) { g.beginPath(); g.arc(x, h + 4, 21 * k, 0, 7); g.fill(); } }), toneMapped: false });
  const globeM = light.window(new THREE.MeshStandardMaterial({ color: '#FFF8E8', emissive: '#FFCF8A', roughness: 0.4 })), haloM = light.glow(new THREE.SpriteMaterial({ transparent: true, depthWrite: false, toneMapped: false, blending: THREE.AdditiveBlending, map: tex(128, 128, (g) => { const q = g.createRadialGradient(64, 64, 3, 64, 64, 63); q.addColorStop(0, 'rgba(255,205,130,.85)'); q.addColorStop(0.35, 'rgba(255,180,95,.28)'); q.addColorStop(1, 'rgba(255,170,80,0)'); g.fillStyle = q; g.fillRect(0, 0, 128, 128); }) }), 0.8);
  light.on((n) => { skyM.color.set('#FFFFFF').lerp(new THREE.Color('#33407C'), Math.min(1, n.win / 1.25)); if (n.win > 0.05 && n.win < 1.1) skyM.color.lerp(new THREE.Color('#FFB184'), 0.55); });
  /** Walls on outline B with a door at the edge nearest to `entry`. */
  function buildShell(B, entry, room) {
  const shell = new THREE.Group(); scn.add(shell);
  const area = B.reduce((s, p, i) => { const q = B[(i + 1) % B.length]; return s + p[0] * q[1] - q[0] * p[1]; }, 0), turn = Math.sign(area) || 1;
  const edges = B.map((p, i) => { const q = B[(i + 1) % B.length], L = Math.hypot(q[0] - p[0], q[1] - p[1]), d = [(q[0] - p[0]) / L, (q[1] - p[1]) / L]; return { p, d, L, n: [d[1] * turn, -d[0] * turn] }; });
  const away = (e) => { const [x, y] = entry, u = (x - e.p[0]) * e.d[0] + (y - e.p[1]) * e.d[1]; return Math.hypot(x - e.p[0] - e.d[0] * Math.max(0, Math.min(e.L, u)), y - e.p[1] - e.d[1] * Math.max(0, Math.min(e.L, u))); };
  const doorEdge = edges.reduce((a, e) => (away(e) < away(a) ? e : a));
  for (const e of edges) {
    if (e.L < 0.05) continue;
    const back = e.n[0] * 0.47 - e.n[1] * 0.88 < 0, h = back ? 1.95 : 0.2, g = new THREE.Group();   // the two far walls stand, the near ones stay low so nothing is covered
    g.position.set(e.p[0], 0, -e.p[1]); g.rotation.y = Math.atan2(e.d[1], e.d[0]); shell.add(g);
    const out = turn, put = (o, x, y, z) => { o.position.set(x, y, z * out); g.add(o); return o; };   // local z * out = outwards
    const piece = (a, b) => {
      const l = b - a, m = (a + b) / 2; if (l < 0.02) return;
      put(box(l, h, T, wallM, 0.01), m, h / 2, T / 2); put(box(l, 0.05, T + 0.02, capM, 0.02), m, h + 0.02, T / 2);
      if (!back) return;
      put(box(l, 0.09, 0.03, mat(C.oakDark), 0.008), m, 0.045, -0.012);
      const n = Math.floor(l / 0.09), slats = new THREE.InstancedMesh(new THREE.BoxGeometry(0.055, 0.56, 0.025), oakM, n), M = new THREE.Matrix4();   // slatted oak panel
      for (let i = 0; i < n; i++) slats.setMatrixAt(i, M.makeTranslation(a + (i + 0.5) * (l / n), 0.37, -0.01 * out));
      slats.castShadow = slats.receiveShadow = true; g.add(slats); put(box(l, 0.03, 0.06, oakM, 0.01), m, 0.665, -0.02);
      const k = Math.floor((l - 0.5) / 1.5);      // arched windows with a lamp between them
      for (let i = 0; i < k; i++) { const x = m + (i - (k - 1) / 2) * 1.5, win = new THREE.Group(); win.add(new THREE.Mesh(archFrame, creamM), new THREE.Mesh(archGlass, skyM)); win.children[1].position.z = 0.004; for (const [w2, h2, y2] of [[0.02, 0.8, 0.4], [0.74, 0.02, 0.42]]) { const b = new THREE.Mesh(new THREE.BoxGeometry(w2, h2, 0.02), creamM); b.position.set(0, y2, 0.014); win.add(b); } win.children[0].castShadow = true; if (out > 0) win.rotation.y = Math.PI; put(win, x, 0.78, -0.004);
        if (i < k - 1) { const q = put(new THREE.Mesh(new THREE.SphereGeometry(0.075, 24, 16), globeM), x + 0.75, 1.32, -0.12); put(box(0.03, 0.03, 0.1, capM, 0.01), x + 0.75, 1.24, -0.06); const halo = new THREE.Sprite(haloM); halo.scale.setScalar(1.15); q.add(halo); } }
    };
    if (e !== doorEdge) {
      const u = room && (room.door[0] - e.p[0]) * e.d[0] + (room.door[1] - e.p[1]) * e.d[1];
      if (room && Math.abs((room.door[0] - e.p[0]) * e.n[0] + (room.door[1] - e.p[1]) * e.n[1]) < 0.05 && u > 0 && u < e.L) { piece(-T, u - 0.5); piece(u + 0.5, e.L + T); } else piece(-T, e.L + T);
      continue;
    }
    const u = Math.max(0.85, Math.min(e.L - 0.85, (entry[0] - e.p[0]) * e.d[0] + (entry[1] - e.p[1]) * e.d[1])), w = 0.72, top = Math.max(h, 0.2);
    piece(-T, u - w); piece(u + w, e.L + T);
    for (const s of [-1, 1]) { put(box(0.07, top + 0.12, T + 0.06, capM, 0.015), u + s * w, (top + 0.12) / 2, T / 2); put(box(w * 0.86, top - 0.08, 0.025, glass, 0.005), u + s * w * 0.98, top / 2, T + w * 0.43).rotation.y = Math.PI / 2; }
    put(box(w * 2 + 0.2, 0.2, T + 0.1, capM, 0.03), u, top + 0.12, T / 2);
    const mk = (geo, m, x, y, z) => { const o = new THREE.Mesh(geo, m); o.castShadow = o.receiveShadow = true; return put(o, x, y, z); };
    const pots = new THREE.Group(); g.add(pots);
    for (const s of [-1, 1]) {                     // two pot plants outside the door
      const x = u + s * (w + 0.5), z = T + 0.34; pots.add(mk(new THREE.CylinderGeometry(0.17, 0.12, 0.3, 24), mat('#FFFDF4', { roughness: 0.4 }), x, 0.1, z));
      for (let i = 0; i < 9; i++) { const a = i * 2.4, r = 0.05 + (i % 3) * 0.05; pots.add(mk(new THREE.IcosahedronGeometry(0.12, 1), mat(['#4E8A3A', '#62A04A', '#78B256'][i % 3], { roughness: 0.6 }), x + Math.sin(a) * r, 0.36 + (i % 4) * 0.09, z + Math.cos(a) * r)); }
    }
  }
  shell.add(place(box(1.25, 0.024, 0.7, mat('#2350D8', { roughness: 1 }), 0.012), entry, 0.016));   // the blue mat at the door
  return shell;
  }
  const place = (o, [x, y], h = 0) => { o.position.set(x, h, -y); return o; };
  const shell = buildShell(B, scene.entry, scene.storage);
  if (scene.storage) buildStorage(scene.storage);
  function buildStorage(R) {                       // made up: a closed room with a roof, so whoever goes in is out of sight
    const g = new THREE.Group(), h = 1.35, q = 0.1, put = (o, x, y, z) => { o.position.set(x, y, z); g.add(o); return o; }; scn.add(g);
    g.position.set(R.centre[0], 0, -R.centre[1]); g.rotation.y = R.a;                                        // local x = outwards, z = -(along the wall)
    const dz = (R.door[0] - R.centre[0]) * Math.sin(R.a) - (R.door[1] - R.centre[1]) * Math.cos(R.a), W = R.w, D = R.d, x0 = -D / 2, side = (z0, z1) => { if (z1 - z0 > 0.02) put(box(q, h, z1 - z0, wallM, 0.01), x0 + q + 0.03, h / 2, (z0 + z1) / 2); };
    side(-W / 2, dz - 0.45); side(dz + 0.45, W / 2); put(box(q, h, W, wallM, 0.01), D / 2, h / 2, 0); for (const k of [-1, 1]) put(box(D, h, q, wallM, 0.01), 0, h / 2, k * (W / 2 - q / 2));
    put(box(D + 0.16, 0.1, W + 0.12, mat('#EFE7D6', { roughness: 0.95 }), 0.03), 0.04, h + 0.05, 0); for (const k of [-1, 1]) { put(box(D + 0.2, 0.12, 0.07, capM, 0.02), 0.04, h + 0.1, k * (W / 2 + 0.03)); put(box(0.07, 0.12, W + 0.12, capM, 0.02), 0.04 + k * (D / 2 + 0.06), h + 0.1, 0); }
    for (const [x, z] of [[0.5, -0.9], [0.5, 0.2]]) { put(box(0.7, 0.3, 0.7, mat('#C9D0DC', { roughness: 0.6 }), 0.04), x, h + 0.25, z); const fan = put(new THREE.Mesh(new THREE.CylinderGeometry(0.25, 0.25, 0.02, 28), mat('#7C869A')), x, h + 0.41, z); fan.castShadow = false; }   // air conditioning on the roof
    const slats = new THREE.InstancedMesh(new THREE.BoxGeometry(0.06, h - 0.3, 0.03), oakM, Math.floor((D - 0.3) / 0.11)); { const Q = new THREE.Matrix4(); for (let i = 0; i < slats.count; i++) slats.setMatrixAt(i, Q.makeTranslation(-D / 2 + 0.2 + i * 0.11, h / 2 + 0.02, W / 2 + 0.015)); slats.castShadow = slats.receiveShadow = true; g.add(slats); }
    const bed = mat('#C98F57', { roughness: 0.7 }), leaf = ['#5C9A4C', '#79B45F', '#4C8A48'].map((c) => mat(c, { roughness: 0.8 })); for (const [x, z, w, d] of [[D / 2 - 0.35, 0, 0.34, W - 0.7], [-0.1, W / 2 - 0.36, D - 1.1, 0.34]]) { put(box(w, 0.2, d, bed, 0.03), x, h + 0.2, z); const L = Math.max(w, d), n = Math.floor(L / 0.24); for (let i = 0; i < n; i++) { const u = (i - (n - 1) / 2) * 0.24, b = put(new THREE.Mesh(new THREE.IcosahedronGeometry(0.15 + (i % 3) * 0.03, 2), leaf[i % 3]), x + (w > d ? u : 0), h + 0.36 + (i % 2) * 0.04, z + (w > d ? 0 : u)); b.castShadow = b.receiveShadow = true; } }
    const strip = new THREE.MeshStandardMaterial({ color: '#DCEBFF', transparent: true, opacity: 0.55, roughness: 0.2 }); for (let i = 0; i < 6; i++) put(box(0.015, h - 0.25, 0.13, strip, 0.004), x0 + 0.06, (h - 0.25) / 2, dz - 0.375 + i * 0.15);   // a strip curtain in the doorway
    put(box(0.05, 0.2, 0.96, capM, 0.02), x0 + 0.06, h - 0.1, dz);
  }
  // a thin pavement the shop stands on, and its soft shadow on the page
  const lot = [...B, ...(scene.storage?.polygon || [])], bx = lot.map((p) => p[0]), by = lot.map((p) => p[1]), x0 = Math.min(...bx), x1 = Math.max(...bx), y0 = Math.min(...by), y1 = Math.max(...by);
  const slab = box(x1 - x0 + 1.3, 0.16, y1 - y0 + 1.3, mat('#E9E3D2', { roughness: 0.95 }), 0.07); slab.position.set((x0 + x1) / 2, -0.1, -(y0 + y1) / 2); deco.add(slab);
  const under = new THREE.Mesh(new THREE.PlaneGeometry((x1 - x0) * 1.5, (y1 - y0) * 1.6), new THREE.MeshBasicMaterial({ transparent: true, depthWrite: false, toneMapped: false, map: tex(256, 256, (g) => { const r = g.createRadialGradient(128, 128, 50, 128, 128, 128); r.addColorStop(0, 'rgba(28,44,110,.34)'); r.addColorStop(1, 'rgba(28,44,110,0)'); g.fillStyle = r; g.fillRect(0, 0, 256, 256); }) }));
  { const out = new THREE.Group(), leaf = ['#5C9A4C', '#79B45F', '#4C8A48'].map((c) => mat(c, { roughness: 0.8 })), pot = mat('#FFF9EC', { roughness: 0.6 }), wood = mat('#C98F57', { roughness: 0.65 }), trunk = mat('#8A6244'), z = -Math.min(...B.map((p) => p[1])) + 0.42, a = Math.min(...B.map((p) => p[0])), b = Math.max(...B.map((p) => p[0])), add = (o, x, y, zz) => { o.position.set(x, y, zz); o.castShadow = o.receiveShadow = true; out.add(o); };
    const bush = (x, y, zz, r, k) => add(new THREE.Mesh(new THREE.IcosahedronGeometry(r, 2), leaf[k % 3]), x, y, zz), bloom = ['#F2789A', '#FFD25E', '#FFFFFF'].map((c) => mat(c));
    for (let i = 0; i < 4; i++) { const w = 1.1, x = a + 0.75 + (i * (b - a - 1.5)) / 3; add(box(w, 0.24, 0.32, pot, 0.05), x, 0.1, z); for (let k = 0; k < 5; k++) { bush(x + (k - 2) * 0.2, 0.28 + (k % 2) * 0.05, z, 0.13 + (k % 2) * 0.025, k + i); add(new THREE.Mesh(new THREE.SphereGeometry(0.032, 10, 8), bloom[(k + i) % 3]), x + (k - 2) * 0.2 + 0.05, 0.42 + (k % 2) * 0.06, z + 0.07); } }
    for (const x of [a - 0.38, b + 0.75]) { add(new THREE.Mesh(new THREE.CylinderGeometry(0.2, 0.16, 0.3, 24), pot), x, 0.12, z + 0.02); add(new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.045, 0.5, 10), trunk), x, 0.48, z + 0.02); for (const [dx, y, dz, r] of [[0, 0.92, 0, 0.29], [0.13, 1.1, 0.05, 0.2], [-0.12, 1.08, -0.04, 0.2]]) bush(x + dx, y, z + dz, r, Math.round(r * 50)); }
    bake(out); deco.add(out); }
  under.rotation.x = -Math.PI / 2; under.position.set((x0 + x1) / 2 + 0.2, -0.2, -(y0 + y1) / 2 + 0.3); under.visible = false; deco.add(under);

  /* ---------- fixed things, from the layout ---------- */
  const oak = mat(C.oak, { roughness: 0.55 }), navy = mat(C.blue, { roughness: 0.4 });
  const led = new THREE.MeshBasicMaterial({ color: '#FFF0C4', toneMapped: false });
  const washM = light.glow(new THREE.MeshBasicMaterial({ transparent: true, depthWrite: false, toneMapped: false, blending: THREE.AdditiveBlending, map: tex(256, 64, (g, w, h) => { const im = g.createImageData(w, h); for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const e = Math.min(1, Math.min(x, w - 1 - x) / 38), v = 1 - y / (h - 1), i = (y * w + x) * 4; im.data[i] = 255; im.data[i + 1] = 196; im.data[i + 2] = 110; im.data[i + 3] = 165 * e * e * (3 - 2 * e) * v * v; } g.putImageData(im, 0, 0); }) }), 0.8);
  const inside = (x, y) => { let on = false; for (let i = 0, j = B.length - 1; i < B.length; j = i++) if ((B[i][1] > y) !== (B[j][1] > y) && x < ((B[j][0] - B[i][0]) * (y - B[i][1])) / (B[j][1] - B[i][1]) + B[i][0]) on = !on; return on; };
  // made-up packs in Vinamilk's kind of colours: no logo, no real label
  const art = (base, wave, dot) => tex(64, 128, (g, w, h) => {
    g.fillStyle = base; g.fillRect(0, 0, w, h); g.fillStyle = wave; g.beginPath(); g.moveTo(0, h * 0.68); g.bezierCurveTo(w * 0.35, h * 0.54, w * 0.6, h * 0.84, w, h * 0.64); g.lineTo(w, h); g.lineTo(0, h); g.fill();
    g.fillStyle = dot; g.beginPath(); g.arc(w / 2, h * 0.36, w * 0.24, 0, 7); g.fill(); g.fillStyle = 'rgba(255,255,255,.55)'; g.fillRect(w * 0.2, h * 0.88, w * 0.6, 4);
  });
  const bottleGeo = new THREE.LatheGeometry([[0, 0], [0.042, 0], [0.046, 0.01], [0.046, 0.12], [0.02, 0.165], [0.02, 0.18], [0.025, 0.18], [0.025, 0.205], [0, 0.205]].map(([x, y]) => new THREE.Vector2(x, y - 0.1)), 18);
  const red = mat('#B3202E', { roughness: 0.45 });                      // coolers, as in the photos
  const cupGeo = new THREE.CylinderGeometry(0.052, 0.04, 0.1, 18).translate(0, -0.045, 0), cartonGeo = new RoundedBoxGeometry(0.094, 0.2, 0.08, 2, 0.01), smallGeo = new RoundedBoxGeometry(0.1, 0.14, 0.07, 2, 0.008).translate(0, -0.03, 0);
  const tinGeo = new THREE.CylinderGeometry(0.05, 0.05, 0.13, 20).translate(0, -0.035, 0), wedgeGeo = new RoundedBoxGeometry(0.1, 0.07, 0.08, 2, 0.02).translate(0, -0.065, 0);
  const tubGeo = new THREE.CylinderGeometry(0.058, 0.048, 0.085, 20);
  // ice cream chests: white with blue patches like a cow's coat (described by the user, no photo at hand; our own drawing)
  const patches = mat('#FFFFFF', { roughness: 0.35, map: tex(1024, 512, (g) => {
    g.fillStyle = '#F7FAFF'; g.fillRect(0, 0, 1024, 512); g.fillStyle = '#1F5BDB';
    for (const [x, y, q, k] of [[90, 120, 74, 1], [300, 60, 52, 2], [260, 330, 92, 3], [520, 190, 84, 4], [470, 440, 48, 5], [700, 390, 88, 6], [760, 90, 66, 7], [940, 240, 78, 8], [60, 440, 56, 9], [930, 480, 44, 10], [620, 30, 34, 11], [400, 200, 24, 12], [840, 300, 20, 13], [150, 260, 22, 14], [600, 320, 18, 15]]) {
      const P = Array.from({ length: 9 }, (_, i) => { const a = (i / 9) * Math.PI * 2, d = q * (0.9 + 0.13 * Math.sin(k * 7.3 + a * 2) + 0.07 * Math.sin(k * 3.1 + a * 3)); return [x + Math.cos(a) * d * 1.15, y + Math.sin(a) * d]; }), mid = (i) => [(P[i % 9][0] + P[(i + 1) % 9][0]) / 2, (P[i % 9][1] + P[(i + 1) % 9][1]) / 2];
      g.beginPath(); g.moveTo(...mid(0)); for (let i = 1; i <= 9; i++) g.quadraticCurveTo(...P[i % 9], ...mid(i)); g.fill();
    }
  }) });
  // two made-up packs per kind of goods (plan.js)
  const GOODS = Object.fromEntries(Object.entries({
    fresh: [[cartonGeo, '#1238C8', '#FFFFFF', '#FFFFFF'], [cartonGeo, '#FFFFFF', '#2F6BEB', '#BFD6FF']], yogurt: [[cupGeo, '#FFFFFF', '#EF7E9C', '#FFD3DE'], [cupGeo, '#FFFFFF', '#7CC46A', '#DDF2D6']],
    drinkyo: [[bottleGeo, '#FFF3C9', '#EDA22E', '#FFFFFF'], [bottleGeo, '#FFE1E8', '#E8627F', '#FFFFFF']], nut: [[cartonGeo, '#E9DCC0', '#2E9B57', '#FFFFFF'], [cartonGeo, '#2E9B57', '#F3EAD2', '#F3EAD2']],
    condensed: [[tinGeo, '#FFFFFF', '#5A4FB0', '#D6D1F5'], [tinGeo, '#5A4FB0', '#FFFFFF', '#FFFFFF']], powder: [[tinGeo, '#F2C230', '#FFFFFF', '#FFFFFF'], [tinGeo, '#FFFFFF', '#D9A514', '#F7E6B0']],
    cheese: [[wedgeGeo, '#F6C64A', '#FFFFFF', '#E0902A'], [smallGeo, '#FFE08A', '#D97B1E', '#FFFFFF']], juice: [[bottleGeo, '#FF9A3D', '#FFFFFF', '#FFE2C2'], [cartonGeo, '#F2682E', '#FFFFFF', '#8CC63F']],
    icecream: [[tubGeo, '#FFFFFF', '#E8829B', '#FFE1E8'], [tubGeo, '#FFF3C9', '#7A4A2E', '#F2C230']],
    other: [[smallGeo, '#C9D1E3', '#FFFFFF', '#E6EAF4'], [smallGeo, '#DCE2EF', '#B9C3DA', '#FFFFFF']],
  }).map(([k, v]) => [k, v.map(([geo, ...c]) => ({ geo, m: new THREE.MeshStandardMaterial({ map: art(...c), roughness: 0.42, envMapIntensity: ENV }) }))]));
  for (const l of Object.values(GOODS)) for (const { m } of l) { m.emissive.set('#FFFFFF'); m.emissiveMap = m.map; } light.on((n) => { for (const l of Object.values(GOODS)) for (const { m } of l) m.emissiveIntensity = 0.05 + n.win * 0.3; });
  let shelfGroups = [];
  function setPlan(plan) {                         // (re)builds the shelves with the goods the plan gives them
    for (const g of shelfGroups) { scn.remove(g); g.traverse((o) => { if (o.isInstancedMesh) o.dispose(); else o.geometry?.dispose(); }); }
    shelfGroups = scene.shelves.map((s, si) => buildShelf(s, si, plan?.shelves[s.id] || { up: [{ cat: 'other' }] }));
  }
  const instance = (g, spots) => { const M = new THREE.Matrix4(); for (const [{ geo, m }, at] of spots) { const I = new THREE.InstancedMesh(geo, m, at.length); I.castShadow = I.receiveShadow = true; at.forEach(([x, y, z, a], i) => I.setMatrixAt(i, M.makeRotationY(a).setPosition(x, y, z))); g.add(I); } };
  const catAt = (list, x, w) => list[Math.max(0, Math.min(list.length - 1, Math.floor((x / w + 0.5) * list.length)))].cat, keep = (spots, good, at) => { if (!spots.has(good)) spots.set(good, []); spots.get(good).push(at); };
  /** A tall unit against a wall, goods seen through its open front: a cooler, or an oak cabinet for what needs no cooling. One that
   *  turns its back to the viewer (the near wall) is lower and has no back panel, so the goods and the aisle stay in sight. */
  function buildWallUnit(s, si, faces) {
    const o = shelfFrame(s.polygon), g = new THREE.Group(), side = Object.keys(faces)[0], front = side === 'up' ? -1 : 1, list = faces[side], cool = s.kind === 'fridge', away = front < 0 && Math.abs(o.a) < 0.8, H = away ? 1.12 : 1.5;
    const body = cool ? mat('#F4F7FC', { roughness: 0.35 }) : oak, inner = cool ? mat('#DCEBFA', { roughness: 0.3 }) : mat('#F3E6CC'), head = cool ? red : navy, spots = new Map(), n = Math.floor((o.w - 0.16) / 0.125);
    g.position.set(o.x, 0, -o.y); g.rotation.y = o.a; const put = (m, x, y, z) => { m.position.set(x, y, z * front); g.add(m); return m; };
    put(box(o.w, 0.24, o.d, body), 0, 0.12, 0); if (!away) put(box(o.w, H, 0.06, inner), 0, H / 2, -o.d / 2 + 0.03); put(box(o.w, away ? 0.07 : 0.16, o.d * 0.55, head), 0, H, -o.d * 0.22); put(box(o.w + 0.004, 0.09, 0.02, head), 0, 0.06, o.d / 2);
    const bays = Math.max(1, Math.round(o.w / 1.4)); for (let i = 0; i <= bays; i++) put(box(0.05, H, o.d * (i % bays ? 0.5 : 0.9), body), (i / bays - 0.5) * (o.w - 0.05), H / 2, i % bays ? -o.d * 0.25 : -o.d * 0.05);
    [[0.3, 0.9], [0.62, 0.72], [0.92, 0.6], [1.2, 0.5]].slice(0, away ? 3 : 4).forEach(([y, k], j) => {
      const D = o.d * k, z0 = -o.d / 2 + D, rows = D > 0.3 ? 2 : 1; put(box(o.w - 0.1, 0.025, D, inner), 0, y, -o.d / 2 + D / 2); const l = new THREE.Mesh(new THREE.BoxGeometry(o.w - 0.12, 0.014, 0.014), led); put(l, 0, y + (away && j === 2 ? 0.16 : 0.23), z0 - 0.02);
      for (let i = 0; i < n; i++) for (let q = 0; q < rows; q++) { const x = -o.w / 2 + 0.14 + i * 0.125, good = GOODS[catAt(list, x, o.w)][(j + (i >> 2)) % 2]; if ((i * 5 + j * 3 + si + q) % 19) keep(spots, good, [x, y + 0.1, (z0 - 0.07 - q * 0.13) * front, front > 0 ? 0 : Math.PI]); }
    });
    list.forEach((c, i) => { const l = o.w / list.length; put(box(l - 0.05, 0.05, 0.02, mat(CATS[c.cat].color)), -o.w / 2 + (i + 0.5) * l, 0.27, o.d / 2 + 0.005); });
    instance(g, spots); scn.add(g); return g;
  }
  /** Ice cream chests lying in the middle of the floor, end to end: open from both sides, tubs seen through sliding glass lids. */
  function buildFreezer(s, si, faces) {
    const o = shelfFrame(s.polygon), g = new THREE.Group(), put = (m, x, y, z) => { m.position.set(x, y, z); g.add(m); return m; }, n = Math.max(1, Math.round(o.w / 1.4)), W = o.w / n, H = 0.74, white = mat('#F7FAFF', { roughness: 0.3 }), blue = mat('#1F5BDB', { roughness: 0.35 }), frost = mat('#DDF0FB', { roughness: 0.6 }), dark = mat('#22283A'), spots = new Map(), sides = Object.keys(faces);
    const pane = new THREE.MeshStandardMaterial({ color: '#D6EEFF', transparent: true, opacity: 0.22, roughness: 0.05, envMapIntensity: 1, depthWrite: false });
    g.position.set(o.x, 0, -o.y); g.rotation.y = o.a;
    for (let k = 0; k < n; k++) {
      const X = (k - (n - 1) / 2) * W, w = W - 0.03, d = o.d; put(box(w - 0.08, 0.1, d - 0.1, dark), X, 0.05, 0); const b = put(box(w, H - 0.08, d, patches, 0.05), X, 0.08 + (H - 0.08) / 2, 0); if (k % 2) b.rotation.y = Math.PI;
      put(box(w - 0.12, 0.012, d - 0.12, frost), X, H + 0.004, 0);                       // the frosted inside, just under the tubs
      for (const q of [-1, 1]) { put(box(w + 0.01, 0.14, 0.06, blue, 0.02), X, H + 0.06, q * (d / 2 - 0.03)); put(box(0.06, 0.14, d, blue, 0.02), X + q * (w / 2 - 0.03), H + 0.06, 0); }
      for (const q of [-1, 1]) { const x = X + q * (w / 4 - 0.02), y = H + (q > 0 ? 0.135 : 0.15), lid = put(new THREE.Mesh(new THREE.BoxGeometry(w / 2 - 0.02, 0.008, d - 0.1), pane), x, y, 0); lid.renderOrder = 2; for (const e of [-1, 1]) { put(box(0.025, 0.022, d - 0.08, white, 0.006), x + e * (w / 4 - 0.02), y, 0); put(box(w / 2 - 0.02, 0.022, 0.025, white, 0.006), x, y, e * (d / 2 - 0.06)); } put(box(0.03, 0.03, 0.2, dark, 0.008), x - q * (w / 4 - 0.08), y + 0.02, 0); }
      for (const f of [-1 / 6, 1 / 6]) put(box(0.012, 0.09, d - 0.12, white, 0.004), X + f * w, H + 0.05, 0);
      const nx = Math.floor((w - 0.16) / 0.13), nz = Math.floor((d - 0.14) / 0.13);
      for (let i = 0; i < nx; i++) for (let j = 0; j < nz; j++) { const x = X + (i - (nx - 1) / 2) * 0.13, z = (j - (nz - 1) / 2) * 0.13, list = faces[z > 0 ? 'down' : 'up'] || faces[sides[0]]; if ((i * 5 + j * 3 + si + k) % 13) keep(spots, GOODS[catAt(list, x, o.w)][(Math.floor((i / nx) * 3) + k + (j * 2 >= nz ? 1 : 0)) % 2], [x, H + 0.055, z, 0]); }
    }
    for (const q of [-1, 1]) { if (!inside(o.x + q * (o.d / 2 + 0.35) * Math.sin(o.a), o.y - q * (o.d / 2 + 0.35) * Math.cos(o.a))) continue; const m = put(new THREE.Mesh(new THREE.PlaneGeometry(o.w + 0.5, 0.8).rotateX(-Math.PI / 2), washM), 0, 0.016, q * (o.d / 2 + 0.38)); if (q < 0) m.rotation.y = Math.PI; m.renderOrder = 0.8; }
    instance(g, spots); scn.add(g); return g;
  }
  function buildShelf(s, si, faces) {
    if (s.kind === 'fridge' || s.kind === 'wall') return buildWallUnit(s, si, faces);
    if (s.kind === 'freezer') return buildFreezer(s, si, faces);
    const o = shelfFrame(s.polygon), g = new THREE.Group(); g.position.set(o.x, 0, -o.y); g.rotation.y = o.a;
    // three oak steps, each narrower, so the goods on every board can be seen from above (shelf heights are not measured)
    const steps = o.d < 0.55 ? [[1, 0.3], [0.52, 0.62]] : [[1, 0.3], [0.68, 0.62], [0.34, 0.94]], n = Math.floor((o.w - 0.12) / 0.125), spots = new Map(), only = Object.keys(faces).length < 2 ? Object.keys(faces)[0] : null;
    steps.forEach(([f, y], j) => {
      const D = o.d * f, b = box(o.w, 0.045, D, oak); b.position.y = y; g.add(b);
      const kick = box(o.w - 0.05, y - 0.02, Math.max(0.05, D - 0.07), mat(j ? '#F3E6CC' : C.oakDark)); kick.position.y = (y - 0.02) / 2; g.add(kick);
      const one = D < 0.24;                        // too narrow for goods on both sides
      for (const side of [-1, 1]) {
        const strip = new THREE.Mesh(new THREE.BoxGeometry(o.w - 0.06, 0.016, 0.012), led); strip.position.set(0, y - 0.03, side * D / 2); g.add(strip);
        if (one && side < 0) continue;
        const list = faces[only || (side > 0 ? 'down' : 'up')], put = (x, z, cat, v) => { const good = GOODS[cat][v]; if (!spots.has(good)) spots.set(good, []); spots.get(good).push([x, y + 0.125, z, side > 0 ? 0 : Math.PI]); };
        for (let i = 0; i < n; i++) {
          const x = -o.w / 2 + 0.12 + i * 0.125, at = (l) => l[Math.min(l.length - 1, Math.floor((x / o.w + 0.5) * l.length))].cat;
          if ((i * 5 + j * 3 + si) % 23) put(x, one ? 0 : side * (D / 2 - 0.06), at(one && !only && i % 2 ? faces.up : list), (j + (i >> 2)) % 2);
        }
        list.forEach((c, i) => {                   // a rail in the section's colour along the board
          const l = o.w / list.length, rail = new THREE.Mesh(new THREE.BoxGeometry(l - 0.05, 0.035, 0.012), mat(CATS[c.cat].color)); rail.position.set(-o.w / 2 + (i + 0.5) * l, y + 0.008, side * (D / 2 + 0.004)); g.add(rail);
        });
      }
    });
    for (const q of [-1, 1]) { const c = Math.cos(o.a), n = Math.sin(o.a), u = q * (o.d / 2 + 0.35); if (!inside(o.x + u * n, o.y - u * c)) continue; const w = new THREE.Mesh(new THREE.PlaneGeometry(o.w + 0.5, 0.8).rotateX(-Math.PI / 2), washM); w.position.set(0, 0.016, q * (o.d / 2 + 0.38)); if (q < 0) w.rotation.y = Math.PI; w.renderOrder = 0.8; g.add(w); }
    const M = new THREE.Matrix4();
    for (const [{ geo, m }, at] of spots) {
      const I = new THREE.InstancedMesh(geo, m, at.length); I.castShadow = I.receiveShadow = true;
      at.forEach(([x, y, z, r], i) => I.setMatrixAt(i, M.makeRotationY(r).setPosition(x, y, z))); g.add(I);
    }
    // stepped blue ends, and the board on two posts that stands over the display bins in the photos (left blank)
    const side = new THREE.Shape(); side.moveTo(-o.d / 2 - 0.01, 0);
    for (const [f, y] of steps) { side.lineTo((-o.d * f) / 2 - 0.01, y + 0.05); const k = steps[steps.findIndex((q) => q[1] === y) + 1]; side.lineTo(k ? (-o.d * k[0]) / 2 - 0.01 : 0, y + 0.05); }
    for (const [f, y] of steps.slice().reverse()) { side.lineTo((o.d * f) / 2 + 0.01, y + 0.05); const i = steps.findIndex((q) => q[1] === y); side.lineTo((o.d * f) / 2 + 0.01, i ? steps[i - 1][1] + 0.05 : 0); }
    for (const x of [-1, 1]) { const e = new THREE.Mesh(new THREE.ExtrudeGeometry(side, { depth: 0.035, bevelEnabled: false }), navy); e.rotation.y = Math.PI / 2; e.position.x = x * (o.w / 2) + (x > 0 ? -0.01 : -0.025); e.castShadow = true; g.add(e); }
    const hy = steps[steps.length - 1][1] + 0.44, board = box(o.w * 0.62, 0.17, 0.04, navy, 0.02); board.position.y = hy; g.add(board);
    const glow = new THREE.Mesh(new THREE.BoxGeometry(o.w * 0.6, 0.012, 0.05), led); glow.position.y = hy - 0.09; g.add(glow);
    for (const x of [-0.24, 0.24]) { const post = box(0.03, 0.42, 0.03, navy, 0.005); post.position.set(o.w * x, hy - 0.24, 0); g.add(post); }
    scn.add(g); return g;
  }
  setPlan(null);
  /* ---------- things measured around the shelves (surroundings.js): { kind, x, y, w, d, a }, front to local -y ---------- */
  function buildFixtures(list) {
    const all = new THREE.Group(); scn.add(all);
    const cream = mat('#F7F1E2', { roughness: 0.6 });
    for (const f of list) {
      const g = new THREE.Group(), put = (o, x, y, z) => { o.position.set(x, y, z); g.add(o); return o; }; g.position.set(f.x, 0, -f.y); g.rotation.y = f.a; all.add(g);
      const { w, d } = f;
      if (f.kind === 'counter' && f.tills) {         // blue tiles, a lit niche with goods, two screens
        const tile = [mat('#2B62C9', { roughness: 0.3 }), mat('#1F50B4', { roughness: 0.3 }), mat('#3A74D8', { roughness: 0.3 })], n = Math.round(w / 0.1), z = d / 2 - 0.02;
        put(box(w, 0.86, d - 0.08, mat('#1B469F')), 0, 0.43, 0); put(box(w + 0.05, 0.05, d + 0.03, mat('#2B62C9', { roughness: 0.3 })), 0, 0.885, 0);
        for (let i = 0; i < n; i++) for (let j = 0; j < 4; j++) { const x = (i - (n - 1) / 2) * w / n; if (Math.abs(x) < w * 0.34 && (j === 1 || j === 2)) continue; put(box(w / n - 0.012, 0.195, 0.02, tile[(i * 7 + j * 3) % 3], 0.004), x, 0.11 + j * 0.21, z); }
        put(box(w * 0.68, 0.4, 0.01, cream), 0, 0.425, z - 0.005); put(box(w * 0.68, 0.015, 0.03, led), 0, 0.615, z); put(box(w * 0.68, 0.02, 0.06, oak), 0, 0.42, z + 0.01);
        for (let i = 0; i < 9; i++) for (const y of [0.29, 0.49]) put(box(0.07, 0.11, 0.05, mat(['#F2C230', '#FFFFFF', '#2E9B57'][Math.floor(i / 3)])), (i - 4) * w * 0.07, y, z + 0.02);
        for (let i = 0; i < f.tills; i++) { const x = ((i + 0.5) / f.tills - 0.5) * w * 0.9, s = put(box(0.34, 0.25, 0.025, mat('#22283A', { roughness: 0.3 })), x, 1.1, -0.06); s.rotation.x = 0.2; put(box(0.05, 0.14, 0.05, mat('#22283A')), x, 0.96, -0.06); put(box(0.12, 0.05, 0.14, mat('#D7DDEA')), x + 0.27, 0.93, 0.1); }
      } else if (f.kind === 'bar') {                 // tasting bar: oak front, a blank light sign, jugs and cups
        put(box(w, 0.86, d - 0.06, oak), 0, 0.43, 0); put(box(w + 0.08, 0.06, d + 0.04, mat('#E9CFA0', { roughness: 0.5 })), 0, 0.89, 0); put(box(w * 0.5, 0.2, 0.03, cream, 0.04), 0, 0.55, d / 2 - 0.02); put(box(w * 0.34, 0.05, 0.035, mat('#27B7B0'), 0.02), 0, 0.55, d / 2 - 0.018);
        for (let i = 0; i < 9; i++) { const c = put(new THREE.Mesh(new THREE.CylinderGeometry(0.034, 0.027, 0.075, 14), cream), -w * 0.1 + (i % 5) * 0.11, 0.955, i > 4 ? 0.17 : 0.06); c.castShadow = true; }
        for (let i = 0; i < 6; i++) put(box(0.075, 0.17, 0.065, mat(i < 3 ? '#F2C230' : '#2A9BE0')), w * 0.28 + (i % 3) * 0.1, 1.0, i < 3 ? 0.12 : 0); for (const i of [0, 1]) { const c = put(new THREE.Mesh(new THREE.CylinderGeometry(0.055, 0.075, 0.2, 18), mat(i ? '#C9D0DE' : '#22283A', { roughness: 0.3 })), -w * 0.4 + i * 0.2, 1.01, -0.04); c.castShadow = true; }
      } else if (f.kind === 'kids') {                // low table with paper and pencils, bright stools, a play mat
        const mat2 = new THREE.Mesh(new THREE.PlaneGeometry(w + 1.5, d + 1.1).rotateX(-Math.PI / 2), new THREE.MeshStandardMaterial({ color: '#BFE3D0', roughness: 0.95 })); mat2.receiveShadow = true; put(mat2, 0, 0.011, 0);
        put(box(w, 0.05, d, mat('#1F6BE0', { roughness: 0.4 }), 0.04), 0, 0.44, 0); for (const x of [-1, 1]) for (const z of [-1, 1]) put(box(0.05, 0.42, 0.05, mat('#F4F7FC')), x * (w / 2 - 0.07), 0.21, z * (d / 2 - 0.07));
        put(box(0.22, 0.006, 0.16, cream), -0.22, 0.47, 0.06); put(box(0.22, 0.006, 0.16, cream), 0.24, 0.47, -0.04); ['#E2604F', '#2E9B57', '#F0B23C'].forEach((c, i) => { const p = put(box(0.1, 0.012, 0.012, mat(c)), 0.02 + i * 0.03, 0.472, 0.08 - i * 0.05); p.rotation.y = i; });
        [['#E2604F', -0.35, -1], ['#F0B23C', 0.3, -1], ['#2E9B57', -0.35, 1]].forEach(([c, x, s]) => { const o = put(new THREE.Mesh(new THREE.CylinderGeometry(0.13, 0.15, 0.27, 24), mat(c)), x * w, 0.135, s * (d / 2 + 0.2)); o.castShadow = true; });
      } else if (f.kind === 'books') {
        put(box(w, 1.0, 0.03, oak), 0, 0.5, -d / 2 + 0.015); for (const x of [-1, 1]) put(box(0.035, 1.0, d, oak), x * (w / 2 - 0.018), 0.5, 0); for (const y of [0.04, 0.36, 0.68, 0.99]) put(box(w, 0.03, d, oak), 0, y, 0);
        const col = ['#E2604F', '#2A9BE0', '#F0B23C', '#2E9B57', '#F7F1E2', '#7D5BC0'], n = Math.floor((w - 0.12) / 0.055); for (const [j, y] of [0.06, 0.38, 0.7].entries()) for (let i = 0; i < n; i++) if ((i * 3 + j * 5) % 11 > 1) { const h = 0.17 + ((i * 7 + j) % 4) * 0.02; put(box(0.042, h, d * 0.6, mat(col[(i + j * 2) % 6]), 0.004), -w / 2 + 0.09 + i * 0.055, y + h / 2, 0); }
      } else if (f.kind === 'divider') {             // back wall of the coolers towards the sitting area
        put(box(w, 1.62, d, oak), 0, 0.81, 0); const n = Math.floor(w / 0.12); for (let i = 0; i < n; i++) put(box(0.05, 1.56, 0.03, mat('#E9CFA0')), (i - (n - 1) / 2) * w / n, 0.8, d / 2);
      } else if (f.kind === 'barrier') {             // posts and a belt beside the queue
        const steel = mat('#3A3F4E', { roughness: 0.3, metalness: 0.4 }), n = Math.max(2, Math.round(w / 1.1) + 1); for (let i = 0; i < n; i++) { const x = (i / (n - 1) - 0.5) * (w - 0.06); for (const [r, h, y] of [[0.022, 0.86, 0.43], [0.12, 0.025, 0.014], [0.034, 0.05, 0.86]]) { const o = put(new THREE.Mesh(new THREE.CylinderGeometry(r, r, h, 20), steel), x, y, 0); o.castShadow = true; } } put(box(w - 0.06, 0.055, 0.012, mat('#2A9BE0'), 0.003), 0, 0.8, 0);
      } else if (f.kind === 'counter') {
        put(box(w, 0.82, d - 0.06, oak), 0, 0.41, 0); put(box(w + 0.06, 0.05, d + 0.02, mat('#E9CFA0', { roughness: 0.5 })), 0, 0.845, 0); put(box(w + 0.07, 0.052, 0.05, navy), 0, 0.846, d / 2 - 0.02); put(box(w, 0.12, 0.02, navy), 0, 0.7, d / 2 - 0.02);
        const s = put(box(0.34, 0.24, 0.025, mat('#22283A', { roughness: 0.3 })), -w * 0.22, 1.05, 0); s.rotation.x = 0.25; put(box(0.05, 0.14, 0.05, cream), -w * 0.22, 0.93, 0); put(box(0.2, 0.06, 0.16, mat('#D7DDEA')), w * 0.08, 0.9, 0);
      } else if (f.kind === 'table') {
        const top = put(new THREE.Mesh(new THREE.CylinderGeometry(w / 2, w / 2, 0.05, 40), oak), 0, 0.5, 0), leg = put(new THREE.Mesh(new THREE.CylinderGeometry(w * 0.3, w * 0.36, 0.48, 32), navy), 0, 0.24, 0); top.castShadow = leg.castShadow = top.receiveShadow = true;
      } else if (f.kind === 'desk') {                // a plain table
        put(box(w, 0.05, d, oak), 0, 0.72, 0); put(box(w - 0.1, 0.04, d - 0.1, oak), 0, 0.24, 0); for (const x of [-1, 1]) for (const z of [-1, 1]) put(box(0.05, 0.7, 0.05, navy, 0.01), x * (w / 2 - 0.05), 0.35, z * (d / 2 - 0.05));
      } else if (f.kind === 'pickup') {              // parcels waiting for the people who ordered online
        for (const y of [0.1, 0.55, 1.0]) { put(box(w, 0.04, d, oak), 0, y, 0); for (let i = 0; i < 4; i++) if ((i + y * 10) % 5 > 0.6) put(box(0.26, 0.24, 0.24, mat(i % 2 ? '#C89B66' : '#F7F1E2')), (i - 1.5) * w / 4.2, y + 0.14, 0); }
        for (const x of [-1, 1]) put(box(0.04, 1.3, d, navy, 0.01), x * w / 2, 0.65, 0);
      } else if (f.kind === 'gifts') {               // round table: soft toys and mugs
        const top = put(new THREE.Mesh(new THREE.CylinderGeometry(w / 2, w / 2, 0.05, 36), oak), 0, 0.72, 0), leg = put(new THREE.Mesh(new THREE.CylinderGeometry(w * 0.16, w * 0.3, 0.7, 24), navy), 0, 0.35, 0); top.castShadow = leg.castShadow = true;
        for (let i = 0; i < 7; i++) { const c = put(new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.028, 0.08, 14), cream), Math.cos(i * 0.9) * w * 0.32, 0.785, Math.sin(i * 0.9) * w * 0.32); c.castShadow = true; } for (let i = 0; i < 5; i++) { const a = i * 1.257 + 0.4, r = i ? w * 0.17 : 0, y = i ? 0.8 : 0.86, fur = mat(i % 2 ? '#A9713F' : '#C08A55', { roughness: 0.95 }), S = (q, x, h, z) => { const o = put(new THREE.Mesh(new THREE.SphereGeometry(q, 18, 14), fur), Math.cos(a) * r + x, y + h, Math.sin(a) * r + z); o.castShadow = true; }; S(0.062, 0, 0, 0); S(0.05, 0, 0.09, 0); S(0.018, -0.038, 0.13, 0); S(0.018, 0.038, 0.13, 0); }
      } else if (f.kind === 'baskets') {
        const m = mat('#2A5FE0', { roughness: 0.5 }), rim = mat('#F4F6FA'); for (let h = 0; h < 6; h++) { put(box(w - h * 0.008, 0.06, d - h * 0.008, h % 2 ? m : rim, 0.02), 0, 0.05 + h * 0.065, 0); } put(box(w - 0.08, 0.02, d - 0.08, mat('#17337F')), 0, 0.42, 0);
      } else if (f.kind === 'trolley') {             // flat trolley with cartons for restocking
        put(box(w, 0.05, d, mat('#8E9AB8')), 0, 0.17, 0); for (const x of [-1, 1]) for (const z of [-1, 1]) put(box(0.08, 0.12, 0.05, mat('#22283A'), 0.02), x * w * 0.38, 0.07, z * d * 0.36); put(box(0.03, 0.75, d, navy, 0.01), -w / 2, 0.55, 0);
        for (const [x, y, z] of [[-0.12, 0.33, -0.1], [0.2, 0.33, 0.06], [0.02, 0.6, 0]]) put(box(0.3, 0.26, 0.26, mat('#C89B66')), x, y, z);
      } else if (f.kind === 'crates') {
        const m = mat('#2A5FE0', { roughness: 0.5 }), rim = mat('#F4F6FA'), n = Math.max(1, Math.round(w / 0.45)), D = Math.max(1, Math.round(d / 0.4));
        for (let i = 0; i < n; i++) for (let j = 0; j < D; j++) for (let h = 0; h < (j ? 2 : 3); h++) { const x = (i - (n - 1) / 2) * 0.46, z = ((D - 1) / 2 - j) * -0.4; put(box(0.43, 0.25, 0.36, m, 0.03), x, 0.14 + h * 0.27, z); put(box(0.445, 0.035, 0.375, rim, 0.015), x, 0.2 + h * 0.27, z); }
      } else if (f.kind === 'rail') {                // aprons on a rail
        const steel = mat('#C9D0DE', { roughness: 0.3, metalness: 0.5 }); for (const x of [-1, 1]) { put(box(0.03, 1.2, 0.03, steel, 0.01), x * (w / 2 - 0.03), 0.62, 0); put(box(0.03, 0.03, d, steel, 0.01), x * (w / 2 - 0.03), 0.05, 0); } put(box(w, 0.03, 0.03, steel, 0.01), 0, 1.22, 0);
        for (let i = 0; i < 7; i++) put(box(0.035, 0.62, 0.34, mat(i % 3 ? '#2A5FE0' : '#F7F1E2'), 0.012), (i - 3) * (w - 0.3) / 7, 0.88, 0);
      } else if (f.kind === 'cart') {                // one cart per 0.95 m, nested when parked in a row
        const wire = new THREE.LineBasicMaterial({ color: '#0A2BB8' }), mesh = new THREE.MeshStandardMaterial({ color: '#2A5FE0', transparent: true, opacity: 0.45, roughness: 0.4 }), n = w > 1.3 ? 2 : 1, l = n > 1 ? w - 0.45 : w;
        for (let i = 0; i < n; i++) {
          const x = (n > 1 ? (i - 0.5) * 0.45 : 0), b = put(new THREE.Mesh(new THREE.BoxGeometry(l * 0.86, 0.36, d * 0.9), mesh), x, 0.68, 0); b.add(new THREE.LineSegments(new THREE.EdgesGeometry(b.geometry), wire)); b.castShadow = true;
          put(box(l * 0.8, 0.03, d * 0.7, mat('#8E9AB8')), x, 0.22, 0); put(box(0.03, 0.03, d, navy, 0.01), x - l / 2 + 0.02, 0.98, 0); for (const p of [-1, 1]) for (const z of [-1, 1]) put(box(0.07, 0.1, 0.04, mat('#22283A'), 0.02), x + p * l * 0.36, 0.05, z * d * 0.33);
        }
      }
    }
    return all;
  }
  bake(buildFixtures(scene.fixtures || []));
  for (const z of scene.zone_x || []) {            // something is there, nobody knows what: a see-through block
    const m = new THREE.Mesh(new THREE.ExtrudeGeometry(outline(z.polygon), { depth: 0.5, bevelEnabled: false }), new THREE.MeshStandardMaterial({ color: '#9FB2DE', transparent: true, opacity: 0.5, roughness: 0.3 }));
    m.add(new THREE.LineSegments(new THREE.EdgesGeometry(m.geometry), new THREE.LineBasicMaterial({ color: '#3E5FC4' })));
    m.rotation.x = -Math.PI / 2; m.castShadow = true; scn.add(m);
  }
  const at = (o, [x, y], h = 0) => { o.position.set(x, h, -y); scn.add(o); return o; };
  const pallet = new THREE.Group(), carton = mat('#C89B66'), blue = mat('#1E54D8');
  const deck = box(0.8, 0.1, 0.6, mat('#9C7748')); deck.position.y = 0.05; pallet.add(deck);
  for (const [x, y, z] of [[-0.2, 0.24, -0.13], [0.2, 0.24, -0.13], [-0.2, 0.24, 0.15], [0.2, 0.24, 0.15], [-0.2, 0.51, -0.13], [0.18, 0.51, 0.12]]) {
    const b = box(0.36, 0.26, 0.26, carton); b.position.set(x, y, z); pallet.add(b);
    const t = box(0.365, 0.262, 0.05, blue, 0.004); t.position.set(x, y, z); pallet.add(t);
  }
  if (!scene.storage) at(pallet, scene.stock);

  /* ---------- people ---------- */
  const people = new Map(); let view = 'top';
  // a small nose on the ring points where the person faces: the figure itself may turn a little towards the viewer
  const nosed = (g, r) => mergeGeometries([g.toNonIndexed(), new THREE.ShapeGeometry(new THREE.Shape([[-0.085, -r + 0.012], [0, -r - 0.1], [0.085, -r + 0.012]].map(([x, y]) => new THREE.Vector2(x, y)))).toNonIndexed()]);
  const BIG = 1.08, ringGeo = nosed(new THREE.RingGeometry(0.255, 0.29, 56), 0.29), discGeo = nosed(new THREE.CircleGeometry(0.29, 48), 0.29);   // recorded: ring, simulated: disc
  // as in Vinamilk's own store photos: blue polo with white trim and dark trousers; at the tasting bar a cream shirt and a light apron on blue straps
  const uniform = (a, i) => { const k = (Number(String(a.id).replace(/\D/g, '')) || i) % 3; return { name: a.id, pants: '#23262F', shoes: '#2B2E38', hair: '#2B2024', style: ['bun', 'crop', 'ponytail'][k], ...(a.job === 'tasting' ? { shirt: '#EADCC2', apron: '#FFFDF4', strap: '#1F4FD8' } : { shirt: '#1F4FD8', outfit: 'polo', collar: '#FFFFFF' }) }; };
  function add(a, i) {
    const staff = a.role === 'staff';
    const own = a.source === 'track' ? looks[a.id] : null;            // dressed as in the video; one skin tone for all, nobody's is read off
    const P = makePerson(own ? { name: a.id, ...own } : staff
      ? uniform(a, i)
      : { name: a.id, shirt: SHIRTS[i % SHIRTS.length], hair: HAIRS[i % HAIRS.length], pants: ['#3C4358', '#5574AE', '#7A6A58', '#33343F'][i % 4], style: ['bob', 'plain', 'long', 'spiky', 'bun', 'crop'][i % 6], outfit: ['shirt', 'polo', 'dress', 'hoodie', 'shirt', 'polo'][i % 6], acc: ['tote', 'glasses', 'tote', '', 'glasses', ''][i % 6] }), { root } = P;
    const ring = new THREE.Mesh(a.source === 'track' ? ringGeo : discGeo, new THREE.MeshBasicMaterial({ color: staff ? '#2C62F0' : '#F09A2A', toneMapped: false, transparent: true, opacity: a.source === 'track' ? 0.95 : 0.55, depthWrite: false }));
    ring.rotation.x = -Math.PI / 2; ring.position.y = 0.02; ring.renderOrder = 1.5;
    const crate = new THREE.Group(), c = box(0.36, 0.26, 0.28, carton), t = box(0.365, 0.262, 0.06, blue, 0.004); crate.add(c, t);
    crate.position.set(0, 0.16, 0.3); crate.visible = false; P.spine.add(crate);
    const milk = box(0.08, 0.15, 0.07, blue); const cap = box(0.083, 0.045, 0.073, mat('#F4F6FA')); cap.position.y = 0.02; milk.add(cap); milk.position.set(0, -0.045, 0.045); milk.visible = false; P.armR.hand.add(milk);
    const basket = new THREE.Group(), bm = mat('#1F4FD8', { roughness: 0.5 }), bh = new THREE.Mesh(new THREE.TorusGeometry(0.09, 0.008, 6, 20, Math.PI), mat('#22283A')); basket.add(box(0.27, 0.13, 0.19, bm, 0.03), bh); bh.position.y = 0.06; basket.position.set(0, -0.12, 0.02); basket.visible = false; P.armL.hand.add(basket);
    let chair = null; if (own?.sit || (a.source === 'track' && scene.fixtures?.some((f) => f.seats))) { const ch = chair = new THREE.Group(), at = (o, y, z) => { o.position.set(0, y, z); ch.add(o); }; if (scene.staged) { const s = new THREE.Mesh(new THREE.CylinderGeometry(0.13, 0.15, 0.2, 24), a.child ? mat('#7D5BC0') : oak); s.castShadow = true; at(s, 0.1, 0); } else { at(box(0.33, 0.045, 0.3, seatM), 0.19, 0.01); at(box(0.31, 0.3, 0.04, seatM, 0.04), 0.42, -0.16); at(box(0.04, 0.17, 0.04, seatM), 0.1, 0); for (const q of [0, 1]) { const f = box(0.34, 0.03, 0.05, seatM); f.rotation.y = Math.PI / 4 + (q * Math.PI) / 2; at(f, 0.03, 0); } } root.add(ch); }
    root.rotation.y = Math.atan2(Math.cos(a.heading), -Math.sin(a.heading));
    const stand = new THREE.Group(), lean = new THREE.Group(); lean.add(root); stand.add(lean, ring, P.shadow); root.scale.setScalar(BIG * (a.child ? 0.72 : 1)); scn.add(stand);
    const p = { stand, lean, root, P, crate, milk, basket, yaw: root.rotation.y, ph: i * 1.7, role: a.role, ring, sit: !!own?.sit, chair }; people.set(a.id, p); return p;
  }
  function drop(id) { const p = people.get(id); if (!p) return; scn.remove(p.stand); p.P.dispose(); people.delete(id); }
  function animOf(a) {
    if (a.pose) return a.speed > 0.3 ? 'walk' : { globe: 'talk', console: 'counter' }[a.pose] || a.pose;                   // recorded people: what the episode at this moment suggests
    if (a.speed > 0.18) return 'walk';
    if (a.state === 'restock') return 'board';
    if (a.say) return 'talk';
    if (a.state === 'browse') return 'think';
    return 'idle';
  }
  const seatM = mat('#22242C', { roughness: 0.6 });
  let order = 0, chosen = null, now = 0;
  function sync(actors, dt) {
    now += dt;
    for (const id of people.keys()) if (!actors.has(id) || people.get(id).role !== actors.get(id).role) drop(id);
    for (const a of actors.values()) {
      const p = people.get(a.id) || add(a, order++);
      p.stand.visible = a.visible; if (!a.visible) continue;
      const seated = p.sit || (a.now?.state === 'table' && a.speed < 0.35); if (p.chair) p.chair.visible = seated; const anim = seated && animOf(a) === 'walk' ? 'idle' : animOf(a); if (anim === 'walk') p.ph += (dt * Math.max(0.35, a.speed) * 7.6) / BIG;                 // steps as long as the ground covered: feet do not slide
      const to = a.faceTo ?? a.heading, yaw = Math.atan2(Math.cos(to), -Math.sin(to)), d = Math.atan2(Math.sin(yaw - p.yaw), Math.cos(yaw - p.yaw));
      p.yaw = Math.atan2(Math.sin(p.yaw + d * Math.min(1, dt * 7)), Math.cos(p.yaw + d * Math.min(1, dt * 7))); p.ring.rotation.z = p.yaw;
      const show = view === 'top' ? Math.max(-TURN, Math.min(TURN, p.yaw)) : p.yaw; p.shown = view === 'top' && p.shown !== undefined ? p.shown + (show - p.shown) * Math.min(1, dt * 9) : show; p.root.rotation.y = p.shown;
      applyPose(p.P, poseOf(p.P, anim, p.ph, { t: now, v: a.speed, sit: seated, carry: a.carry }), dt); face(p.P, now, anim === 'talk' && !!a.say);
      p.stand.position.set(a.x, 0, -a.y);
      const on = chosen === a.id, dim = chosen && !on; p.ring.scale.setScalar(on ? 1.45 + 0.12 * Math.sin(performance.now() / 260) : 1); p.ring.material.opacity = dim ? 0.35 : a.source === 'track' ? 0.95 : 0.55; p.ring.material.color.set(on ? '#0213B0' : a.role === 'staff' ? '#2C62F0' : '#F09A2A');
      p.lean.rotation.x = view === 'top' ? -LEAN : 0; p.lean.position.z = view === 'top' ? 0.12 : 0;
      p.crate.visible = a.carry === 'box'; p.milk.visible = a.carry === 'product'; p.basket.visible = a.carry === 'basket';
    }
  }

  /* ---------- the band joining two people who stand together: on the floor, under their feet ---------- */
  const tieM = [0.24, 0.08].map((opacity) => new THREE.MeshBasicMaterial({ color: '#0E8F7E', transparent: true, opacity, depthWrite: false, toneMapped: false })), ties = [], CAP = 14, TIE_R = 0.36;
  const tieIdx = Array.from({ length: 2 * CAP }, (_, i) => [0, i + 1, i + 2]).flat();
  function setTies(list) {                         // [[ax, ay, bx, by, dim]]
    while (ties.length < list.length) { const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(new Float32Array((2 * CAP + 2) * 3), 3)); g.setIndex(tieIdx); const m = new THREE.Mesh(g, tieM[0]); m.frustumCulled = false; m.position.y = 0.014; m.renderOrder = 1; scn.add(m); ties.push(m); }
    ties.forEach((m, k) => {
      m.visible = k < list.length; if (!m.visible) return; const [ax, ay, bx, by, dim] = list[k], a = Math.atan2(by - ay, bx - ax), P = m.geometry.attributes.position; m.material = tieM[dim ? 1 : 0];
      for (let i = 0; i < 2 * CAP + 2; i++) { const far = i > CAP, u = a + Math.PI / 2 + (Math.PI * (far ? i - 1 : i)) / CAP; P.setXYZ(i, (far ? bx : ax) + Math.cos(u) * TIE_R, 0, -((far ? by : ay) + Math.sin(u) * TIE_R)); }
      P.needsUpdate = true;
    });
  }

  /* ---------- camera ---------- */
  const cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 320), ctl = new OrbitControls(cam, renderer.domElement);
  ctl.enableDamping = true; ctl.zoomToCursor = true; ctl.screenSpacePanning = true; ctl.minZoom = 0.6; ctl.maxZoom = 5;
  ctl.mouseButtons = { LEFT: THREE.MOUSE.PAN, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.ROTATE };
  ctl.touches = { ONE: THREE.TOUCH.PAN, TWO: THREE.TOUCH.DOLLY_PAN };
  
  let tight = false;                               // tight: frame the shop itself, the made-up stock room may run off the edge
  const wx = B.map((p) => p[0]), wl = Math.min(...wx), wr = Math.max(...wx), midX = () => (tight ? (wl + wr) / 2 : cx);
  function fit() {
    const w = stage.clientWidth || 1, h = stage.clientHeight || 1, tilt = view !== 'top', U = tight ? wr - wl + 0.7 : W + 1, k = Math.max((tilt ? H + 2.6 : H + 1.5) / 2, (tilt ? U + 1.5 : U) / 2 / (w / h));
    renderer.setSize(w, h, false); cam.left = -k * w / h; cam.right = k * w / h; cam.top = k; cam.bottom = -k; cam.updateProjectionMatrix();
  }
  function setView(v) {
    view = v; const tz = cz + (v === 'top' ? -0.35 : 0.1); ctl.target.set(midX(), 0, tz); cam.zoom = 1;
    ctl.minPolarAngle = v === 'top' ? 0 : 0.4; ctl.maxPolarAngle = v === 'top' ? 0 : 1.2; ctl.enableRotate = v !== 'top';
    if (v === 'top') cam.position.set(midX(), 120, tz + 0.0001); else cam.position.set(midX() + 45, 85, tz + 85);
    fit(); ctl.update();
  }
  new ResizeObserver(fit).observe(stage); setView('top');

  /* ---------- the neighbourhood around the store: illustration only ---------- */
  let street = null, clock = 0;
  function setStreet(on) {
    if (on && !street) street = createStreet(scn, light, { x0, x1, z0: -y1, z1: -y0, doorX: scene.entry[0] });
    street?.setVisible(on); deco.visible = !on; light.reach(on ? 21 : 8.5);
    ctl.minZoom = on ? 0.14 : 0.6; if (cam.zoom < ctl.minZoom) { cam.zoom = ctl.minZoom; cam.updateProjectionMatrix(); }
  }
  const setCoverage = (on) => { coverage.visible = on; };
  let over = null;                                 // a picture laid on the floor (heat, paths): canvas, [x0, y0, x1, y1]
  function setOverlay(canvas, b) {
    if (over) { over.geometry.dispose(); over.material.map.dispose(); over.material.dispose(); scn.remove(over); over = null; }
    if (!canvas) return;
    const map = new THREE.CanvasTexture(canvas); map.colorSpace = THREE.SRGBColorSpace; map.generateMipmaps = false; map.minFilter = THREE.LinearFilter;
    over = new THREE.Mesh(new THREE.PlaneGeometry(b[2] - b[0], b[3] - b[1]).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({ map, transparent: true, depthWrite: false, toneMapped: false, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -4 }));
    over.position.set((b[0] + b[2]) / 2, 0.02, -(b[1] + b[3]) / 2); over.renderOrder = 3; scn.add(over);
  }
  /** Moves the view so (x, y) sits in the middle, a little per call (k = 1: at once). */
  function lookAt(x, y, k = 1, z = null) {
    const dx = (x - ctl.target.x) * k, dz = (-y - ctl.target.z) * k; ctl.target.x += dx; ctl.target.z += dz; cam.position.x += dx; cam.position.z += dz;
    if (z) { cam.zoom += (z - cam.zoom) * k; cam.updateProjectionMatrix(); }
  }
  function zoomBy(f) { zoomTo(Math.max(ctl.minZoom, Math.min(ctl.maxZoom, cam.zoom * f))); }
  function zoomTo(z) { cam.zoom = z; cam.updateProjectionMatrix(); ctl.update(); }
  const v3 = new THREE.Vector3();
  return {
    setPlan, setTies, setMood: light.set, get mood() { return light.mood; }, renderer, get tall() { return TALL * BIG; }, setCoverage, setOverlay, setFloor, sync, setView, setStreet, zoomTo, zoomBy, lookAt, people, choose(id) { chosen = id; }, setTight(on) { tight = on; setView(view); }, get zoom() { return cam.zoom; }, onDrag(f) { ctl.addEventListener('start', f); },
    get calls() { return renderer.info.render.calls; },
    get far() { return cam.zoom < 0.55; },
    project(x, y, h = 0) { v3.set(x, h, -y).project(cam); return [(v3.x + 1) / 2 * stage.clientWidth, (1 - v3.y) / 2 * stage.clientHeight]; },
    /** The shelf under a pointer position, or null. */
    pick(px, py) {
      const r = renderer.domElement.getBoundingClientRect(), ray = new THREE.Raycaster(); ray.setFromCamera(new THREE.Vector2(((px - r.left) / r.width) * 2 - 1, 1 - ((py - r.top) / r.height) * 2), cam);
      const hit = ray.intersectObjects(shelfGroups, true)[0]; let o = hit?.object; while (o && !shelfGroups.includes(o)) o = o.parent; return o ? scene.shelves[shelfGroups.indexOf(o)].id : null;
    },
    clear() { for (const id of [...people.keys()]) drop(id); order = 0; },
    render(dt) {
      if (fading.size) { for (const [i, a] of fading) { const n = Math.max(0, a - dt * 1.4); cells[i * 4] = n * 255; if (n) fading.set(i, n); else fading.delete(i); } cellTex.needsUpdate = true; }
      clock += dt; light.update(dt); street?.update(dt, clock); ctl.update(); renderer.render(scn, cam);
    },
  };
}
