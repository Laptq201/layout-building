// The people of the store view, designed for this page: small figures about 1.2 m tall that read at map size.
// One mesh per joint (vertex colours), a clean outline, a soft contact shadow, and a handful of poses. Metres, facing +z.
import * as THREE from 'three';
import { mergeGeometries, mergeVertices } from 'three/addons/utils/BufferGeometryUtils.js';

const HIP = 0.4, THIGH = 0.19, SHIN = 0.19, SHOULDER = 0.305, ARM = 0.145, R = 0.2, NECK = 0.36, LINE = 0.0115;   // heights above the hip for the shoulder and the neck
const V = (x, y, z) => new THREE.Vector3(x, y, z), mix = (a, b, k) => a + (b - a) * k, step = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };
const shade = (hex, k) => { const c = new THREE.Color(hex); return k > 0 ? c.lerp(new THREE.Color('#FFFFFF'), k) : c.multiplyScalar(1 + k); };

/* ---------- small geometry kit: every part is coloured, moved and merged into its joint ---------- */
function part(geo, colour, { at = [0, 0, 0], rot = [0, 0, 0], size = [1, 1, 1] } = {}) {
  let g = geo.index ? geo.toNonIndexed() : geo; for (const k of Object.keys(g.attributes)) if (k !== 'position' && k !== 'normal') g.deleteAttribute(k);
  g.applyMatrix4(new THREE.Matrix4().compose(V(...at), new THREE.Quaternion().setFromEuler(new THREE.Euler(...rot)), V(...size)));
  const c = new THREE.Color(colour), n = g.attributes.position.count, a = new Float32Array(n * 3); for (let i = 0; i < n; i++) c.toArray(a, i * 3);
  g.setAttribute('color', new THREE.BufferAttribute(a, 3)); return g;
}
const ball = (r, w = 24, h = 18) => new THREE.SphereGeometry(r, w, h), pill = (r, l) => new THREE.CapsuleGeometry(r, l, 6, 18), turn = (pts, n = 32) => new THREE.LatheGeometry(pts.map(([r, y]) => new THREE.Vector2(r, y)), n);
/** A tube along a curve whose thickness follows `radii`, closed at both ends. */
function sweep(points, radii, colour, n = 18, m = 14) {
  const c = new THREE.CatmullRomCurve3(points.map((p) => V(...p))), g = new THREE.TubeGeometry(c, n, 1, m, false), p = g.attributes.position, q = V(0, 0, 0);
  for (let i = 0; i <= n; i++) { const t = i / n, k = t * (radii.length - 1), r = mix(radii[Math.floor(k)], radii[Math.min(radii.length - 1, Math.ceil(k))], k % 1), o = c.getPointAt(t); for (let j = 0; j <= m; j++) { const v = i * (m + 1) + j; q.fromBufferAttribute(p, v).sub(o).multiplyScalar(r).add(o); p.setXYZ(v, q.x, q.y, q.z); } }
  g.computeVertexNormals(); return [part(g, colour), part(ball(radii[0], 14, 10), colour, { at: points[0] }), part(ball(radii[radii.length - 1], 14, 10), colour, { at: points[points.length - 1] })];
}

