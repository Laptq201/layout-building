// Staff and customers: the events the detector (pipeline, camera2d.interactions) wrote for a scene, in words, figures and as a list of
// situations. Pure except drawCases. The same file works for a real recording: then there are events but no staged cases and no truth.
import { EPISODES } from './social.js';

export const SERVICE = {
  greet: 'Chào khách', not_greeted: 'Khách vào, không ai chào', consult: 'Tư vấn', unserved: 'Khách đứng lâu, chưa ai hỗ trợ', escort: 'Dẫn khách đi', fetch: 'Vào kho lấy hàng cho khách',
  restock: 'Làm việc tại kệ', checkout: 'Thanh toán ở quầy', till_unattended: 'Khách chờ, quầy trống', queue: 'Xếp hàng ở quầy', group: 'Khách đi cùng nhau', tasting: 'Nếm thử ở quầy', rest: 'Ngồi nghỉ hoặc chơi',
};
export const BAD = new Set(['not_greeted', 'unserved', 'till_unattended', 'queue']);
Object.assign(EPISODES, Object.fromEntries(Object.entries(SERVICE).map(([k, v]) => [`s_${k}`, v])));

/** What a situation is, what the cameras must deliver for it, and what stays unknown from positions alone. */
export const CASES = {
  greet: ['Chào khách, khách tự mua', 'Nhân viên tới gần khách trong 15 giây đầu.', 'Vị trí chỉ cho biết đã tới gần, chưa biết có nói lời chào.'],
  not_greeted: ['Khách vào mà không ai chào', 'Hết 15 giây chưa có nhân viên nào tới gần.', ''],
  help: ['Khách đứng lâu, nhân viên ra hỗ trợ', 'Khách đứng ở kệ từ 20 giây, rồi nhân viên tới đứng cạnh.', ''],
  escort: ['Dẫn khách sang kệ khác', 'Hai người đi cùng hướng, cách nhau dưới 1,8 m.', ''],
  fetch: ['Vào kho lấy hàng cho khách', 'Nhân viên rời khách, vào kho, quay lại đúng khách đó.', 'Kho không có camera: phải giữ đúng mã nhân viên sau khi mất dấu.'],
  lost: ['Khách chờ rồi bỏ đi', 'Khách đứng lâu, không ai tới, khách ra cửa.', ''],
  ask_busy: ['Khách hỏi nhân viên đang xếp hàng', 'Khách đi tới đứng cạnh nhân viên đang làm việc.', 'Giống hệt tình huống bên dưới nếu chỉ có vị trí. Cần hướng người.'],
  beside: ['Bẫy: đứng gần nhưng không liên quan', 'Khách chọn hàng cạnh nhân viên đang xếp kệ.', 'Vị trí không phân biệt được. Cần hướng người.'],
  pass_by: ['Bẫy: nhân viên chỉ đi ngang', 'Nhân viên đi sát khách nhưng không dừng.', ''],
  family: ['Hai khách đi cùng nhau', 'Vào cùng lúc và ở gần nhau: tính là một lượt khách.', ''],
  queue: ['Xếp hàng ở quầy', 'Từ 3 khách cùng chờ ở quầy.', ''],
  no_cashier: ['Quầy trống khi khách chờ', 'Có khách ở quầy, không có nhân viên sau quầy.', ''],
  pickup: ['Nhận đơn đặt trên mạng', 'Khách ở quầy, nhân viên lấy hàng ở kệ đơn đặt trước.', 'Nhìn vị trí thì giống thanh toán. Muốn tách riêng cần dữ liệu máy tính tiền.'],
  tasting: ['Mời khách nếm thử', 'Khách dừng trước quầy nếm thử, có nhân viên đứng sau quầy.', 'Nhân viên ở đây mặc áo kem và tạp dề, không phải áo polo xanh: phải học riêng.'],
  rest: ['Khách ngồi lâu, không phải đang chờ', 'Khách ở bàn ngồi từ 20 giây: không báo là chờ hỗ trợ.', ''],
  kids: ['Bé chơi, bố mẹ mua hàng, nhân viên đưa giỏ', 'Bé ở góc trẻ em vẫn tính chung một lượt với người lớn đi cùng.', 'Vị trí chỉ thấy nhân viên tới gần, nên ghi là tư vấn. Muốn biết là đưa giỏ phải nhận ra cái giỏ.'],
};
/** The equipment of the model store: why it matters and the words to look for it with (SAM 3 prompts). */
export const EQUIPMENT = [
  ['Quầy thu ngân và máy tính tiền', 'Thanh toán, hàng chờ, quầy trống', 'cash register, checkout counter'], ['Dây chắn xếp hàng', 'Đếm người chờ', 'queue barrier post'], ['Tủ mát', 'Khách xem sữa chua, sữa tươi', 'open refrigerated display case'], ['Tủ hàng sát tường', 'Đứng lâu, tư vấn, xếp hàng', 'store shelf against wall'],
  ['Tủ kem nằm ngang giữa sàn', 'Khách xem kem', 'chest freezer, ice cream freezer'], ['Kệ đơn đặt trước', 'Tách nhận đơn với thanh toán', 'parcel shelf behind counter'], ['Quầy nếm thử', 'Mời khách nếm thử', 'tasting counter, bar counter'], ['Bàn ngồi, góc trẻ em', 'Ở lâu nhưng không phải chờ', 'table with chairs, kids table'], ['Bàn quà tặng', 'Khách xem quà', 'round display table'],
  ['Cửa ra vào', 'Đếm lượt khách, chào khách', 'store entrance door'], ['Cửa kho', 'Lấy hàng cho khách', 'stock room door'], ['Giỏ xách, xe đẩy hàng', 'Đồ di động, không tính là kệ', 'shopping basket, hand trolley'],
];

