// The strip under the picture and the map: one lane per recorded person, the whole recording at a glance, and the playhead.
import { icon } from './icons.js';
import { PLACES } from './insights.js';
import { EPISODES } from './social.js';
import { BAD } from './service.js';

const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
export const mmss = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}`;
export const chip = (id, look, cls = '') => { const c = el('span', `chip ${cls}`, id); if (look) c.style.setProperty('--shirt', look.shirt); return c; };

export function createTimeline({ host, end, looks, staged, tip, seek, select, name }) {
  const pct = (t) => `${(100 * t) / end}%`, lanes = new Map(); let head, hoverLine, eps = [], people = [];
  const tell = (e, text) => { tip.textContent = text; tip.hidden = false; const w = tip.offsetWidth; tip.style.left = `${Math.max(6, Math.min(innerWidth - w - 6, e.clientX - w / 2))}px`; tip.style.top = `${e.clientY - tip.offsetHeight - 14}px`; };
  function draw(list, episodes, isStaff) {
    eps = episodes; people = list; lanes.clear(); const grid = el('div', 'tl-grid'), axis = el('div', 'tl-row tl-axis'), ax = el('div', 'tl-track');
    axis.append(el('span', 'tl-gut', staged ? 'Người diễn' : 'Người trong video'), ax); const every = end > 400 ? 60 : 30;
    for (let t = 0; t < end - every * 0.4; t += every) { const m = el('span', 'tl-tick', mmss(t)); m.style.left = pct(t); ax.append(m); } grid.append(axis);
    for (const p of list) {
      const row = el('div', 'tl-row'), who = el('button', 'tl-gut tl-who'), tr = el('div', 'tl-track'), state = el('small', '', '');
      const txt = el('span', 'tl-name'); txt.append(el('b', '', isStaff(p.id) && !/^NV/.test(p.id) ? `NV thật ${p.id}` : name(p.id)), state); who.append(chip(p.id.replace(/^(NV|K)/, ''), looks?.[p.id], isStaff(p.id) ? 'staff' : ''), txt); who.onclick = () => select(p.id); row.dataset.id = p.id;
      for (const b of p.bands) { if (b.place === 'other') { const i = el('i', 'tl-here'); i.style.left = pct(b.a); i.style.width = pct(b.b - b.a); tr.append(i); } }
      for (const b of p.bands) if (b.place !== 'other' && b.b - b.a >= 1.5) { const i = el('i', `tl-band p-${b.place}`); i.style.left = pct(b.a); i.style.width = pct(b.b - b.a); tr.append(i); }
      for (const e of eps) if (e.ids.includes(p.id) && (e.ids.length > 1 || e.kind.startsWith('s_'))) { const i = el('i', `tl-meet${e.low ? ' low' : ''}${BAD.has(e.kind.slice(2)) ? ' bad' : ''}`); i.style.left = pct(e.a); i.style.width = pct(e.b - e.a); tr.append(i); }
      row.append(who, tr); grid.append(row); lanes.set(p.id, { row, state, p });
    }
    const layer = el('div', 'tl-layer'); head = el('i', 'tl-head'); hoverLine = el('i', 'tl-hover'); hoverLine.hidden = true; layer.append(hoverLine, head); grid.append(layer); host.replaceChildren(grid);
    const at = (e) => { const r = layer.getBoundingClientRect(); return Math.max(0, Math.min(end, ((e.clientX - r.left) / r.width) * end)); }; let drag = false;
    const over = (e) => { const r = layer.getBoundingClientRect(); return e.clientX >= r.left - 4; };
    grid.onpointerdown = (e) => { if (e.target.closest('.tl-who') || !over(e)) return; drag = true; grid.setPointerCapture(e.pointerId); seek(at(e)); };
    grid.onpointermove = (e) => {
      if (drag) seek(at(e)); if (!over(e)) { tip.hidden = hoverLine.hidden = true; return; } const t = at(e), id = document.elementFromPoint(e.clientX, e.clientY)?.closest('.tl-row')?.dataset.id; hoverLine.hidden = false; hoverLine.style.left = pct(t);
      const p = id && people.find((x) => x.id === id), b = p?.bands.find((x) => t >= x.a && t < x.b), m = id && eps.find((x) => x.ids.length > 1 && x.ids.includes(id) && t >= x.a && t < x.b);
      tell(e, p ? `${mmss(t)}, ${name(id)}: ${m ? `${EPISODES[m.kind].toLowerCase()} với ${name(m.ids.find((i) => i !== id))}` : b ? PLACES[b.place].toLowerCase() : 'ngoài tầm ghi'}` : mmss(t));
    };
    grid.onpointerup = grid.onpointercancel = () => { drag = false; }; grid.onpointerleave = () => { if (!drag) tip.hidden = hoverLine.hidden = true; };
  }
  let shown = ''; const keep = (ids) => { const k = ids.join(); if (k === shown || !ids.length) return; shown = k; const l = lanes.get(ids[ids.length - 1]); if (l && host.scrollHeight > host.clientHeight) host.scrollTo({ top: l.row.offsetTop - host.clientHeight + l.row.offsetHeight + 8, behavior: 'smooth' }); };
  return { draw, follow: keep, move(t) { if (head) head.style.left = pct(Math.min(end, t)); }, state(id, text) { const l = lanes.get(id); if (l && l.state.textContent !== text) l.state.textContent = text; }, choose(id) { for (const [k, l] of lanes) { l.row.classList.toggle('on', k === id); l.row.querySelector('.tl-who').setAttribute('aria-pressed', String(k === id)); } host.classList.toggle('has-on', !!id); } };
}
export const legend = (tables, service) => { const l = el('div', 'tl-legend'); for (const [c, t] of [['p-shelf', PLACES.shelf], ['p-counter', PLACES.counter], ...(tables ? [['p-table', PLACES.table]] : []), ['tl-here', 'Đi lại, chỗ khác'], ['tl-meet', service ? 'Nhân viên và khách' : 'Có người đi hoặc đứng cùng'], ...(service ? [['tl-meet bad', 'Cần chú ý']] : [])]) { const s = el('span'); s.append(el('i', c), t); l.append(s); } return l; };
export { icon };