/* ---------- surfaces ---------- */
/** Matte vinyl: a little of its own colour always glows and the edge catches light, so nobody turns into a dark blob. */
function surface(rough, sheen) {
  const m = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: rough, envMapIntensity: 0.55, stencilWrite: true, stencilRef: 1, stencilZPass: THREE.ReplaceStencilOp });
  m.onBeforeCompile = (s) => { s.fragmentShader = s.fragmentShader.replace('#include <emissivemap_fragment>', `#include <emissivemap_fragment>
    { float e = 1. - clamp(dot(normalize(vNormal), normalize(vViewPosition)), 0., 1.); totalEmissiveRadiance += diffuseColor.rgb * (.05 + pow(e, 3.) * ${sheen.toFixed(2)}); }`); };
  m.customProgramCacheKey = () => `person-${sheen}`; return m;
}
const cloth = surface(0.82, 0.3), hairM = surface(0.46, 0.22), skinM = surface(0.6, 0.26);
const edge = new THREE.MeshBasicMaterial({ color: '#FFFFFF', side: THREE.DoubleSide, toneMapped: false, stencilWrite: true, stencilRef: 1, stencilFunc: THREE.NotEqualStencilFunc });
edge.onBeforeCompile = (s) => { s.vertexShader = s.vertexShader.replace('#include <begin_vertex>', `vec3 transformed = position + normalize(normal) * ${LINE};`); };
export const outline = edge;                      // the light moods tint it
let blob = null; const blobMap = () => { if (blob) return blob; const c = Object.assign(document.createElement('canvas'), { width: 128, height: 128 }), g = c.getContext('2d'), r = g.createRadialGradient(64, 64, 4, 64, 64, 64); r.addColorStop(0, 'rgba(60,40,30,.5)'); r.addColorStop(0.45, 'rgba(60,40,30,.22)'); r.addColorStop(1, 'rgba(60,40,30,0)'); g.fillStyle = r; g.fillRect(0, 0, 128, 128); return (blob = new THREE.CanvasTexture(c)); };

/* ---------- hair: one smooth shell, grown where the hairline allows ---------- */
// front / side / back: how low (sine of the elevation) the hair comes; vol: thickness; low: extra width at the ends
const CUTS = {
  short: { front: 0.5, side: 0.02, back: -0.62, vol: 0.13, sweep: 0.16 }, crop: { front: 0.56, side: 0.2, back: -0.5, vol: 0.09, sweep: 0.05 }, bob: { front: 0.36, side: -0.62, back: -0.8, vol: 0.15, low: 0.2, sweep: 0.1 },
  long: { front: 0.44, side: -0.7, back: -0.95, vol: 0.14, low: 0.14, sweep: 0.2 }, tied: { front: 0.52, side: 0.05, back: -0.5, vol: 0.09, sweep: 0.12 }, spiky: { front: 0.48, side: 0.08, back: -0.55, vol: 0.12, sweep: 0.05 },
};
const STYLE = { plain: 'short', bob: 'bob', ponytail: 'tied', bun: 'tied', spiky: 'spiky', long: 'long', crop: 'crop' };
const skull = (d) => { const k = d.y < 0 ? 1 - 0.1 * d.y * d.y : 1; return V(d.x * R * 1.02 * k, d.y * R * 0.96, d.z * R * 0.97 * (d.z > 0 ? 1 - 0.04 * d.y : 1)); };
function hair(style, colour, flat) {
  const cut = CUTS[STYLE[style] || 'short'], out = []; let g = ball(1, 132, 96); g.deleteAttribute('uv'); g.deleteAttribute('normal'); g = mergeVertices(g, 1e-4); const p = g.attributes.position, d = V(0, 0, 0);
  for (let i = 0; i < p.count; i++) {
    d.fromBufferAttribute(p, i).normalize(); const az = Math.atan2(d.x, d.z), a = Math.abs(az);
    const fringe = cut.front + cut.sweep * Math.sin(az * 1.7 + 0.75) - 0.05 * Math.abs(Math.sin(az * 5.5 + 0.6)), line = mix(mix(fringe, cut.side, step(0.72, 1.12, a)), cut.back, step(1.35, 2.1, a));
    const grown = step(line - 0.05, line + 0.085, d.y), lock = (style === 'spiky' ? 0.03 : 0.011) * Math.sin(az * (style === 'spiky' ? 8 : 12) + d.y * (style === 'spiky' ? 9 : 4)) * (1 - Math.max(0, d.y)), low = (cut.low || 0) * step(0.1, -0.55, d.y);
    const k = mix(0.9, 1 + (flat ? 0.05 : cut.vol * (0.72 + 0.5 * Math.max(0, d.y))) + lock + low, grown); const v = skull(d).multiplyScalar(k); if (grown > 0.5 && d.z < 0) v.z *= 1.04; p.setXYZ(i, v.x, v.y, v.z);
  }
  g.computeVertexNormals(); out.push(part(g, colour));
  if (style === 'ponytail') out.push(...sweep([[0, R * 0.5, -R * 0.95], [0, R * 0.72, -R * 1.42], [0.01, R * 0.1, -R * 1.72], [0.02, -R * 0.75, -R * 1.45]], [0.035, 0.068, 0.062, 0.018], colour), part(new THREE.TorusGeometry(0.036, 0.014, 10, 20), '#E8627F', { at: [0, R * 0.58, -R * 1.08], rot: [0.5, 0, 0] }));
  if (style === 'bun') out.push(part(ball(0.082), colour, { at: [0, R * 1.02, -R * 0.62], size: [1, 0.9, 1] }), part(new THREE.TorusGeometry(0.05, 0.013, 10, 22), '#C9A36A', { at: [0, R * 0.82, -R * 0.5], rot: [1, 0, 0] }));
  if (style === 'spiky') for (const [x, z, a, k] of [[-0.3, 0.72, 0.5, 1], [0.1, 0.78, 0, 1.15], [0.48, 0.6, -0.5, 0.95], [-0.1, 0.3, 0.25, 1.1], [0.32, 0.15, -0.3, 1], [-0.42, 0.1, 0.5, 0.9], [0.05, -0.25, 0, 0.95]]) out.push(part(ball(0.062 * k, 18, 14), colour, { at: [x * R, R * (1.02 - 0.28 * (x * x + z * z * 0.6)), z * R], rot: [0.75, 0, a], size: [0.72, 1.35, 0.72] }));
  if (style === 'long') out.push(...sweep([[0, R * 0.2, -R * 0.72], [0, -R * 0.75, -R * 0.86], [0, -R * 1.7, -R * 0.72], [0, -R * 2.1, -R * 0.66]], [0.14, 0.155, 0.12, 0.05], colour, 20, 22).map((g) => g.scale(1.08, 1, 0.9)));
  return out;
}