export const serviceEpisodes = (events, posAt) => events.filter((e) => e.kind !== 'group').map((e) => {
  const ids = [e.staff, ...e.customers].filter(Boolean), q = posAt(ids[ids.length - 1], (e.a + e.b) / 2) || [0, 0]; return { kind: `s_${e.kind}`, ids, a: e.a, b: e.b, x: q[0], y: q[1], cat: null, key: null, low: e.confidence === 'low' };
});
const RANK = ['consult', 'checkout', 'tasting', 'escort', 'greet', 'fetch', 'unserved', 'till_unattended', 'rest', 'restock'];
/** What one person is doing at t according to the events, or null. */
export function serving(id, events, t, name) {
  const mine = events.filter((e) => t >= e.a && t < e.b && (e.staff === id || e.customers.includes(id))); let e; for (const k of RANK) if ((e = mine.find((q) => q.kind === k))) break; if (!e) return null;
  const staff = e.staff === id, who = staff ? e.customers.map(name).join(', ') : e.staff && name(e.staff), other = staff ? e.customers[0] : e.staff, low = e.confidence === 'low' ? 'Có thể đang ' : '', T = (a, b) => { const s = staff ? a : b; return low ? low + s[0].toLowerCase() + s.slice(1) : s; };
  const text = { consult: T(`Tư vấn ${who}`, `Được ${who} tư vấn`), checkout: T(`Tính tiền cho ${who}`, `Thanh toán với ${who}`), escort: T(`Dẫn ${who} đi`, `Đi cùng ${who}`), greet: T(`Chào ${who}`, `Được ${who} chào`), fetch: T(`Lấy hàng cho ${who}`, `Chờ ${who} lấy hàng`), unserved: 'Đứng lâu, chưa ai hỗ trợ', till_unattended: 'Chờ ở quầy trống', restock: 'Làm việc tại kệ', tasting: T(`Mời ${who} nếm thử`, `Nếm thử với ${who}`), rest: 'Ngồi nghỉ, chơi' }[e.kind];
  return { state: { checkout: 'counter', till_unattended: 'counter', restock: 'shelf', unserved: 'shelf', rest: 'table' }[e.kind] || 'together', text, short: text, with: other || undefined, since: e.a };
}

