// The "Phân tích" pane, the figures above the map and the heat / path layer. Reads insights.js, writes DOM.
import { analyse, heat, PLACES, sample, toCsv } from './insights.js';
import { CATS, SIDES } from './plan.js';

const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
const NS = 'http://www.w3.org/2000/svg', svg = (tag, at) => { const n = document.createElementNS(NS, tag); for (const k in at) n.setAttribute(k, at[k]); return n; };
const mmss = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}`, vi = (v, d = 1) => v.toFixed(d).replace('.', ','), pct = (v) => `${Math.round(v * 100)}%`;
const dur = (s) => (s < 60 ? `${Math.round(s)} giây` : `${Math.floor(s / 60)} phút${Math.round(s % 60) ? ` ${Math.round(s % 60)}` : ''}`);

export function createPanel({ motion, scene, world, host, kpis, tip, service, getPlan, getRules, getSkip, getTime, seek, openShelf }) {
  let S, A, range = 'all', layer = 'none', only = null, dirty = true, drawnAt = -1, cursor = null, mode = 'track';
  const B = scene.boundary, xs = B.map((p) => p[0]), ys = B.map((p) => p[1]), box = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)], cv = document.createElement('canvas');
  const span = () => ({ t0: 0, t1: range === 'all' ? S.end : Math.min(S.end, getTime()), skip: getSkip() });
  const secName = (s) => `${CATS[s.cat].name}`, secWhere = (s) => { const [id, side, i] = s.key.split('/'); return `kệ ${id}, ${SIDES[side].toLowerCase()}, ô ${Number(i) + 1}`; };
  const hover = (n, text) => { n.addEventListener('pointermove', (e) => { tip.textContent = typeof text === 'function' ? text(e) : text; tip.hidden = false; const w = tip.offsetWidth; tip.style.left = `${Math.max(6, Math.min(innerWidth - w - 6, e.clientX - w / 2))}px`; tip.style.top = `${e.clientY - tip.offsetHeight - 12}px`; }); n.addEventListener('pointerleave', () => { tip.hidden = true; }); return n; };
  const card = (title, sub, ...kids) => { const c = el('section', 'an-card'); c.append(el('h3', '', title)); if (sub) c.append(el('p', 'an-sub', sub)); c.append(...kids); return c; };

  function drawKpis() {
    const top = A.sections[0], seat = A.seats[0], data = service ? service : S.tables ? [
      ['Có mặt trung bình', `${vi(A.avgPresent)} người`, `đông nhất ${A.peak.n}, lúc ${mmss(A.peak.t)}`],
      ['Thời gian ở bàn', A.total ? pct(A.use.table / A.total) : '0%', 'cộng của mọi người'],
      ['Bàn dùng nhiều nhất', seat ? seat.name : 'Chưa có', seat ? `${dur(seat.s)}, ${seat.who} mã người` : ''],
      ['Thời gian xem kệ', A.total ? pct(A.use.shelf / A.total) : '0%', `${A.stops} lượt dừng từ 3 giây`],
      ['Quãng đường đi', `${Math.round(A.avgWalk)} m`, 'trung bình một người'],
    ] : [
      ['Có mặt trung bình', `${vi(A.avgPresent)} người`, `đông nhất ${A.peak.n}, lúc ${mmss(A.peak.t)}`],
      ['Thời gian xem kệ', A.total ? pct(A.use.shelf / A.total) : '0%', `${A.stops} lượt dừng từ 3 giây`],
      ['Xem lâu nhất', top ? secName(top) : 'Chưa có', top ? `${dur(top.s)}, kệ ${top.shelf}` : ''],
      S.counter ? ['Tới quầy thu ngân', `${A.visits} lượt`, `tổng ${dur(A.use.counter)}`] : null,
      ['Quãng đường đi', `${Math.round(A.avgWalk)} m`, 'trung bình một người'],
    ].filter(Boolean);
    kpis.replaceChildren(...data.map(([a, b, c]) => { const d = el('div', 'kpi'); d.append(el('span', '', a), el('b', '', b), el('small', '', c)); return d; }));
  }
  function presence() {
    const W = 340, H = 118, L = 20, Bt = 18, T = 8, n = A.present.length, max = Math.max(2, A.peak.n), x = (t) => L + ((W - L - 4) * (t - A.t0)) / Math.max(1, A.t1 - A.t0), y = (v) => T + (H - T - Bt) * (1 - v / max);
    const g = svg('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `Số người theo thời gian, đông nhất ${A.peak.n} người lúc ${mmss(A.peak.t)}`, class: 'an-line' });
    const step = Math.max(1, Math.ceil(max / 4)); for (let v = 0; v <= max; v += step) { g.append(svg('line', { x1: L, x2: W - 4, y1: y(v), y2: y(v), class: 'grid' })); const t = svg('text', { x: L - 5, y: y(v) + 3.5, 'text-anchor': 'end' }); t.textContent = v; g.append(t); }
    const every = A.t1 - A.t0 > 240 ? 60 : A.t1 - A.t0 > 90 ? 30 : 10; for (let t = 0; t <= A.t1; t += every) { const m = svg('text', { x: x(t), y: H - 4, 'text-anchor': t ? 'middle' : 'start' }); m.textContent = mmss(t); g.append(m); }
    let d = ''; for (let i = 0; i < n; i++) { const X = x(A.t0 + i * A.dt).toFixed(1), Y = y(A.present[i]).toFixed(1); d += i ? `H${X}V${Y}` : `M${X} ${Y}`; }
    if (n) g.append(svg('path', { d: `${d}V${y(0)}H${x(0)}Z`, class: 'fill' }), svg('path', { d, class: 'stroke' }));
    cursor = svg('line', { y1: T, y2: H - Bt, class: 'cur' }); cursor.x = x; g.append(cursor); moveCursor();
    const cross = svg('line', { y1: T, y2: H - Bt, class: 'cross', visibility: 'hidden' }); g.append(cross);
    const at = (e) => { const r = g.getBoundingClientRect(); return Math.max(A.t0, Math.min(A.t1, A.t0 + (((e.clientX - r.left) / r.width) * W - L) / (W - L - 4) * (A.t1 - A.t0))); };
    hover(g, (e) => { const t = at(e), X = x(t); cross.setAttribute('x1', X); cross.setAttribute('x2', X); cross.setAttribute('visibility', 'visible'); return `${mmss(t)}: ${A.present[Math.min(n - 1, Math.round((t - A.t0) / A.dt))]} người`; });
    g.addEventListener('pointerleave', () => cross.setAttribute('visibility', 'hidden')); g.addEventListener('click', (e) => seek(at(e)));
    return card('Số người theo thời gian', 'Bấm vào biểu đồ để tua tới lúc đó.', g);
  }
  function use() {
    const bar = el('div', 'an-split'), key = el('ul', 'an-key');
    for (const k of Object.keys(PLACES)) { if ((k === 'counter' && !S.counter) || (k === 'table' && !S.tables)) continue; const v = A.total ? A.use[k] / A.total : 0; if (v) { const b = el('i', `p-${k}`); b.style.flexGrow = v; bar.append(hover(b, `${PLACES[k]}: ${pct(v)}, ${dur(A.use[k])}`)); } const l = el('li'); l.append(el('i', `p-${k}`), el('span', '', PLACES[k]), el('b', '', pct(v))); key.append(l); }
    return card('Thời gian dùng vào việc gì', 'Cộng thời gian của mọi người.', bar, key);
  }
  function tables() {
    if (!S.tables) return null; const max = A.seats[0]?.s || 1, box = el('div', 'an-bars');
    for (const s of A.seats) { const r = el('div', 'an-bar'), b = el('i', 'p-table'); b.style.width = `${(100 * s.s) / max}%`; r.append(el('span', '', s.name), el('b', '', dur(s.s)), el('small', '', `${s.who} mã người từng ngồi`), b); box.append(r); }
    if (!A.seats.length) box.append(el('p', 'note', 'Chưa có ai ở bàn.'));
    return card('Bàn được dùng nhiều nhất', 'Cộng thời gian của mọi người. Đứng yên sát bàn cũng tính là ngồi.', box);
  }
  function shelves() {
    const top = A.sections.slice(0, 6), max = top[0]?.s || 1, box = el('div', 'an-bars');
    for (const s of top) { const r = el('button', 'an-bar'), b = el('i'); b.style.width = `${(100 * s.s) / max}%`; r.append(el('span', '', secName(s)), el('b', '', dur(s.s)), el('small', '', `${secWhere(s)}, ${s.stops} lượt dừng`), b); r.onclick = () => openShelf(s.shelf); box.append(hover(r, `${secName(s)}, ${secWhere(s)}: ${dur(s.s)}, ${s.stops} lượt dừng của ${s.who} mã người`)); }
    if (!top.length) box.append(el('p', 'note', 'Chưa có ai dừng ở kệ.'));
    return card('Ô kệ được xem lâu nhất', 'Tên nhóm hàng là bảng mẫu, sửa được ở thẻ Kệ hàng.', box);
  }
  function match() {                               // people_motion.py: tracks against the dataset's own labels, frame by frame
    if (!motion) return null; const M = motion, key = el('ul', 'an-key an-match');
    for (const [t, v, w] of [['Người thật có mặt thì bản đồ cũng có', pct(M.found), `${M.label_positions.toLocaleString('vi-VN')} vị trí đã so`], ['Người thật đi thì trên bản đồ cũng đi', pct(M.walk_agree), `${M.n_walk.toLocaleString('vi-VN')} lần so`], ['Người thật đứng thì trên bản đồ cũng đứng', pct(M.stand_agree), `${M.n_stand.toLocaleString('vi-VN')} lần so`], ['Lệch vị trí, thường gặp', `${Math.round(M.error_m_median * 100)} cm`, `9 trong 10 lần dưới ${Math.round(M.error_m_p90 * 100)} cm`], ['Lệch thời gian', `${vi(Math.abs(M.best_shift_s))} giây`, 'lúc hai bên chuyển động khớp nhất']]) { const l = el('li'), a = el('span', '', t); a.append(el('small', '', w)); l.append(a, el('b', '', v)); key.append(l); }
    return card('Độ khớp với video', 'So với nhãn vị trí người có sẵn của bộ dữ liệu, trên cả đoạn ghi.', key);
  }
  function draw() {
    const head = el('div', 'an-head'), seg = el('div', 'seg'), csv = el('button', 'btn', 'Tải CSV');
    for (const [k, t] of [['all', 'Cả đoạn ghi'], ['now', 'Tới lúc này']]) { const b = el('button', '', t); b.setAttribute('aria-pressed', String(range === k)); b.onclick = () => { range = k; dirty = true; refresh(true); }; seg.append(b); }
    csv.onclick = () => { const a = el('a'); a.href = URL.createObjectURL(new Blob([toCsv(A, (c) => CATS[c].name)], { type: 'text/csv' })); a.download = `${scene.scene}_phan_tich.csv`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000); };
    head.append(seg, csv); const y = host.scrollTop;
    host.replaceChildren(head, presence(), use(), ...[tables()].filter(Boolean), shelves(), ...[match()].filter(Boolean), el('p', 'note', scene.staged ? 'Mọi người ở đây là diễn theo kịch bản, số liệu chỉ để xem trước cách trình bày.' : 'Chỉ tính người thật đã ghi, bỏ người được đánh dấu là nhân viên. Mỗi "người" là một mã do hệ thống theo dõi gán: một người thật đôi khi bị tách thành hai mã.')); host.scrollTop = y;
  }
  const moveCursor = () => { if (!cursor) return; const t = Math.max(A.t0, Math.min(A.t1, getTime())), X = cursor.x(t); cursor.setAttribute('x1', X); cursor.setAttribute('x2', X); };

  /* ---------- heat / path layer: one picture laid on the floor ---------- */
  function paint() {
    if (layer === 'none' || mode !== 'track') { world.setOverlay(null); return; }
    const o = { ...span(), only }, g = cv.getContext('2d');
    if (layer === 'heat') {
      const h = heat(S, o, box); cv.width = h.nx; cv.height = h.ny; const im = g.createImageData(h.nx, h.ny);
      // the scale ends at the 99th percentile of the cells in use: one person standing still must not wash out the rest
      const used = [...h.v].filter((v) => v > h.max * 0.01).sort((a, b) => a - b), top = used[Math.floor(used.length * 0.99)] || 1;
      for (let j = 0; j < h.ny; j++) for (let i = 0; i < h.nx; i++) { const u = Math.min(1, h.v[j * h.nx + i] / top), k = 4 * ((h.ny - 1 - j) * h.nx + i), w = Math.sqrt(u); im.data[k] = 255 - 105 * u; im.data[k + 1] = 176 - 156 * w; im.data[k + 2] = 92 - 72 * w; im.data[k + 3] = w < 0.12 ? 0 : 255 * Math.min(0.88, 0.15 + w * 0.8); }
      g.putImageData(im, 0, 0);
    } else {
      const k = 90; cv.width = Math.ceil((box[2] - box[0]) * k); cv.height = Math.ceil((box[3] - box[1]) * k); g.lineJoin = g.lineCap = 'round'; g.lineWidth = only ? 5 : 3; g.strokeStyle = only ? 'rgba(194,65,12,.9)' : 'rgba(194,65,12,.34)';
      for (const p of S.people) { if (o.skip.has(p.id) || (only && only !== p.id)) continue; let l = null; g.beginPath(); for (const q of p.s) { if (q.t > o.t1) break; const X = (q.x - box[0]) * k, Y = (box[3] - q.y) * k; if (l && q.t - l <= 0.8) g.lineTo(X, Y); else g.moveTo(X, Y); l = q.t; } g.stroke(); }
    }
    world.setOverlay(cv, box);
  }
  let onLayer = () => {}; function setLayer(v) { layer = v; paint(); onLayer(v); }
  function refresh(force) {
    if (mode !== 'track') return; const t = getTime();
    if (!dirty && !force && (range === 'all' || Math.abs(t - drawnAt) < 1)) { if (!host.hidden) moveCursor(); return; }
    if (dirty || !S) S = sample(scene, getPlan(), getRules()); dirty = false; drawnAt = t; A = analyse(S, span()); drawKpis(); draw(); paint();
  }
  return { refresh, setLayer, setOnly(id) { only = id; paint(); }, get sample() { return S; }, set onLayer(f) { onLayer = f; }, stale() { dirty = true; }, setMode(m) { mode = m; kpis.hidden = m !== 'track'; tip.hidden = true; if (m !== 'track') { host.replaceChildren(el('p', 'note', 'Phân tích chỉ tính người thật đã ghi. Chọn "Theo video" ở thanh trên để xem.')); cursor = null; paint(); } else { dirty = true; } }, get data() { return A; }, get only() { return only; } };
}