/* ---------- one person ---------- */
const SKIN = '#F2BC93', J = () => new THREE.Object3D();
/** cfg: shirt, pants, hair, style, outfit (shirt | hoodie | polo | dress), acc (cap | glasses | tote), apron, skin. */
export function makePerson(cfg = {}) {
  const skin = cfg.skin || SKIN, shirt = cfg.shirt || '#6E8F5A', pants = cfg.pants || '#3C4358', hairC = cfg.hair || '#4A3128', outfit = cfg.outfit || 'shirt', style = cfg.style || 'plain', girl = ['bob', 'ponytail', 'bun', 'long'].includes(style);
  const root = new THREE.Group(), hips = J(), spine = J(), head = J(), eyes = J(), mouth = J(), mine = []; root.add(hips); hips.add(spine); spine.add(head); head.add(eyes, mouth); hips.position.y = HIP; head.position.y = NECK;
  const put = (joint, parts, material, line = true) => {
    const g = mergeGeometries(parts); for (const q of parts) q.dispose(); g.computeBoundingSphere(); const m = new THREE.Mesh(g, material); m.castShadow = m.receiveShadow = true; m.renderOrder = 2; joint.add(m); mine.push(g);
    if (line) { const e = new THREE.Mesh(g, edge); e.renderOrder = 3; joint.add(e); } return m;
  };
  /* body */
  const dark = shade(shirt, -0.22), lite = cfg.collar || shade(shirt, 0.1), T = [], hood = outfit === 'hoodie', dress = outfit === 'dress', SQ = [1, 1, 0.82];
  T.push(part(turn(dress ? [[0, -0.16], [0.185, -0.16], [0.18, -0.14], [0.128, 0.05], [0.118, 0.12], [0.128, 0.22], [0.112, 0.29], [0.06, 0.335], [0, 0.34]] : [[0, -0.035], [0.136, -0.035], [0.143, -0.015], [0.137, 0.05], [0.128, 0.13], [0.13, 0.22], [0.114, 0.285], [0.062, 0.33], [0, 0.337]], 40), shirt, { size: SQ }));
  if (hood) {
    T.push(part(new THREE.TorusGeometry(0.131, 0.0155, 10, 40), dark, { at: [0, -0.02, 0], rot: [Math.PI / 2, 0, 0], size: [1, 0.82, 1] }), part(ball(0.06, 20, 14), dark, { at: [0, 0.055, 0.093], size: [1.15, 0.72, 0.36] }), part(new THREE.TorusGeometry(0.074, 0.036, 12, 28), lite, { at: [0, 0.31, -0.03], rot: [1.25, 0, 0], size: [1.08, 1, 1] }));
    for (const s of [-1, 1]) T.push(part(pill(0.0062, 0.075), '#FFFFFF', { at: [s * 0.03, 0.225, 0.108], rot: [-0.16, 0, s * 0.05] }));
  } else if (!dress) {
    T.push(part(new THREE.TorusGeometry(0.057, 0.0155, 10, 32, 5.35), lite, { at: [0, 0.327, 0.004], rot: [Math.PI / 2 + 0.2, 0, Math.PI / 2 + 0.47], size: [1, 0.95, 1.25] }));
    T.push(part(new THREE.BoxGeometry(0.02, 0.2, 0.008), shade(shirt, 0.1), { at: [0, 0.165, 0.1055], rot: [-0.02, 0, 0] })); for (let i = 0; i < 3; i++) T.push(part(ball(0.0068, 8, 6), dark, { at: [0, 0.1 + i * 0.06, 0.112] }));
    if (outfit === 'polo') T.push(part(new THREE.TorusGeometry(0.139, 0.007, 8, 40), '#FFFFFF', { rot: [Math.PI / 2, 0, 0], size: [1, 0.82, 1] }));
  } else T.push(part(new THREE.TorusGeometry(0.119, 0.011, 8, 36), dark, { at: [0, 0.115, 0], rot: [Math.PI / 2, 0, 0], size: [1, 0.82, 1] }), part(turn([[0.176, -0.155], [0.187, -0.155], [0.184, -0.13], [0.173, -0.13]], 40), lite, { size: SQ }));
  T.push(part(new THREE.CylinderGeometry(0.046, 0.052, 0.07, 18), skin, { at: [0, 0.35, 0] }));
  if (cfg.apron) {                                 // the tasting bar: a light apron on blue straps
    const a = cfg.apron, wrap = (r0, r1, h, y, open) => part(new THREE.CylinderGeometry(r0, r1, h, 28, 1, true, -open / 2, open), a, { at: [0, y, 0], size: SQ });
    const thick = (q) => { const g = q; return g; }; T.push(thick(wrap(0.139, 0.166, 0.2, -0.05, 3.3)), thick(wrap(0.1335, 0.14, 0.17, 0.13, 1.75)), part(new THREE.TorusGeometry(0.139, 0.0085, 8, 40), shade(a, -0.12), { at: [0, 0.047, 0], rot: [Math.PI / 2, 0, 0], size: [1, 0.82, 1] }), part(ball(0.045, 16, 10), shade(a, -0.06), { at: [0, -0.045, 0.118], size: [1.35, 0.8, 0.2] }), part(ball(0.017, 14, 10), '#0213B0', { at: [0.05, 0.17, 0.106], size: [1, 1.25, 0.35] }));
    for (const s of [-1, 1]) T.push(part(pill(0.0085, 0.1), cfg.strap || shade(a, -0.05), { at: [s * 0.066, 0.262, 0.082], rot: [-0.5, 0, s * 0.18] }));
  }
  if (cfg.strap) T.push(part(new THREE.TorusGeometry(0.068, 0.0085, 8, 30), cfg.strap, { at: [0, 0.318, 0], rot: [Math.PI / 2 + 0.2, 0, 0] }), part(new THREE.TorusGeometry(0.142, 0.0075, 8, 40), cfg.strap, { at: [0, 0.047, -0.002], rot: [Math.PI / 2, 0, 0], size: [1, 0.82, 1] }), part(ball(0.02, 12, 8), cfg.strap, { at: [0, 0.047, -0.118], size: [1.7, 0.9, 0.6] }));
  put(spine, T, cloth);
  if (cfg.apron) spine.children[0].material = Object.assign(cloth.clone(), { side: THREE.DoubleSide, onBeforeCompile: cloth.onBeforeCompile, customProgramCacheKey: cloth.customProgramCacheKey });
  /* legs */
  const bare = dress, legs = [-1, 1].map((s) => {
    const hip = J(), knee = J(); hip.position.set(s * 0.066, 0, 0); knee.position.y = -THIGH; hip.add(knee); hips.add(hip); const c = bare ? skin : pants;
    put(hip, [part(pill(bare ? 0.044 : 0.061, THIGH - 0.03), c, { at: [0, -THIGH / 2, 0] }), ...(bare ? [] : [part(ball(0.074, 20, 14), c, { at: [-s * 0.008, -0.012, 0], size: [1, 0.8, 1.05] })])], bare ? skinM : cloth);
    put(knee, [part(pill(bare ? 0.04 : 0.054, SHIN - 0.075), c, { at: [0, -SHIN / 2 + 0.012, 0] }), part(new THREE.CylinderGeometry(bare ? 0.043 : 0.058, bare ? 0.045 : 0.06, 0.026, 20), bare ? '#FFFFFF' : shade(pants, 0.16), { at: [0, -SHIN + 0.05, 0] }),
      part(ball(0.06, 22, 14), cfg.shoes || '#F4F1EA', { at: [0, -SHIN + 0.012, 0.026], size: [0.94, 0.66, 1.42] }), part(new THREE.CylinderGeometry(0.058, 0.06, 0.02, 24), '#FFFFFF', { at: [0, -SHIN - 0.01, 0.026], size: [0.98, 1, 1.46] }), part(ball(0.024, 12, 8), cfg.accent || '#5C7FE0', { at: [0, -SHIN + 0.05, 0.066], size: [1.15, 0.42, 1.2] })], cloth);
    return { hip, knee };
  });
  /* arms: s = -1 is the person's right */
  const long = hood || cfg.sleeves === 'long', arms = [-1, 1].map((s) => {
    const sh = J(), el = J(), hand = J(); sh.position.set(s * 0.125, SHOULDER - 0.03, 0); el.position.y = -ARM; hand.position.y = -ARM + 0.012; sh.add(el); el.add(hand); spine.add(sh);
    put(sh, [part(pill(0.046, ARM - 0.03), long ? shirt : skin, { at: [0, -ARM / 2, 0], size: long ? [1, 1, 1] : [0.8, 1, 0.8] }), ...(long ? [] : [part(turn([[0, -0.09], [0.05, -0.1], [0.059, -0.095], [0.055, 0.004], [0.045, 0.032], [0.026, 0.048], [0, 0.052]], 26), shirt), part(new THREE.TorusGeometry(0.057, 0.006, 8, 22), outfit === 'polo' ? '#FFFFFF' : dark, { at: [0, -0.094, 0], rot: [Math.PI / 2, 0, 0] })])], cloth);
    put(el, [part(pill(long ? 0.042 : 0.035, ARM - 0.055), long ? shirt : skin, { at: [0, -ARM / 2 + 0.018, 0] }), ...(long ? [part(new THREE.CylinderGeometry(0.04, 0.043, 0.026, 18), dark, { at: [0, -ARM + 0.034, 0] })] : []), part(ball(0.041, 18, 14), skin, { at: [0, -ARM - 0.012, 0.004], size: [0.9, 1.08, 1] }), part(ball(0.017, 10, 8), skin, { at: [-s * 0.03, -ARM + 0.004, 0.022], size: [0.9, 1.3, 0.9] })], long ? cloth : skinM);
    return { sh, el, hand, s };
  });
  /* head */
  const H = [], C = 0.93 * R, on = (az, y, k = 1) => { const c = Math.sqrt(1 - y * y); return skull(V(Math.sin(az) * c, y, Math.cos(az) * c)).multiplyScalar(k).add(V(0, C, 0)).toArray(); };
  { let g = ball(1, 48, 36); g.deleteAttribute('uv'); g.deleteAttribute('normal'); g = mergeVertices(g, 1e-4); const p = g.attributes.position, d = V(0, 0, 0); for (let i = 0; i < p.count; i++) { const v = skull(d.fromBufferAttribute(p, i).normalize()); p.setXYZ(i, v.x, v.y, v.z); } g.computeVertexNormals(); H.push(part(g, skin, { at: [0, C, 0] })); }
  for (const s of [-1, 1]) H.push(part(ball(0.04, 16, 12), skin, { at: [s * R * 1.0, C - 0.012, -0.004], size: [0.55, 1, 0.8] }), part(ball(0.024, 12, 10), shade(skin, -0.12), { at: [s * R * 1.085, C - 0.012, 0.004], size: [0.4, 1, 0.8] }), part(ball(0.034, 18, 12), new THREE.Color(skin).lerp(new THREE.Color('#F0697C'), 0.42), { at: on(s * 0.68, -0.33, 0.985), rot: [0, s * 0.68, 0], size: [1.1, 0.7, 0.24] }));
  H.push(part(ball(0.0135, 14, 10), shade(skin, -0.07), { at: on(0, -0.2, 1.03), size: [1.15, 0.85, 0.9] }));
  put(head, H, skinM);
  const E = [], ink = '#2B2230'; for (const s of [-1, 1]) {
    const a = s * 0.4; E.push(part(ball(0.0265, 20, 16), ink, { at: on(a, -0.06, 0.992), rot: [0, a, 0], size: [0.82, 1.28, 0.34] }), part(ball(0.0088, 12, 10), '#FFFFFF', { at: on(a + 0.05, 0.03, 1.034), size: [1, 1, 0.5] }), part(ball(0.0045, 8, 6), '#FFFFFF', { at: on(a - 0.045, -0.13, 1.036), size: [1, 1, 0.5] }));
    if (girl) E.push(part(pill(0.0036, 0.016), ink, { at: on(a + s * 0.12, 0.07, 1.005), rot: [0, a, -s * 0.95] }));
  }
  const eyeM = put(eyes, E.map((g) => g.translate(0, -(C - 0.012), 0)), hairM, false); eyeM.castShadow = false; eyes.position.y = C - 0.012;
  const F = [], brow = shade(hairC, -0.15); for (const s of [-1, 1]) F.push(part(pill(0.0058, 0.034), brow, { at: on(s * 0.41, 0.25, 1.005), rot: [0, s * 0.41, Math.PI / 2 + s * -0.12] }));
  { const m = on(0, -0.42, 1.0); mouth.position.set(m[0], m[1], m[2]); put(mouth, [part(new THREE.TorusGeometry(0.021, 0.0052, 8, 18, 2.2), '#A84A52', { at: [0, 0.014, 0], rot: [0.22, 0, Math.PI + 0.47] })], skinM, false).castShadow = false; }
  const open = J(); open.position.copy(mouth.position); head.add(open); put(open, [part(ball(0.02, 16, 12), '#8E3340', { size: [1, 0.85, 0.4] }), part(ball(0.0125, 12, 8), '#F08C94', { at: [0, -0.007, 0.004], size: [1, 0.55, 0.45] })], skinM, false).castShadow = false; open.visible = false;
  const cap = cfg.acc === 'cap' || cfg.cap; put(head, [...hair(style, hairC, cap).map((g) => g.translate(0, C, 0)), ...F], hairM);
  if (cap) {
    const c = cfg.cap || '#2A2E3E', y = C + 0.082; put(head, [part(new THREE.SphereGeometry(R * 1.115, 40, 20, 0, Math.PI * 2, 0, Math.PI / 2), c, { at: [0, y, -0.006], rot: [-0.13, 0, 0], size: [1, 0.86, 1.03] }), part(new THREE.CylinderGeometry(R * 1.12, R * 1.125, 0.02, 40), shade(c, -0.18), { at: [0, y, -0.006], rot: [-0.13, 0, 0], size: [1, 1, 1.03] }), part(new THREE.CylinderGeometry(0.125, 0.125, 0.013, 36, 1, false, -Math.PI / 2, Math.PI), shade(c, 0.07), { at: [0, y + 0.03, R * 0.98], rot: [0.02, 0, 0], size: [1.14, 1, 0.95] }), part(ball(0.015, 10, 8), shade(c, 0.2), { at: [0, y + R * 0.95, 0.02] }), ...(cfg.apron ? [part(ball(0.03, 14, 10), '#FFFFF1', { at: [0, y + 0.095, R * 0.985], size: [0.85, 1.1, 0.3] })] : [])], cloth);
  }
  if (cfg.acc === 'glasses') put(head, [...[-1, 1].map((s) => part(new THREE.TorusGeometry(0.041, 0.0055, 8, 26), '#3A2C2A', { at: on(s * 0.4, -0.05, 1.05), rot: [0, s * 0.4, 0] })), part(pill(0.0045, 0.03), '#3A2C2A', { at: on(0, -0.03, 1.08), rot: [0, 0, Math.PI / 2] })], hairM, false);
  if (cfg.acc === 'tote') put(spine, [part(new THREE.BoxGeometry(0.034, 0.15, 0.15, 3, 3, 3), '#F3EAD2', { at: [0.185, -0.03, -0.015] }), part(ball(0.03, 14, 10), cfg.accent || '#5C7FE0', { at: [0.203, -0.03, -0.015], size: [0.2, 1, 1] }), part(new THREE.TorusGeometry(0.13, 0.0065, 8, 32), '#D9C49A', { at: [0.1, 0.165, -0.012], rot: [0, 0, 0.42], size: [0.62, 1.22, 1] })], cloth);
  const shadow = new THREE.Mesh(new THREE.PlaneGeometry(0.62, 0.62).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({ map: blobMap(), transparent: true, depthWrite: false, toneMapped: false })); shadow.position.y = 0.012; shadow.renderOrder = 1.2;
  const seed = [...String(cfg.name || shirt)].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7) % 1000;
  return { root, hips, spine, head, eyes, mouth, open, shadow, legL: legs[1], legR: legs[0], armL: arms[1], armR: arms[0], now: null, seed, dispose() { for (const g of mine) g.dispose(); shadow.geometry.dispose(); shadow.material.dispose(); if (cfg.apron) spine.children[0].material.dispose(); } };
}

