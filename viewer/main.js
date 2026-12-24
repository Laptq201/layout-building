// Store view: the engine (rules, tracks) drives the world (three.js) and the panels.
import './style.css';
import { createStore, toPolygon } from './engine.js';
import { CATS, cleanPlan, MAX_SECTIONS, sectionCentre, shelfFrame, SIDES, UNITS } from './plan.js';
import { DEFAULT_RULES, DEFAULT_SCRIPTS, personName } from './rules.js';
import { drawCases, serviceEpisodes, serviceFigures, serving } from './service.js';
import { applySurroundings, inStorage, KINDS } from './surroundings.js';
import { bestCam, drawOverlay } from './overlay.js';
import { tableAt, analyse } from './insights.js';
import { episodes, EPISODES } from './social.js';
import { converse, doing } from './talk.js';
import { chip, createTimeline, legend } from './timeline.js';
import { howItWorks } from './about.js';
import { icon, setup as setupIcons } from './icons.js';
import { MOODS } from './light.js';
import { createPanel } from './panel.js';
import { createWorld } from './world.js';

const { clip, motion, service, looks, plan: PLAN0 } = window.STORE, scene = applySurroundings(window.STORE.scene, window.STORE.surroundings), $ = (id) => document.getElementById(id);
document.title = scene.staged ? 'Cửa hàng chuẩn, tình huống mẫu' : `Cửa hàng ${scene.scene.startsWith('store_') ? scene.scene.slice(6) : `mẫu, ${scene.scene.replace('retail_', 'đoạn ')}`}`;
const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
const mmss = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}`;
const END = Math.max(1, ...scene.people.map((p) => p.start + (p.xy.length - 1) * scene.track_dt));
const world = createWorld($('stage'), scene, looks);
let store, mode = 'track', playing = true, speed = 1, rules = structuredClone(DEFAULT_RULES), scripts = loadScripts(), nextSpawn = 0;
setupIcons(); const AI = !/^ground truth/.test(scene.track_source);
const shop = scene.staged ? 'chuẩn' : scene.scene.startsWith('store_') ? scene.scene.slice(6) : '1'; $('title').textContent = `Cửa hàng ${shop}`; $('subtitle').textContent = `${shop === '1' ? `Đoạn ghi ${scene.scene.replace('retail_', '')}, ` : scene.staged ? 'Mô phỏng, không phải bản ghi, ' : 'Bản ghi mẫu dùng tạm, '}${mmss(END)}. ${scene.staged ? 'Người diễn theo kịch bản' : AI ? 'AI nhận người từ camera' : 'Nhãn có sẵn của bộ dữ liệu'}`;

/* ---------- what the shelves sell: the file's plan, or the one typed in on this page ---------- */
const PLAN_KEY = `store-plan-${scene.scene}`;
let plan = loadPlan();
function loadPlan() { try { const p = localStorage.getItem(PLAN_KEY); if (p) return cleanPlan(JSON.parse(p), scene); } catch { /* private window or a broken save */ } return cleanPlan(PLAN0, scene); }
function planChanged(redraw) {
  plan = cleanPlan(plan, scene); try { localStorage.setItem(PLAN_KEY, JSON.stringify(plan)); } catch { /* private window */ }
  panel.stale(); store.setPlan(plan); if (mode === 'track') { seek(store.time); readScene(); } world.setPlan(plan); makeShelfTags(); if (redraw) drawGoods(); else drawStats(true);
}

/* ---------- scripts as text: "NV: ..." / "KH: ..." per line, "[đưa]" = hands the product over ---------- */
function toText(s) { return s.lines.map((l) => `${l.who === 'staff' ? 'NV' : 'KH'}: ${l.action === 'offer' ? '[đưa] ' : ''}${l.text}`).join('\n'); }
function fromText(txt) {
  return txt.split('\n').map((r) => r.match(/^\s*(NV|KH)\s*:\s*(\[đưa\]\s*)?(.+)$/i)).filter(Boolean)
    .map((m) => ({ who: m[1].toUpperCase() === 'NV' ? 'staff' : 'customer', text: m[3].trim(), ...(m[2] ? { action: 'offer' } : {}) }));
}
function loadScripts() {
  const s = structuredClone(DEFAULT_SCRIPTS);
  try { const saved = JSON.parse(localStorage.getItem('store-scripts') || '{}'); for (const x of s) if (saved[x.id]) { const l = fromText(saved[x.id]); if (l.some((r) => r.who === 'staff')) x.lines = l; } } catch { /* private window */ }
  return s;
}

let staffIds = '';
const skip = () => new Set([...store.actors.values()].filter((a) => a.source === 'track' && a.role === 'staff').map((a) => a.id));
const panel = createPanel({ service: service && serviceFigures(service.events), motion, scene, world, host: $('insight'), kpis: $('kpis'), tip: $('tip'), getPlan: () => plan, getRules: () => rules, getSkip: skip, getTime: () => store.time, seek: (t) => seek(t), openShelf: (id) => openShelf(id) });
const timeline = createTimeline({ host: $('timeline'), end: END, looks, tip: $('tip'), seek: (t) => seek(t), select: (id) => select(id), name: personName, staged: scene.staged }); $('tl-key').append(legend((scene.fixtures || []).some((f) => f.seats), !!service));
/* ---------- what people do together, and the words that go with it ---------- */
const till = (scene.fixtures || []).find((f) => f.kind === 'counter'), isStaff = (id) => store.actors.get(id)?.role === 'staff';
let eps = [], lines = [], pairs = [], S = null;
const posAt = (id, t) => { const p = scene.people.find((q) => q.id === id); return p?.xy[Math.round((t - p.start) / scene.track_dt)] || null; };
function readScene() {                             // after anything that changes shelves or roles
  panel.refresh(true); S = panel.sample; eps = service ? serviceEpisodes(service.events, posAt) : episodes(S); lines = scene.staged ? scene.staged.lines : converse(eps, { roleOf: (id) => (isStaff(id) ? 'staff' : 'customer'), reg: till && [till.x, till.y], posAt });
  pairs = eps.filter((e) => e.ids.length > 1 && (e.kind === 'counter' || e.kind === 'walk' || e.b - e.a >= (e.kind === 'seat' ? 60 : 8)));
  timeline.draw(analyse(S).people, eps, isStaff); timeline.choose(sel); if (mode === 'track') drawMoments();
}
/** Status, pose, facing and words of the recorded people, from the episodes at this moment. Their positions are never touched. */
let markCase = null;
function animate() {
  if (markCase) { if (!$('cases').hidden) markCase(store.time); timeline.follow([...store.actors.values()].filter((a) => a.visible && a.role !== 'staff').map((a) => a.id)); }
  for (const a of store.actors.values()) {
    if (a.source !== 'track' || !a.visible) continue; const t = store.time, d = (service && serving(a.id, service.events, t, personName)) || doing(a.id, { v: a.speed }, eps, t); a.now = d; a.faceTo = null; a.carry = scene.staged?.props?.find((q) => q.who === a.id && t >= q.a && t < q.b)?.item || null; a.pose = 'idle'; if (a.speed > 0.35) { a.pose = 'walk'; }
    const l = lines.find((q) => q.who === a.id && t >= q.a && t < q.b), heard = lines.find((q) => q.to === a.id && t >= q.a && t < q.b), mate = l ? l.to : heard ? heard.who : null, m = mate && store.actors.get(mate), look = (x, y) => { a.faceTo = Math.atan2(y - a.y, x - a.x); };
    a.say = l && $('talk').checked ? { text: l.text, until: l.b, demo: true } : null; if (a.speed > 0.35) continue;
    const near = scene.shelves.map((s) => toPolygon(a.x, a.y, s.polygon)).sort((p, q) => p.d - q.d)[0];
    if (scene.staged && d?.state === 'table') { const f = scene.fixtures.filter((q) => q.seats || q.kind === 'kids').sort((p, q) => Math.hypot(p.x - a.x, p.y - a.y) - Math.hypot(q.x - a.x, q.y - a.y))[0]; if (f) { look(f.x, f.y); continue; } }
    if (m?.visible) { look(m.x, m.y); a.pose = l ? 'globe' : 'idle'; }
    else if (d.state === 'counter' && till) { look(...toPolygon(a.x, a.y, till.polygon).at); a.pose = 'console'; }
    else if (d.state === 'table') { const f = tableAt(scene, a.x, a.y); if (f) look(f.x, f.y); }
    else if ((d.state === 'shelf' || a.shelf) && near) { look(...near.at); a.pose = Math.floor(t / 4 + a.id.charCodeAt(0)) % 3 ? 'think' : 'board'; }
    else if (d.with) { const w = store.actors.get(d.with); if (w?.visible) look(w.x, w.y); }
  }
}
function start(m) {
  mode = m; world.clear(); store = createStore(scene, { rules, scripts, plan, seed: 7 }); rules = store.rules;
  store.setTracks(m === 'track'); if (m === 'sim') { store.addStaff(); store.addStaff(); }
  nextSpawn = 0; logSeen = null; world.setFloor(store.nav.state, false);
  $('clip').hidden = !clip || m !== 'track'; if (m !== 'track') $('clip').querySelector('video').pause(); 
  press('mode', m); panel.setMode(m); const real = m === 'track'; for (const id of ['layer', 'timeline', 'seekable', 'prev', 'next', 'split-mode', 'tl-key']) if ($(id)) $(id).hidden = !real; $('simbar').hidden = real; $('k-talk').hidden = !real || !$('talk').checked; if (!real) select(null); layout(); showHeatKey();
  world.setTight(real); if (!real) tab('log'); if (real) readScene(); else { $('log').replaceChildren(); }
}

/* ---------- controls ---------- */
let layer = 'none'; function showHeatKey() { $('k-heat').hidden = layer !== 'heat' || mode !== 'track'; }
const press = (id, v) => $(id).querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', b.dataset.v === String(v)));
const seg = (id, v, fn) => { press(id, v); $(id).onclick = (e) => { const b = e.target.closest('button'); if (b) { press(id, b.dataset.v); fn(b.dataset.v); } }; };
seg('layer', 'none', (v) => panel.setLayer(v)); panel.onLayer = (v) => { layer = v; press('layer', v); showHeatKey(); };
let viewTop = true, split = clip ? 'both' : 'map', cam = 'all', sel = null, follow = true, dragged = false, picture = 'all';
const setView = (v) => { viewTop = v === 'top'; world.setView(v); if ($('street').checked) world.zoomTo(0.36); press('view', v); };
const layout = () => { $('app').dataset.split = mode === 'track' && clip ? split : 'map'; $('app').dataset.mode = mode; };
seg('mode', 'track', (m) => start(m)); seg('view', 'top', setView); seg('speed', 1, (v) => { speed = Number(v); }); seg('split-mode', split, (v) => { split = v; layout(); });
seg('tab', 'insight', (v) => { for (const k of ['cases', 'insight', 'log', 'goods', 'setup']) $(k).hidden = k !== v; if (v === 'goods') drawStats(true); });
const tab = (v) => $('tab').querySelector(`[data-v=${v}]`).click();
$('street').onchange = () => { const on = $('street').checked; world.setStreet(on); world.zoomTo(on ? 0.36 : 1); $('stage').classList.toggle('outside', on); $('k-street').hidden = !on; };
$('talk').onchange = () => { $('k-talk').hidden = !$('talk').checked || mode !== 'track'; }; $('goods-tags').onchange = () => $('labels').classList.toggle('no-goods', !$('goods-tags').checked);
const MOOD = 'store-mood', setMood = (k, quick) => { world.setMood(k, quick); for (const n of Object.keys(MOODS)) $('stage').classList.toggle(n, n === k); $('mood').replaceChildren(icon(k)); $('mood').title = `${MOODS[k]}. Bấm để đổi buổi`; $('mood').setAttribute('aria-label', $('mood').title); };
{ const all = Object.keys(MOODS); let k = 'day'; try { k = localStorage.getItem(MOOD) || k; } catch { /* private window */ } setMood(all.includes(k) ? k : 'day', true); $('mood').onclick = () => { const n = all[(all.indexOf(world.mood) + 1) % all.length]; setMood(n); try { localStorage.setItem(MOOD, n); } catch { /* private window */ } }; }
$('z-in').onclick = () => world.zoomBy(1.3); $('z-out').onclick = () => world.zoomBy(1 / 1.3); $('z-fit').onclick = () => { dragged = true; setView(viewTop ? 'top' : 'tilt'); }; world.onDrag(() => { dragged = true; });
document.addEventListener('pointerdown', (e) => { if (!e.target.closest('#more')) $('more').open = false; });
$('btn-panel').onclick = () => { const off = $('app').classList.toggle('no-panel'); $('btn-panel').setAttribute('aria-pressed', String(!off)); };
{ let on = false; const sp = $('split'), set = (r) => $('work').style.setProperty('--l', `${Math.max(0.25, Math.min(0.72, r)) * 100}%`); sp.onpointerdown = (e) => { on = true; sp.setPointerCapture(e.pointerId); }; sp.onpointerup = () => { on = false; }; sp.onpointermove = (e) => { if (on) { const r = $('work').getBoundingClientRect(); set((e.clientX - r.left) / r.width); } };
  sp.onkeydown = (e) => { const d = { ArrowLeft: -0.04, ArrowRight: 0.04 }[e.key]; if (d) { e.stopPropagation(); set($('clip').offsetWidth / $('work').offsetWidth + d); } }; }
const toggle = () => { if (mode === 'track' && store.time >= END) seek(0); playing = !playing; }; $('play').onclick = toggle;
function seek(t) { store.seek(Math.max(0, Math.min(END, t))); logSeen = null; world.setFloor(store.nav.state, false); }
const jump = (d) => { const L = pairs.map((e) => e.a), t = store.time, x = d > 0 ? L.find((a) => a > t + 0.5) : [...L].reverse().find((a) => a < t - 2); if (x != null) seek(x); }; $('prev').onclick = () => jump(-1); $('next').onclick = () => jump(1);
addEventListener('keydown', (e) => {
  if (e.target.closest('input, textarea, select, dialog[open]') || e.ctrlKey || e.metaKey || e.altKey) return; const k = e.key;
  if (k === ' ' && !e.target.closest('button, summary')) { e.preventDefault(); toggle(); } else if (k === 'Escape') { if (!$('tour').hidden) endTour(); else select(null); } else if (mode === 'track' && k === 'ArrowLeft') seek(store.time - 5); else if (mode === 'track' && k === 'ArrowRight') seek(store.time + 5); else if (mode === 'track' && scene.people.some((p) => p.id === k)) select(k);
});

/* ---------- one person, everywhere at once: map, video, lane, card ---------- */
function select(id) {
  sel = id && id !== sel ? id : null; dragged = false; follow = true; world.choose(sel); timeline.choose(sel); panel.setOnly(sel); $('app').classList.toggle('has-sel', !!sel); if (!sel) { setCam(cam); setView(viewTop ? 'top' : 'tilt'); } drawWho();
}
let whoBits = null;
function drawWho() {
  const box = $('who'); box.hidden = !sel; whoBits = null; if (!sel) return; const p = analyse(S).people.find((x) => x.id === sel), head = el('div', 'who-head'), t = el('div'), st = el('small'), x = el('button', 'btn square'); x.append(icon('x')); x.setAttribute('aria-label', 'Bỏ chọn'); x.onclick = () => select(null);
  t.append(el('b', '', isStaff(sel) && !scene.staged ? `Nhân viên ${sel}` : personName(sel)), st); head.append(chip(sel.replace(/^(NV|K)/, ''), looks?.[sel], `big ${isStaff(sel) ? 'staff' : ''}`), t, x);
  const nums = el('dl'); for (const [k, v] of [['Có mặt', mmss(p?.seen || 0)], ['Xem kệ', mmss(p?.shelf || 0)], ['Ở quầy', mmss(p?.counter || 0)], ['Đã đi', `${Math.round(p?.m || 0)} m`]]) { const d = el('div'); d.append(el('dd', '', v), el('dt', '', k)); nums.append(d); }
  const act = el('div', 'who-act'), f = el('button', 'btn'), r = el('button', 'btn'); f.append(icon('camera'), el('span', '', 'Bám theo')); f.setAttribute('aria-pressed', String(follow)); f.onclick = () => { follow = !follow; dragged = false; f.setAttribute('aria-pressed', String(follow)); if (!follow) { setCam(cam); setView(viewTop ? 'top' : 'tilt'); } };
  r.append(icon('users'), el('span', '', isStaff(sel) ? 'Đổi lại thành khách' : 'Đánh dấu là nhân viên')); r.onclick = () => { store.setRole(sel, isStaff(sel) ? 'customer' : 'staff'); panel.stale(); readScene(); drawWho(); }; act.append(f, r);
  box.replaceChildren(head, nums, act); whoBits = { st, f };
}

$('add-staff').onclick = () => store.addStaff(); $('add-customer').onclick = () => store.addCustomer();
const video = $('clip').querySelector('video');
if (clip) {
  const raw = atob(clip.src.split(',')[1]), bytes = new Uint8Array(raw.length); for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i); clip.src = '';   // a blob seeks fast, a long data: address does not
  video.src = URL.createObjectURL(new Blob([bytes], { type: 'video/mp4' })); for (const id of ['over-people', 'over-shapes', 'clip-over', 'cams']) $(id).hidden = !clip.cams;
  if (clip.cams) { for (const [v, t] of [['all', 'Cả 4'], ...clip.cams.map((c, i) => [i, c.name.replace('Camera ', '')])]) { const b = el('button', '', t); b.dataset.v = v; if (v !== 'all') b.setAttribute('aria-label', `Camera ${t}`); $('cams').append(b); } seg('cams', 'all', (v) => { cam = v === 'all' ? v : Number(v); if (sel) { follow = false; whoBits?.f.setAttribute('aria-pressed', 'false'); } setCam(cam); }); } }
/** Shows one tile of the four-camera picture, or all. */
function setCam(v) { picture = v; press('cams', v); const n = $('clip').querySelector('.clip-in'); n.style.transform = v === 'all' ? '' : `scale(2) translate(${-(v % 2) * 50}%, ${-Math.floor(v / 2) * 50}%)`; $('cam-name').textContent = v === 'all' || !clip?.cams ? '' : clip.cams[v].name; $('clip').classList.toggle('one', v !== 'all'); }

/** A real-time clip is the clock: the map advances exactly as far as the video did, so both always show the same moment.
 *  Returns the seconds to advance, or null when there is no such clip (or it cannot play) and the page's own clock counts. */
let mute = false, hits = [];                                  // the browser refused to play the video
function videoStep() {
  if (!clip?.cams || mode !== 'track' || mute || video.readyState < 2 || store.time > video.duration - 0.25) return null;
  if (video.playbackRate !== speed) video.playbackRate = speed;
  if (video.seeking) return 0; const d = video.currentTime - store.time;
  if (d < -0.3 || d > 1.5 * speed) { video.currentTime = store.time; return 0; }      // somebody moved the slider
  if (video.paused) video.play().catch((e) => { if (e.name === 'NotAllowedError') mute = true; });
  return Math.max(0, d);
}
/** The rest: a paused page shows the paused picture; a time-lapse (no cams) is stepped to the page's clock. */
function syncVideo() {
  if (!clip || mode !== 'track' || !video.readyState) return;
  if (!clip.cams) { if (!video.seeking) { const t = Math.min(video.duration - 0.01, (store.time / clip.seconds) * (video.duration - 0.25) + 0.05); if (Math.abs(video.currentTime - t) > 0.12) video.currentTime = t; } return; }
  if (playing && !mute && store.time <= video.duration - 0.25) return;
  if (!video.paused) video.pause(); const t = Math.min(video.duration - 0.05, store.time); if (!video.seeking && Math.abs(video.currentTime - t) > 0.1) video.currentTime = t;
}
const outlines = [...scene.shelves.map((s) => ({ polygon: s.polygon, color: '#3D7BFF' })), ...(scene.fixtures || []).filter((f) => f.kind === 'counter').map((f) => ({ polygon: f.polygon, color: '#2FBF71' }))];
/** Drawn for the picture on screen: where the map has everybody at the video's own time, not at the clock's. */
function drawOnVideo() {
  if (!clip?.cams || mode !== 'track' || !video.videoWidth) return; const cv = $('clip-over'), w = Math.round(cv.clientWidth * devicePixelRatio * (picture === 'all' ? 1 : 2)), h = Math.round(cv.clientHeight * devicePixelRatio * (picture === 'all' ? 1 : 2)); if (!w) return; if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
  const on = (id) => $(id).querySelector('input').checked, shot = Math.floor(video.currentTime * 5 + 0.05) / 5, ppl = [];
  if (on('over-people')) for (const p of scene.people) { const q = p.xy[Math.round((shot - p.start) / scene.track_dt)]; if (q) ppl.push({ id: p.id, x: q[0], y: q[1], on: sel === p.id, dim: sel && sel !== p.id, color: sel === p.id ? '#0213B0' : isStaff(p.id) ? '#1D4FD7' : '#C2560A' }); }
  hits = drawOverlay(cv, clip.cams, ppl, on('over-shapes') ? outlines : [], picture === 'all' ? 1 : 2);
}

$('clip').querySelector('.clip-hold').onclick = (e) => {   // a marker in the picture: that person; a tile: that camera
  if (!clip?.cams) return; const cv = $('clip-over'), r = cv.getBoundingClientRect(), k = cv.width / r.width, x = (e.clientX - r.left) * k, y = (e.clientY - r.top) * k, h = hits.map((q) => ({ q, d: Math.hypot(q.x - x, q.y - y) })).sort((a, b) => a.d - b.d)[0];
  if (h && h.d < h.q.r * 2) { select(h.q.id); return; } if (sel) return; cam = picture === 'all' ? Math.floor((2 * x) / cv.width) + 2 * Math.floor((2 * y) / cv.height) : 'all'; setCam(cam);
};
/* ---------- made-up people of the service mode ---------- */
const STATE = { idle: 'Đứng chờ', greet: 'Đang chào khách', approach: 'Đang tới chỗ khách', consult: 'Đang tư vấn', fetch: 'Đi lấy hàng', restock: 'Đang xếp hàng lên kệ', return: 'Về vị trí', enter: 'Vừa vào', walk: 'Đang đi', browse: 'Đang xem kệ', talk: 'Đang được tư vấn', leave: 'Đang ra về' };
const nameOf = (a) => (a.source === 'track' ? (a.role === 'staff' && !scene.staged ? `NV thật ${a.id}` : personName(a.id)) : a.role === 'staff' ? `NV ảo ${a.id.slice(2)}` : `Khách ${a.id.slice(2)}`);
const colorOf = (a) => (a.role === 'staff' ? 'var(--staff)' : 'var(--cust)');
const rows = new Map();
function drawPeople() {
  let shown = 0;
  for (const [id, r] of rows) if (!store.actors.has(id)) { r.root.remove(); rows.delete(id); }
  for (const a of store.actors.values()) {
    if (a.source === 'track') continue; let r = rows.get(a.id);
    if (!r) {
      r = { root: el('div', 'person'), name: el('b'), btn: el('button'), sub: el('small') };
      r.root.append(el('span', 'dot'), r.name, r.btn, r.sub); $('people').append(r.root); rows.set(a.id, r);
      r.btn.onclick = () => { const x = store.actors.get(a.id); if (x.source === 'track') store.setRole(x.id, x.role === 'staff' ? 'customer' : 'staff'); else store.remove(x.id); };
    }
    if (a.visible) shown++;
    r.root.style.setProperty('--c', colorOf(a)); r.name.textContent = nameOf(a);
    if (!r.btn.firstChild) { r.btn.append(icon('x')); r.btn.setAttribute('aria-label', `Bỏ ${nameOf(a)}`); }
    const shelf = a.shelf && a.dwellS >= 1 ? `, ${a.section && a.section.cat !== 'other' ? CATS[a.section.cat].name.toLowerCase() : `kệ ${a.shelf}`} ${Math.floor(a.dwellS)} giây` : '';
    r.sub.textContent = a.visible ? `${STATE[a.state] || a.state}${shelf}${a.carry === 'box' ? ', ôm thùng hàng' : a.carry === 'product' ? ', cầm sản phẩm' : a.carry === 'basket' ? ', cầm giỏ' : ''}` : 'Ngoài tầm ghi';
  }
}

/* ---------- log ---------- */
const HOT = new Set(['consult_start', 'missed', 'observed_contact', 'customer_in']);
let logSeen = null, kind = 'all', cards = [];
const ICON = { counter: 'card', together: 'chat', walk: 'walk', shelf: 'search', till: 'card', seat: 'chat', sit: 'users', s_greet: 'chat', s_not_greeted: 'users', s_consult: 'chat', s_unserved: 'search', s_escort: 'walk', s_fetch: 'walk', s_restock: 'search', s_checkout: 'card', s_till_unattended: 'card', s_queue: 'users' };
/** What happened in the video, moment by moment: a press goes there and picks the first person of the pair. */
function drawMoments() {
  const list = eps.filter((e) => (kind === 'all' ? service || pairs.includes(e) || (e.kind === 'shelf' && e.b - e.a >= 30) : e.kind === kind)), top = el('div', 'chips'), box = el('div', 'mos'); cards = [];
  for (const [k, t] of [['all', 'Nổi bật'], ['counter', 'Ở quầy'], ['together', 'Đứng cạnh nhau'], ['walk', 'Đi cùng'], ['seat', 'Ngồi cùng bàn'], ['shelf', 'Xem kệ'], ...(service ? Object.entries(EPISODES).filter(([k]) => k.startsWith('s_')) : [])].filter(([k]) => k === 'all' || eps.some((e) => e.kind === k))) { const b = el('button', '', t); b.setAttribute('aria-pressed', String(kind === k)); b.onclick = () => { kind = k; drawMoments(); }; top.append(b); }
  for (const e of list) { const b = el('button', 'mo'), w = el('span', 'mo-who'), t = el('span', 'mo-t'); for (const i of e.ids) w.append(chip(i.replace(/^(NV|K)/, ''), looks?.[i], isStaff(i) ? 'staff' : '')); t.append(el('b', '', EPISODES[e.kind]), el('small', '', `${Math.round(e.b - e.a)} giây${e.cat && e.cat !== 'other' ? `, khu ${CATS[e.cat].name.toLowerCase()}` : ''}`)); const i = el('span', `mo-i k-${e.kind}`); i.append(icon(ICON[e.kind])); b.append(el('time', '', mmss(e.a)), i, t, w); b.onclick = () => { seek(e.a + 0.5); if (sel !== e.ids[0]) select(e.ids[0]); playing = true; }; box.append(b); cards.push([e, b]); }
  if (!list.length) box.append(el('p', 'note', 'Không có lần nào.')); $('log').replaceChildren(top, el('p', 'note', service ? 'Bộ nhận tương tác suy ra từ vị trí và vai trò. Đứng cạnh nhau chưa chắc là đang nói chuyện.' : 'Suy ra từ vị trí người trong video. Đứng cạnh nhau chưa chắc là đang nói chuyện.'), box);
}
function drawLog() {
  if (mode === 'track') { for (const [e, b] of cards) b.classList.toggle('on', store.time >= e.a && store.time < e.b); return; }
  const E = store.events, last = E[E.length - 1] || 'none'; if (last === logSeen) return;
  const from = logSeen && logSeen !== 'none' ? E.indexOf(logSeen) + 1 : 0; logSeen = last;
  if (!from) $('log').replaceChildren(...(E.length ? [] : [el('p', 'note', 'Chưa có hoạt động. Nhật ký ghi lại mỗi khi một luật chạy.')]));
  else $('log').querySelector('.note')?.remove();
  for (const e of E.slice(from)) { const d = el('div', `ev ${e.type === 'line' ? 'line' : HOT.has(e.type) ? 'hot' : ''}`); d.append(el('time', '', mmss(e.t)), el('span', '', e.text)); $('log').prepend(d); }
  while ($('log').children.length > 200) $('log').lastChild.remove();
}

/* ---------- goods pane: every section of every shelf, editable ---------- */
const num = (v) => v.toFixed(1).replace('.', ','), statCells = new Map(); let picked = null;
function drawGoods() {
  statCells.clear(); const host = $('goods'), src = plan.source || 'chưa nhập';
  host.replaceChildren(el('p', 'note', `Nguồn: ${src}. Camera chỉ đo vị trí kệ, chưa đọc được hàng trên kệ. Bấm vào kệ trên bản đồ để tới đúng kệ. Sửa xong được lưu trong trình duyệt này.`));
  for (const s of scene.shelves) {                 // plan is replaced on every change: handlers ask for the live one
    const f = shelfFrame(s.polygon), card = el('section', `shelf${picked === s.id ? ' on' : ''}`), live = () => plan.shelves[s.id], faces = live(); card.id = `shelf-${s.id}`;
    const head = el('div', 'side-head'); head.append(el('h2', '', `${UNITS[s.kind] || 'Kệ'} ${s.id}`), el('span', 'muted', `${num(f.w)} × ${num(f.d)} m`)); card.append(head);
    for (const side of Object.keys(SIDES)) {
      const row = el('div', 'face'); row.append(el('b', '', SIDES[side]));
      const btn = (text, label, off, fn) => { const b = el('button', '', text); b.disabled = off; b.setAttribute('aria-label', `${label}, kệ ${s.id}, ${SIDES[side].toLowerCase()}`); b.onclick = () => { fn(live()); plan.source = 'nhập tay trên trang'; planChanged(true); }; row.append(b); };
      const list = faces[side];
      if (list) btn('Bớt ô', 'Bớt một ô', list.length === 1 && Object.keys(faces).length === 1, (now) => { now[side].pop(); if (!now[side].length) delete now[side]; });
      btn(list ? 'Thêm ô' : 'Có bán ở mặt này', 'Thêm một ô', list?.length >= MAX_SECTIONS, (now) => { (now[side] ||= []).push({ cat: 'other', items: [] }); });
      card.append(row);
      (list || []).forEach((c, i) => {
        const box = el('div', 'sec'), pick = el('select'), items = el('input'), stat = el('small'); box.style.setProperty('--c', CATS[c.cat].color);
        for (const [k, v] of Object.entries(CATS)) { const o = el('option', '', v.name); o.value = k; pick.append(o); }
        pick.value = c.cat; pick.setAttribute('aria-label', `Nhóm hàng ô ${i + 1}`); pick.onchange = () => { live()[side][i].cat = pick.value; plan.source = 'nhập tay trên trang'; box.style.setProperty('--c', CATS[pick.value].color); planChanged(); };
        items.value = c.items.join(', '); items.placeholder = 'Tên sản phẩm, cách nhau bằng dấu phẩy'; items.setAttribute('aria-label', `Sản phẩm ô ${i + 1}`); items.onchange = () => { live()[side][i].items = items.value.split(','); plan.source = 'nhập tay trên trang'; planChanged(); };
        box.append(el('span', 'no', String(i + 1)), pick, items, stat); statCells.set(`${s.id}/${side}/${i}`, stat); card.append(box);
      });
    }
    host.append(card);
  }
  const foot = el('div', 'row-btns'), save = el('button', '', 'Tải bảng hàng (JSON)'), open = el('button', '', 'Nạp bảng hàng'), back = el('button', '', 'Về dữ liệu ban đầu'), file = el('input'); Object.assign(file, { type: 'file', accept: '.json,application/json', hidden: true });
  save.onclick = () => { const a = el('a'); a.href = URL.createObjectURL(new Blob([JSON.stringify(plan, null, 1)], { type: 'application/json' })); a.download = `${scene.scene}_ke_hang.json`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000); };
  open.onclick = () => file.click();
  file.onchange = async () => { try { const p = JSON.parse(await file.files[0].text()); if (!p?.shelves) throw 0; plan = p; planChanged(true); } catch { open.textContent = 'File không đúng định dạng, chọn lại'; } file.value = ''; };
  back.onclick = () => { try { localStorage.removeItem(PLAN_KEY); } catch { /* private window */ } plan = cleanPlan(PLAN0, scene); store.setPlan(plan); panel.stale(); if (mode === 'track') { seek(store.time); readScene(); } world.setPlan(plan); makeShelfTags(); drawGoods(); };
  foot.append(save, open, back, file); host.append(foot); drawStats(true);
}
function drawStats(force) {
  if ($('goods').hidden && !force) return;
  const top = Math.max(1, ...[...store.stats.values()].map((v) => v.s));
  for (const [key, n] of statCells) { const v = store.stats.get(key) || { s: 0, stops: 0 }; n.textContent = `Khách dừng xem ${v.stops} lượt, tổng ${Math.round(v.s)} giây`; n.style.setProperty('--w', `${(100 * v.s) / top}%`); }
}

/* ---------- rules and scripts panes ---------- */
const RULES = [
  ['greet', 'Chào khách mới vào', 'Nhân viên rảnh gần nhất quay sang chào.', [['radiusM', 'Trong bán kính (m)', 1, 10, 0.5]]],
  ['approach', 'Tới hỗ trợ khách đứng lâu ở kệ', 'Khách gần như đứng yên trước kệ đủ lâu thì nhân viên rảnh gần nhất đi tới.', [['dwellS', 'Đứng ít nhất (giây)', 2, 60, 1], ['cooldownS', 'Không hỏi lại trong (giây)', 0, 600, 10]]],
  ['consult', 'Tư vấn theo kịch bản', 'Hai bên đứng đối diện và nói lần lượt từng câu.', [['lineS', 'Mỗi câu (giây)', 1.5, 8, 0.1]]],
  ['offer', 'Cầm sản phẩm đưa khách', 'Ở câu có ghi [đưa] trong kịch bản, nhân viên cầm sản phẩm lên.', []],
  ['restock', 'Rảnh thì đi xếp hàng', 'Lấy thùng ở điểm để hàng, ôm ra kệ lâu chưa xếp nhất. Có khách cần thì đặt thùng xuống.', [['idleS', 'Sau khi rảnh (giây)', 1, 60, 1]]],
  ['observe', 'Ghi nhận nhân viên thật gặp khách', 'Với người đã đánh dấu là nhân viên: chỉ ghi vào nhật ký, không điều khiển họ.', [['nearM', 'Cách nhau tối đa (m)', 0.5, 3, 0.1], ['forS', 'Trong ít nhất (giây)', 1, 30, 1]]],
];
$('rules').append(el('p', 'note', 'Các luật và kịch bản này điều khiển nhân viên ảo trong phần "Mô phỏng phục vụ". Người trong video không bị điều khiển.'));
for (const [key, title, desc, nums] of RULES) {
  const d = el('div', 'rule'), l = el('label'), c = el('input'); c.type = 'checkbox'; c.checked = rules[key].on; c.onchange = () => { rules[key].on = c.checked; };
  l.append(c, el('span', '', title)); l.classList.add('sw'); c.after(el('i')); d.append(l, el('p', '', desc));
  for (const [k, label, min, max, step] of nums) {
    const n = el('label', 'num'), i = el('input'); Object.assign(i, { type: 'number', min, max, step, value: rules[key][k] });
    i.onchange = () => { const v = Math.min(max, Math.max(min, Number(i.value) || min)); i.value = v; rules[key][k] = v; }; n.append(el('span', '', label), i); d.append(n);
  }
  $('rules').append(d);
}
$('scripts').append(el('p', 'note', 'Câu mẫu, cần Vinamilk duyệt. NV là nhân viên, KH là khách, [đưa] là lúc cầm sản phẩm. Sửa xong bấm ra ngoài ô để áp dụng.'));
for (const s of scripts) {
  const d = el('div', 'script'), l = el('label'), t = el('textarea'); t.value = toText(s); t.spellcheck = false; l.append(el('b', '', s.title), t); d.append(l); $('scripts').append(d);
  t.onchange = () => {
    const lines = fromText(t.value); if (!lines.some((x) => x.who === 'staff')) { t.value = toText(s); return; }
    s.lines = lines; t.value = toText(s);
    try { const saved = JSON.parse(localStorage.getItem('store-scripts') || '{}'); saved[s.id] = t.value; localStorage.setItem('store-scripts', JSON.stringify(saved)); } catch { /* private window */ }
    const at = store.time; start(mode); if (mode === 'track') seek(at);
  };
}

/* ---------- labels over the floor ---------- */
const tags = new Map(), host = $('labels');
const places = [[scene.entry, scene.staged ? 'Cửa vào' : 'Cửa vào, giả định'], [scene.storage?.centre || scene.stock, scene.storage ? 'Kho, mô phỏng' : 'Kho, giả định'], ...(scene.zone_x || []).map((z) => [z.polygon[0], `Vật chưa rõ ${z.id}`]),
].map(([p, t]) => { const n = el('div', 'tag place', t); host.append(n); return [p, n]; });
let shelfTags = [];
function makeShelfTags() {                         // one name per section, on the section
  for (const [, n] of shelfTags) n.remove(); shelfTags = [];
  for (const s of scene.shelves) for (const [side, list] of Object.entries(plan.shelves[s.id])) list.forEach((c, i) => {
    const n = el('div', 'tag goods', CATS[c.cat].name); n.style.setProperty('--c', CATS[c.cat].color); host.prepend(n); n.title = CATS[c.cat].name; shelfTags.push([sectionCentre(s, plan.shelves[s.id], side, i), n, shelfFrame(s.polygon).w / list.length]);
  });
}
const showCover = () => { const on = $('cover').checked; world.setCoverage(on); for (const n of document.querySelectorAll('.legend .cov')) n.hidden = !on; }; $('cover').onchange = showCover; showCover();
const fixTags = (scene.fixtures || []).filter((f) => !['divider', 'carton', 'cow', 'sign'].includes(f.kind)).map((f) => { const n = el('div', `tag fix${f.kind === 'counter' || (scene.staged && (f.seats || f.kind === 'bar' || f.kind === 'kids')) ? ' main' : ''}`, f.seats || `${KINDS[f.kind]}${f.assumed ? ', giả định' : ''}`); n.title = scene.staged ? 'Mô phỏng' : f.auto ? 'Hệ thống tự nhận từ camera' : `Đo tay từ ảnh camera: ${f.seen || 'xe đẩy'}`; host.prepend(n); return [f, n]; });
const place = (n, [x, y], dy) => { n.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translate(-50%, ${dy})`; };
function drawLabels() {
  host.classList.toggle('far', world.far); host.classList.toggle('close', world.zoom > 1.35); host.classList.toggle('tight', !viewTop && $('stage').clientWidth < 600);   // names would pile up: only speech stays
  for (const [p, n] of places) place(n, world.project(...p, p === scene.storage?.centre ? 1.5 : 0.3), '-50%');
  for (const [f, n] of fixTags) place(n, world.project(f.x, f.y, viewTop ? 0 : 1), '-50%');
  const m1 = Math.hypot(...world.project(1, 0).map((v, i) => v - world.project(0, 0)[i]));
  for (const [p, n, w] of shelfTags) { const mw = `${Math.max(16, Math.floor(w * m1 - 4))}px`; if (n.style.maxWidth !== mw) { n.style.maxWidth = mw; n.classList.toggle('mini', w * m1 < 66); } place(n, world.project(...p, viewTop ? 0.3 : 0.75), '-50%'); }
  for (const [id, t] of tags) if (!store.actors.has(id)) { t.tag.remove(); t.say.remove(); tags.delete(id); }
  const said = [];
  for (const a of store.actors.values()) {
    let t = tags.get(a.id); if (!t) { t = { tag: el('div', 'tag'), say: el('div', `say${a.source === 'track' ? ' demo' : ''}`) }; host.append(t.tag, t.say); tags.set(a.id, t); }
    const shown = a.visible && !inStorage(scene, a.x, a.y); t.tag.hidden = !shown; t.say.hidden = !shown || !a.say; if (!shown) continue;
    t.tag.style.setProperty('--c', colorOf(a)); const real = a.source === 'track', on = real && sel === a.id, short = on ? `${a.id}  ${a.now?.text || ''}` : real ? a.id : nameOf(a); if (t.tag.textContent !== short) { t.tag.textContent = short; t.tag.title = nameOf(a); }
    t.tag.classList.toggle('num', real); t.tag.classList.toggle('on', on); t.tag.classList.toggle('dim', !!sel && !on);
    const top = viewTop ? world.project(a.x, a.y + 0.75) : world.project(a.x, a.y, world.tall + 0.06); if (viewTop) place(t.tag, world.project(a.x, a.y - 0.4, 0), '0'); else place(t.tag, top, '-100%');   // tilted: over the head, a shelf may hide the feet
    if (a.say) { if (t.say.textContent !== a.say.text) t.say.textContent = a.say.text; const half = t.say.offsetWidth / 2 + 8, x = Math.max(half, Math.min($('stage').clientWidth - half, top[0])); t.say.style.setProperty('--tail', `${top[0] - x}px`); let y = Math.max(t.say.offsetHeight + 54, top[1] - (viewTop ? 14 : 38)); for (const b of said) if (Math.abs(b.x - x) < b.half + half - 8 && Math.abs(b.y - y) < b.h + 6) y = b.y - b.h - 8 > 60 + t.say.offsetHeight ? b.y - b.h - 8 : b.y + t.say.offsetHeight + 8; said.push({ x, y, half, h: t.say.offsetHeight }); place(t.say, [x, y], '-100%'); }
  }
}

