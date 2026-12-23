// Day, sunset and night: sun, sky, the room's reflections, the shop's own lamps and every small glow, blended when the mood changes.
import * as THREE from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

export const MOODS = { day: 'Ban ngày', dusk: 'Hoàng hôn', night: 'Buổi tối' };
// sun: where it stands from the middle of the shop (three's axes; the viewer looks from +z and a little +x), so faces are lit and shadows fall away
const M = {
  day: { sun: [6.5, 12, 7.5], sunC: '#FFE2B4', sunI: 3.05, sky: '#D6E6FF', ground: '#E8C594', hemi: 0.62, lamp: 0, glow: 0.1, win: 0, exp: 0.86, edge: '#FFFFFF' },
  dusk: { sun: [10.5, 6.2, 5.2], sunC: '#FF9E5C', sunI: 2.9, sky: '#C9B4E6', ground: '#F0AE86', hemi: 0.8, lamp: 1.6, glow: 0.55, win: 0.55, exp: 0.95, edge: '#FFF3E4' },
  night: { sun: [-5, 12, 7], sunC: '#8FA8FF', sunI: 0.55, sky: '#5364B8', ground: '#4A3550', hemi: 0.75, lamp: 5.2, glow: 1, win: 1.25, exp: 1.02, edge: '#F4EBDD' },
};
const NUM = ['sunI', 'hemi', 'lamp', 'glow', 'win', 'exp'], COL = ['sunC', 'sky', 'ground', 'edge'];

/** A room of soft panels to reflect: warm and low at sunset, dark with a warm ceiling at night. */
function room(pm, wall, panels) {
  const s = new THREE.Scene(); s.add(new THREE.Mesh(new THREE.BoxGeometry(12, 12, 12), new THREE.MeshBasicMaterial({ color: new THREE.Color(...wall), side: THREE.BackSide })));
  for (const [w, h, at, c] of panels) { const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ color: new THREE.Color(...c), side: THREE.DoubleSide })); m.position.set(...at); m.lookAt(0, 0, 0); s.add(m); }
  return pm.fromScene(s, 0.04).texture;
}
export function createLight(scn, renderer, [cx, cz], lampSpots) {
  const pm = new THREE.PMREMGenerator(renderer), env = {
    day: pm.fromScene(new RoomEnvironment(renderer), 0.04).texture,
    dusk: room(pm, [0.62, 0.46, 0.5], [[6, 3, [5.5, 1, 3], [5, 2.4, 1]], [7, 7, [0, 5.8, 0], [1.1, 0.95, 1.3]], [5, 3, [-5.5, 1, 0], [0.7, 0.6, 1.1]]]),
    night: room(pm, [0.09, 0.1, 0.2], [[5, 5, [0, 5.8, 0], [2.6, 1.8, 1]], [5, 3, [0, 2, -5.8], [0.3, 0.4, 0.9]], [4, 2, [5.6, 2, 2], [1.4, 0.9, 0.5]]]),
  }; pm.dispose();
  const hemi = new THREE.HemisphereLight(), sun = new THREE.DirectionalLight(); scn.add(hemi, sun, sun.target); sun.target.position.set(cx, 0, cz); sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048); sun.shadow.normalBias = 0.025; sun.shadow.bias = -0.0003; sun.shadow.radius = 6;
  const lamps = lampSpots.map(([x, y, z]) => { const l = new THREE.PointLight('#FFC98A', 0, 7.5, 1.5); l.position.set(x, y, z); scn.add(l); return l; });
  const glows = [], windows = [], listeners = [];     // glows: { m, k }: opacity k x glow. windows: materials whose emissiveIntensity follows
  const now = { sun: new THREE.Vector3() }; let mood = 'day', left = 0, R = 8.5, hemiK = 1;
  const copy = (k) => { const a = M[k]; now.sun.set(...a.sun); for (const n of NUM) now[n] = a[n]; for (const c of COL) now[c] = new THREE.Color(a[c]); };
  function lay() {
    sun.position.set(cx + now.sun.x * R / 8.5, now.sun.y * R / 8.5, cz + now.sun.z * R / 8.5); sun.color.copy(now.sunC); sun.intensity = now.sunI; hemi.color.copy(now.sky); hemi.groundColor.copy(now.ground); hemi.intensity = now.hemi * hemiK;
    for (const l of lamps) l.intensity = now.lamp; for (const g of glows) g.m.opacity = g.k * now.glow; for (const m of windows) m.emissiveIntensity = now.win; renderer.toneMappingExposure = now.exp; for (const f of listeners) f(now);
  }
  const t = new THREE.Vector3(), c = new THREE.Color();
  copy('day'); scn.environment = env.day;
  return {
    glow(m, k = 1) { glows.push({ m, k }); m.opacity = k * now.glow; return m; }, window(m) { windows.push(m); m.emissiveIntensity = now.win; return m; }, on(f) { listeners.push(f); f(now); },
    get mood() { return mood; },
    /** Half the width of the area with shadows (the shop, or the whole block). */
    reach(r) { R = r; Object.assign(sun.shadow.camera, { left: -r, right: r, top: r, bottom: -r, near: 0.5, far: r * 5 }); sun.shadow.camera.updateProjectionMatrix(); lay(); },
    set(k, quick) { mood = k; scn.environment = env[k]; if (quick) { copy(k); left = 0; lay(); } else left = 0.9; },
    update(dt) { if (left <= 0) return; const q = Math.min(1, dt / left), a = M[mood]; left -= dt; now.sun.lerp(t.set(...a.sun), q); for (const n of NUM) now[n] += (a[n] - now[n]) * q; for (const k of COL) now[k].lerp(c.set(a[k]), q); lay(); },
  };
}
