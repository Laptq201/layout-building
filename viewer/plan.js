// What each shelf sells. A shelf has faces ('up' / 'down' as seen on the 2D plan), a face has sections from left to right.
// The cameras measure where a shelf stands, not what is on it: this comes from the shop (or is typed in on the page).
export const CATS = {
  fresh: { name: 'Sữa tươi', color: '#1D4FD7' }, yogurt: { name: 'Sữa chua', color: '#C93F6E' }, drinkyo: { name: 'Sữa chua uống', color: '#A85A00' },
  nut: { name: 'Sữa hạt', color: '#2B7D45' }, condensed: { name: 'Sữa đặc', color: '#5A4FB0' }, powder: { name: 'Sữa bột', color: '#7A6200' },
  icecream: { name: 'Kem', color: '#0B7285' }, cheese: { name: 'Phô mai', color: '#9A5B1E' }, juice: { name: 'Nước trái cây', color: '#B8481A' }, other: { name: 'Chưa rõ', color: '#59638A' },
};
export const UNITS = { fridge: 'Tủ mát', freezer: 'Tủ kem', wall: 'Tủ sát tường' };   // shelves of a known kind; anything else is a 'Kệ'
export const SIDES = { up: 'Mặt trên', down: 'Mặt dưới' };
export const MAX_SECTIONS = 6;

/** The shelf's own axes: centre, long side w (left to right on the plan), depth d, angle a in (-90, 90] degrees. */
export function shelfFrame(poly) {
  const [p, q, r] = poly, l1 = Math.hypot(q[0] - p[0], q[1] - p[1]), l2 = Math.hypot(r[0] - q[0], r[1] - q[1]), [s, e] = l1 >= l2 ? [p, q] : [q, r];
  let a = Math.atan2(e[1] - s[1], e[0] - s[0]); if (a > Math.PI / 2) a -= Math.PI; if (a <= -Math.PI / 2) a += Math.PI;
  return { x: poly.reduce((t, v) => t + v[0], 0) / poly.length, y: poly.reduce((t, v) => t + v[1], 0) / poly.length, w: Math.max(l1, l2), d: Math.min(l1, l2), a };
}
const EMPTY = () => ({ up: [{ cat: 'other', items: [] }] });
/** Any input -> a plan with every shelf of the scene and nothing else; unknown categories become 'other'. */
export function cleanPlan(raw, scene) {
  const out = { schema: 'shelf_plan/1', scene: scene.scene, source: String(raw?.source || '').slice(0, 80), shelves: {} };
  for (const s of scene.shelves) {
    const faces = {}, given = raw?.shelves?.[s.id] || {};
    for (const side of Object.keys(SIDES)) if (Array.isArray(given[side]) && given[side].length) faces[side] = given[side].slice(0, MAX_SECTIONS).map((c) => ({
      cat: Object.hasOwn(CATS, c?.cat) ? c.cat : 'other', items: (Array.isArray(c?.items) ? c.items : []).map((x) => String(x).trim().slice(0, 80)).filter(Boolean).slice(0, 20) }));
    out.shelves[s.id] = Object.keys(faces).length ? faces : EMPTY();
  }
  return out;
}
/** The section in front of somebody standing at (x, y) by this shelf. A shelf with one face is read from both sides. */
export function sectionAt(shelf, faces, x, y) {
  const f = shelfFrame(shelf.polygon), c = Math.cos(f.a), s = Math.sin(f.a), u = (x - f.x) * c + (y - f.y) * s, v = -(x - f.x) * s + (y - f.y) * c;
  const side = faces[v >= 0 ? 'up' : 'down'] ? (v >= 0 ? 'up' : 'down') : Object.keys(faces)[0], list = faces[side];
  const i = Math.max(0, Math.min(list.length - 1, Math.floor((u / f.w + 0.5) * list.length)));
  return { key: `${shelf.id}/${side}/${i}`, side, i, cat: list[i].cat, items: list[i].items };
}
/** Middle of a section, on its own half of the shelf (world metres). */
export function sectionCentre(shelf, faces, side, i) {
  const f = shelfFrame(shelf.polygon), u = ((i + 0.5) / faces[side].length - 0.5) * f.w, v = Object.keys(faces).length < 2 ? 0 : (side === 'up' ? 1 : -1) * f.d * 0.27;
  return [f.x + u * Math.cos(f.a) - v * Math.sin(f.a), f.y + u * Math.sin(f.a) + v * Math.cos(f.a)];
}