/** Under the labels: who is together right now, and where the chosen person walked in the last 12 seconds. */
function drawLinks() {
  const g = $('links'), t = store.time, P = (x, y) => world.project(x, y, 0.03).map((v) => v.toFixed(1)).join(' '), ties = []; let h = '';
  if (mode !== 'track' || world.far) { world.setTies(ties); g.replaceChildren(); return; }
  for (const e of eps) if (e.ids.length > 1 && (e.kind !== 'seat' || e.ids.includes(sel)) && t >= e.a && t < e.b) { const [a, b] = e.ids.map((i) => store.actors.get(i)); if (a.visible && b.visible) ties.push([a.x, a.y, b.x, b.y, !!sel && !e.ids.includes(sel)]); }
  world.setTies(ties);
  if (sel) { let d = ''; for (let s = Math.max(0, t - 12); s <= t; s += 0.4) { const q = posAt(sel, s); if (q) d += `${d ? 'L' : 'M'}${P(...q)}`; } if (d) h += `<path class="trail" d="${d}"/>`; }
  g.innerHTML = h;
}
function followHim() {
  const a = sel && store.actors.get(sel); if (!a?.visible || !follow) return; if (!dragged && !$('street').checked) world.lookAt(a.x, a.y, 0.06, viewTop ? 1.7 : 1.6);
  if (clip?.cams && picture !== undefined) { const i = bestCam(clip.cams, a.x, a.y, typeof picture === 'number' ? picture : -1, { shelves: scene.shelves.map((s) => s.polygon), others: [...store.actors.values()].filter((b) => b !== a && b.visible && b.source === 'track').map((b) => [b.x, b.y]) }); if (i >= 0 && i !== picture) setCam(i); }
}