export function serviceFigures(events) {
  const of = (k) => events.filter((e) => e.kind === k), n = (k) => of(k).length, sum = (k) => of(k).reduce((s, e) => s + e.b - e.a, 0), sure = of('consult').filter((e) => e.confidence !== 'low'), longest = Math.max(0, ...of('unserved').map((e) => e.b - e.a)), lost = of('unserved').filter((e) => !e.info?.served_after).length;
  const sec = (s) => `${Math.round(s)} giây`, waits = of('greet').map((e) => e.info?.after_s ?? 0).sort((a, b) => a - b);
  return [
    ['Khách được chào', `${n('greet')} / ${n('greet') + n('not_greeted')}`, !waits.length ? '' : waits[Math.floor(waits.length / 2)] < 1 ? 'thường là ngay ở cửa' : `thường sau ${sec(waits[Math.floor(waits.length / 2)])}`],
    ['Lượt tư vấn', `${sure.length}`, `${sec(sum('consult'))} cả thảy${n('consult') > sure.length ? `, thêm ${n('consult') - sure.length} lượt chưa chắc` : ''}`],
    ['Chờ hỗ trợ lâu nhất', sec(longest), `${n('unserved')} lần, ${lost} lần khách bỏ đi`], ['Thanh toán', `${n('checkout')} lượt`, n('checkout') ? `trung bình ${sec(sum('checkout') / n('checkout'))}` : ''], ['Quầy trống khi có khách', sec(sum('till_unattended')), `${n('till_unattended')} lần`],
  ];
}
/** right = every staged event found, nothing else claimed. unsure = also a claim marked low that was not staged, or a staged one found only as low. */
export function verdicts(cases, data) {
  const near = (c, e) => { const m = (e.a + e.b) / 2; return m >= c.a - 3 && m < c.b + 3; }, S = data.score || { missed: [], extra: [] };
  return cases.map((c) => { const miss = S.missed.filter((e) => near(c, e)), extra = S.extra.filter((e) => near(c, e)), low = data.events.filter((e) => near(c, e) && e.confidence === 'low'); return { ...c, miss, extra, v: miss.length || extra.some((e) => e.confidence !== 'low') ? 'wrong' : low.length ? 'unsure' : 'right' }; });
}
const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
const WORD = { right: 'Nhận đúng', unsure: 'Chưa chắc', wrong: 'Nhận sai' };
export function drawCases(host, scene, data, { seek, mmss, name }) {
  const V = verdicts(scene.staged.cases, data), marks = [], count = (v) => V.filter((c) => c.v === v).length, sum = el('div', 'case-sum');
  for (const k of ['right', 'unsure', 'wrong']) { const d = el('div', `v-${k}`); d.append(el('b', '', count(k)), el('span', '', WORD[k])); sum.append(d); }
  host.replaceChildren(sum, el('p', 'note', 'Người diễn theo kịch bản. Bộ nhận chỉ được xem vị trí và vai trò, rồi so với kịch bản. Kết quả này kiểm tra luật, chưa nói lên độ chính xác trên video thật.'));
  for (const c of V) {
    const [title, look, limit] = CASES[c.id], b = el('button', 'case'), h = el('span', 'case-h'); h.append(el('time', '', mmss(c.a)), el('b', '', title), el('i', `v v-${c.v}`, WORD[c.v])); b.append(h, el('span', 'case-l', look));
    if (limit) b.append(el('span', 'case-l lim', limit)); const say = (l, t) => l.length && b.append(el('span', 'case-l bad', `${t}: ${l.map((e) => `${SERVICE[e.kind].toLowerCase()} (${[e.staff, ...e.customers].filter(Boolean).map(name).join(', ')})`).join('; ')}`)); say(c.miss, 'Bỏ sót'); say(c.extra, 'Nhận thừa');
    b.onclick = () => seek(Math.max(0, c.a - 1)); host.append(b); marks.push([c, b]);
  }
  const t = el('section', 'equip'); t.append(el('h3', '', 'Thiết bị cần nhận ra trên video thật'), el('p', 'note', 'Mỗi thứ mở ra tình huống nào, và từ khóa để tìm nó trong ảnh.')); for (const [a, b, c] of EQUIPMENT) { const r = el('div', 'eq'); r.append(el('b', '', a), el('span', '', b), el('code', '', c)); t.append(r); } host.append(t);
  return (now) => { for (const [c, b] of marks) b.classList.toggle('on', now >= c.a - 1 && now < c.b); };
}