/* ---------- poses: angles per joint, blended over time ---------- */
const KEYS = ['y', 'lean', 'tilt', 'twist', 'hx', 'hy', 'hz', 'lsx', 'lsz', 'le', 'rsx', 'rsz', 're', 'll', 'lk', 'rl', 'rk'];
/** anim: idle walk think board talk counter; ph: walk phase (radians) or seconds; o: { sit, carry: box | product, v, t } */
export function poseOf(P, anim, ph, o = {}) {
  const t = o.t + P.seed, br = Math.sin(t * 1.9), q = { y: 0, lean: 0, tilt: 0, twist: 0, hx: br * 0.015, hy: Math.sin(t * 0.43) * 0.22, hz: 0, lsx: 0.04 + br * 0.015, lsz: 0.15, le: -0.22, rsx: 0.04 - br * 0.015, rsz: 0.15, re: -0.22, ll: 0, lk: 0, rl: 0, rk: 0, talk: 0 };
  if (anim === 'walk') {
    const s = Math.sin(ph), k = Math.min(1, 0.35 + o.v * 0.7), c = Math.cos(ph); Object.assign(q, { y: -0.012 + Math.abs(c) * 0.028 * k, lean: 0.07 * k, twist: s * 0.1 * k, tilt: s * 0.025, hy: -s * 0.05, hx: -0.03, ll: -s * 0.62 * k, rl: s * 0.62 * k, lk: Math.max(0, c) * 0.85 * k + 0.06, rk: Math.max(0, -c) * 0.85 * k + 0.06, lsx: s * 0.6 * k, rsx: -s * 0.6 * k, le: -0.45, re: -0.45, lsz: 0.13, rsz: 0.13 });
  } else if (anim === 'think') Object.assign(q, { rsx: -1.0, rsz: -0.28, re: -1.95 + Math.sin(t * 1.4) * 0.05, lsx: -0.5, lsz: -0.12, le: -1.35, hx: 0.05 + Math.sin(t * 0.8) * 0.04, hz: 0.12, tilt: 0.025 });
  else if (anim === 'board') Object.assign(q, { rsx: -1.3 + Math.sin(t * 1.7) * 0.16, rsz: 0.06, re: -0.35 + Math.sin(t * 1.7 + 1) * 0.22, lsx: -0.2, le: -0.5, lean: 0.12, hx: 0.12, hy: Math.sin(t * 0.9) * 0.12 });
  else if (anim === 'talk') Object.assign(q, { rsx: -0.55 + Math.sin(t * 3.1) * 0.16, rsz: 0.34, re: -1.35 + Math.sin(t * 4.3) * 0.28, lsx: -0.25, le: -0.7 + Math.sin(t * 2.3) * 0.12, hx: Math.sin(t * 5) * 0.035, hz: Math.sin(t * 1.7) * 0.07, hy: Math.sin(t * 0.9) * 0.08, talk: 1 });
  else if (anim === 'counter') Object.assign(q, { rsx: -0.85 + Math.sin(t * 2.6) * 0.07, lsx: -0.8 + Math.sin(t * 2.6 + 1.5) * 0.07, re: -0.75, le: -0.75, rsz: -0.02, lsz: -0.02, lean: 0.07, hx: 0.14, hy: Math.sin(t * 0.6) * 0.1 });
  if (o.carry === 'box') Object.assign(q, { rsx: -0.75, lsx: -0.75, re: -0.85, le: -0.85, rsz: 0.12, lsz: 0.12, lean: q.lean - 0.05 }); else if (o.carry === 'product' && anim !== 'talk') Object.assign(q, { rsx: -0.6, re: -1.35, rsz: 0.02 });
  if (o.sit) Object.assign(q, { y: -0.15, ll: -1.42, rl: -1.42, lk: 1.3, rk: 1.3, twist: 0, lean: anim === 'idle' ? -0.04 : 0.05 });
  return q;
}
export function applyPose(P, q, dt) {
  const k = P.now ? Math.min(1, dt * 11) : 1, n = P.now || (P.now = {}); for (const i of KEYS) n[i] = n[i] === undefined ? q[i] : mix(n[i], q[i], k);
  P.hips.position.y = HIP + n.y; P.hips.rotation.z = n.tilt; P.spine.rotation.set(n.lean, n.twist, 0); P.head.rotation.set(n.hx - n.lean * 0.6, n.hy - n.twist, n.hz);
  P.armL.sh.rotation.set(n.lsx, 0, n.lsz); P.armR.sh.rotation.set(n.rsx, 0, -n.rsz); P.armL.el.rotation.x = n.le; P.armR.el.rotation.x = n.re; P.legL.hip.rotation.x = n.ll; P.legR.hip.rotation.x = n.rl; P.legL.knee.rotation.x = n.lk; P.legR.knee.rotation.x = n.rk;
}
/** Eyes close now and then, the mouth moves while speaking. */
export function face(P, t, talking) {
  const b = (t + P.seed * 0.37) % 4.1; P.eyes.scale.y = b < 0.13 ? 0.12 : 1; const o = talking && Math.sin(t * 13 + Math.sin(t * 5) * 2) > -0.1; P.open.visible = o; P.mouth.visible = !o; if (o) P.open.scale.y = 0.6 + 0.5 * Math.abs(Math.sin(t * 9));
}