/* ---------- loop ---------- */
let last = performance.now(), slow = 0;
function frame(now) {
  const real = Math.min(0.1, (now - last) / 1000); last = now;
  if (playing) {
    if (mode === 'track' && store.time >= END) playing = false;
    else store.step(videoStep() ?? real * speed);
    if (mode === 'sim' && store.time >= nextSpawn && [...store.actors.values()].filter((a) => a.role === 'customer' && a.source === 'sim').length < 4) { store.addCustomer(); nextSpawn = store.time + 9 + (store.time * 7.3) % 8; }
  }
  if (mode === 'track') animate(); followHim(); world.setFloor(store.nav.state, true); world.sync(store.actors, playing ? real * speed : 0); world.render(real); drawLabels(); drawLinks(); syncVideo(); drawOnVideo(); timeline.move(store.time); tourStep();
  if ((slow += real) > 0.2) {
    slow = 0; const ids = [...skip()].join(); if (ids !== staffIds) { staffIds = ids; panel.stale(); } panel.refresh(); if (mode === 'track') { let n = 0; for (const a of store.actors.values()) if (a.source === 'track') { if (a.visible) n++; timeline.state(a.id, a.visible ? a.now?.short || a.now?.text || '' : 'Ngoài tầm ghi'); } $('now').textContent = `${n} người trong cửa hàng`; if (whoBits) { const a = store.actors.get(sel); whoBits.st.textContent = a?.visible ? `${a.now?.text || ''}${a.now?.since != null ? `, ${Math.max(1, Math.round(store.time - a.now.since))} giây` : ''}` : 'Ngoài tầm ghi'; } } else { drawPeople(); $('now').textContent = ''; } drawLog(); drawStats(); if ($('play').dataset.on !== String(playing)) { $('play').dataset.on = playing; $('play').replaceChildren(icon(playing ? 'pause' : 'play')); $('play').setAttribute('aria-label', playing ? 'Dừng' : 'Phát'); }
    $('clock').textContent = mode === 'track' ? `${mmss(store.time)} / ${mmss(END)}` : mmss(store.time);
  }
  requestAnimationFrame(frame);
}
/* ---------- how it works, and the tour ---------- */
$('how').innerHTML = howItWorks(motion, scene.scene.startsWith('store_') ? 4 : 6); for (const n of $('how').querySelectorAll('[data-icon]')) n.append(icon(n.dataset.icon)); $('how-x').onclick = () => $('how').close(); $('btn-how').onclick = () => $('how').showModal(); $('how').onclick = (e) => { if (e.target === $('how')) $('how').close(); };
let tour = null;
function tourSteps() {
  const D = analyse(S), long = (k) => eps.filter((e) => e.kind === k).sort((a, b) => (b.b - b.a) - (a.b - a.a))[0], c = long('counter'), g = long('together'), s = D.sections[0], out = [];
  out.push({ s: 12, h: 'Camera và bản đồ, cùng một lúc', p: `${innerWidth <= 760 ? 'Phía trên' : 'Bên trái'} là video thật của 4 camera. ${innerWidth <= 760 ? 'Phía dưới' : 'Bên phải'} là cùng những người đó trên bản đồ, đúng vị trí theo mét.`, run() { if (sel) select(null); split = 'both'; press('split-mode', split); layout(); panel.setLayer('none'); setCam('all'); seek(Math.max(0, (c?.a ?? 10) - 10)); } });
  if (c) out.push({ s: 14, h: 'Gặp nhau ở quầy', p: `Người ${c.ids.join(' và Người ')} ở quầy cùng nhau ${Math.round(c.b - c.a)} giây. Hình tự chuyển sang camera thấy rõ nhất. Lời thoại là minh họa, video không có tiếng.`, run() { seek(c.a + 1); if (sel !== c.ids[0]) select(c.ids[0]); } });
  if (g) out.push({ s: 12, h: 'Đứng cạnh nhau', p: `Người ${g.ids.join(' và Người ')} đứng cạnh nhau ${Math.round(g.b - g.a)} giây${g.cat && g.cat !== 'other' ? ` ở khu ${CATS[g.cat].name.toLowerCase()}` : ''}. Bản đồ nối hai người bằng vệt xanh lá.`, run() { seek(g.a + 1); if (sel !== g.ids[0]) select(g.ids[0]); } });
  const u = long('seat'); if (u) out.push({ s: 12, h: 'Ngồi cùng bàn', p: `Người ${u.ids.join(' và Người ')} ngồi cùng bàn ${mmss(u.b - u.a)} phút. Ghế và dáng ngồi là hình vẽ: máy chỉ biết họ đứng yên sát bàn.`, run() { seek(u.a + 5); if (sel !== u.ids[0]) select(u.ids[0]); } });
  out.push({ s: 11, h: 'Điểm nóng', p: s && !D.seats.length ? `Càng đỏ là càng nhiều thời gian đứng ở đó. Ô được xem lâu nhất ở kệ ${s.shelf}, tổng ${mmss(s.s)} phút.` : 'Càng đỏ là càng nhiều thời gian đứng ở đó.', run() { if (sel) select(null); setCam('all'); panel.setLayer('heat'); tab('insight'); } });
  if (motion) out.push({ s: 12, h: 'Đã kiểm tra với nhãn thật', p: `Người thật có mặt thì bản đồ cũng có trong ${Math.round(motion.found * 100)}% vị trí đã so. Lệch thường gặp ${Math.round(motion.error_m_median * 100)} cm.`, run() { panel.setLayer('none'); setCam('all'); $('over-people').querySelector('input').checked = true; } });
  return out;
}
function showTour() {
  const q = tour.list[tour.i], b = $('tour'), nav = el('div', 'tour-nav'), dots = el('div', 'dots'), go = el('button', 'btn primary', tour.i + 1 < tour.list.length ? 'Tiếp' : 'Tự khám phá'), end = el('button', 'btn', 'Đóng'); tour.list.forEach((_, i) => dots.append(el('i', i === tour.i ? 'on' : '')));
  go.onclick = () => nextTour(); end.onclick = endTour; nav.append(dots, end, go); b.replaceChildren(el('h2', '', q.h), el('p', '', q.p), nav); b.hidden = false; playing = true; tour.left = q.s; q.run(); if (innerWidth <= 760) $('work').scrollIntoView({ behavior: 'smooth' });
}
function nextTour() { if (tour.i + 1 >= tour.list.length) endTour(); else { tour.i++; showTour(); } }
function endTour() { tour = null; $('tour').hidden = true; panel.setLayer('none'); if (sel) select(null); setCam('all'); }
let tourAt = 0; function tourStep() { const n = performance.now(), d = Math.min(0.2, (n - tourAt) / 1000); tourAt = n; if (tour && playing && !$('tour').matches(':hover, :focus-within') && (tour.left -= d) <= 0 && tour.i + 1 < tour.list.length) nextTour(); }
$('btn-tour').onclick = () => { if (mode !== 'track') start('track'); tour = { i: 0, list: tourSteps(), left: 0 }; showTour(); };

start('track'); setCam('all'); world.setPlan(plan); makeShelfTags(); drawGoods();
let down = null; const canvas = $('stage').querySelector('canvas');   // a click on a shelf (not a drag) opens its goods
canvas.addEventListener('pointerdown', (e) => { down = [e.clientX, e.clientY]; });
canvas.addEventListener('pointerup', (e) => {
  if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 5) return; const r = canvas.getBoundingClientRect(), who = mode === 'track' && [...store.actors.values()].filter((a) => a.source === 'track' && a.visible).map((a) => { const [x, y] = world.project(a.x, a.y, viewTop ? 0 : 0.5); return { id: a.id, d: Math.hypot(e.clientX - r.left - x, e.clientY - r.top - y) }; }).sort((a, b) => a.d - b.d)[0];
  if (who && who.d < 24) { select(who.id); return; } const id = world.pick(e.clientX, e.clientY); if (id) openShelf(id);
});
function openShelf(id) {
  picked = id; $('tab').querySelector('[data-v=goods]').click(); for (const c of $('goods').querySelectorAll('.shelf')) c.classList.toggle('on', c.id === `shelf-${id}`); $(`shelf-${id}`).scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}
window.__store = { select, setCam, get eps() { return eps; }, get lines() { return lines; }, play(v) { playing = v; }, panel, scene, world, get store() { return store; }, seek };
requestAnimationFrame(frame);
if (scene.staged && service) {                     // the model store: the list of situations comes first
  markCase = drawCases($('cases'), scene, service, { seek: (t) => { seek(t); playing = true; }, mmss, name: personName }); $('tab').querySelector('[data-v=cases]').hidden = false; tab('cases'); $('k-talk').lastChild.textContent = 'Lời thoại theo kịch bản'; $('mode').querySelector('[data-v=track]').lastChild.textContent = 'Tình huống mẫu'; $('btn-tour').hidden = true; $('app').classList.add('staged');
}
