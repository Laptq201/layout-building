// Illustrative words for what recorded people are seen doing. The videos have no sound: nobody said these lines, and the page says so
// next to every bubble. Which lines, who speaks and when follow from the episode (social.js), so seeking always shows the same.
import { CATS } from './plan.js';
import { personName } from './rules.js';

export const LINE_S = 3, REST_S = 7, MAX_AT_ONCE = 2;
// a, b = the two people; {nhóm} = what the shelf in front of them sells. At the counter a = who stands nearest the cash register.
export const TALK = {
  counter: [
    ['a: Để mình tính tiền nhé, bạn có túi chưa?', 'b: Có rồi, bỏ vào giúp mình với.', 'a: Còn món nào trong xe không?', 'b: Hết rồi, cảm ơn nhé.'],
    ['b: Phần này tính chung luôn nha.', 'a: Ừ, để mình bấm từng món.', 'b: Mình xếp vào túi cho nhanh.'],
    ['a: Chờ mình một chút, sắp xong rồi.', 'b: Không sao, cứ từ từ.'],
  ],
  shelf: [
    ['a: Lấy {nhóm} loại này được không?', 'b: Được đó, lấy hai phần đi.', 'a: Ừ, để mình bỏ vào xe.'],
    ['b: Nhà mình còn {nhóm} không nhỉ?', 'a: Hết rồi, mua thêm đi.'],
    ['a: Bạn xem hạn dùng giúp mình với.', 'b: Còn lâu, lấy được.'],
  ],
  aisle: [
    ['a: Còn thiếu gì nữa không?', 'b: Để mình xem lại danh sách.', 'a: Ừ, mình chờ.'],
    ['b: Bạn cần món này không?', 'a: Có, đưa mình một cái.'],
  ],
  table: [
    ['a: Bạn uống thử hộp này chưa?', 'b: Chưa, vị gì vậy?', 'a: Ít ngọt, dễ uống lắm.'],
    ['b: Cho mình xin một ly nhé.', 'a: Có ngay đây.'],
    ['a: Tới lượt bạn đó.', 'b: Khoan, để mình nghĩ đã.', 'a: Cứ từ từ.'],
    ['b: Ngồi thêm chút nữa không?', 'a: Ừ, còn sớm mà.'],
  ],
  walk: [['a: Qua kệ bên kia xem nhé.', 'b: Ừ, đi thôi.'], ['b: Ra quầy tính tiền luôn không?', 'a: Đi, đủ đồ rồi.']],
  // one of the two is marked as staff (a = staff)
  staffShelf: [
    ['a: Dạ anh/chị cần em tìm {nhóm} loại nào ạ?', 'b: Mình đang tìm loại ít ngọt.', 'a: Dạ loại này ít đường, anh/chị xem thử nhé.', 'b: Ừ, cảm ơn em.'],
    ['a: Anh/chị cần gì cứ gọi em ạ.', 'b: Ừ, mình xem thêm chút.'],
  ],
  staffCounter: [['a: Dạ em chào anh/chị, mình có thẻ thành viên chưa ạ?', 'b: Có, số điện thoại của mình đây.', 'a: Dạ em cảm ơn, mình cần túi không ạ?', 'b: Cho mình một túi.'], ['a: Dạ em gửi hóa đơn ạ. Cảm ơn anh/chị!', 'b: Cảm ơn em.']],
};
const RANK = { counter: 0, together: 1, seat: 1, walk: 2 };
const hash = (s) => [...s].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7);

/** All bubbles of a recording: [{ who, to, text, a, b }], at most two conversations at once and one per person.
 *  roleOf(id) -> 'staff' | 'customer'; reg = [x, y] of the cash register; posAt(id, t) -> [x, y] | null. */
export function converse(eps, { roleOf = () => 'customer', reg = null, posAt = () => null, scripts = TALK } = {}) {
  const busy = [], out = [], free = (ids, a, b) => { const over = busy.filter((q) => q.a < b && q.b > a); return over.length < MAX_AT_ONCE && !over.some((q) => q.ids.some((i) => ids.includes(i))); };
  for (const e of eps.filter((q) => q.kind in RANK).sort((x, y) => RANK[x.kind] - RANK[y.kind] || x.a - y.a)) {
    const staff = e.ids.filter((i) => roleOf(i) === 'staff'); let n = hash(`${e.ids}${e.a}`);
    const set = e.kind === 'counter' ? (staff.length === 1 ? 'staffCounter' : 'counter') : e.kind === 'seat' ? 'table' : e.kind === 'walk' ? 'walk' : staff.length === 1 ? 'staffShelf' : e.cat && e.cat !== 'other' ? 'shelf' : 'aisle';
    for (let t = e.a + 0.8; ;) {
      const lines = scripts[set][n++ % scripts[set].length], fit = Math.min(lines.length, Math.floor((e.b - t) / LINE_S)); if (fit < 1 || (fit < 2 && lines.length > 1)) break;
      const end = t + fit * LINE_S; if (!free(e.ids, t, end)) { t += 1; continue; }
      let [a, b] = e.ids;
      if (staff.length === 1) [a, b] = [staff[0], e.ids.find((i) => i !== staff[0])];
      else if (e.kind === 'counter' && reg) { const d = (i) => { const q = posAt(i, t); return q ? Math.hypot(q[0] - reg[0], q[1] - reg[1]) : 9; }; if (d(b) < d(a)) [a, b] = [b, a]; }
      busy.push({ ids: e.ids, a: t, b: end });
      for (let i = 0; i < fit; i++) { const m = lines[i].match(/^([ab]): (.+)$/), me = m[1] === 'a' ? a : b; out.push({ who: me, to: me === a ? b : a, text: fill(m[2], e.cat), a: t + i * LINE_S, b: t + (i + 1) * LINE_S - 0.2, set }); }
      t = end + REST_S;
    }
  }
  return out.sort((x, y) => x.a - y.a);
}
const fill = (s, cat) => s.replace('{nhóm}', cat && cat !== 'other' ? CATS[cat].name.toLowerCase() : 'món').trim();

/** What one recorded person is doing now, for the status line, the pose and where they look. eps = all episodes. */
export function doing(id, q, eps, t) {
  const mine = eps.filter((e) => e.ids.includes(id) && t >= e.a && t < e.b), pick = (k) => mine.find((e) => e.kind === k), other = (e) => e.ids.find((i) => i !== id);
  let e;
  if ((e = pick('counter'))) return { state: 'counter', text: `Ở quầy cùng ${personName(other(e))}`, short: `ở quầy với ${other(e)}`, with: other(e), since: e.a };
  if ((e = pick('till'))) return { state: 'counter', text: 'Ở quầy thu ngân', short: 'ở quầy', since: e.a };
  if ((e = pick('walk'))) return { state: 'walk', text: `Đi cùng ${personName(other(e))}`, short: `đi cùng ${other(e)}`, with: other(e), since: e.a };
  if ((e = pick('seat')) || (e = pick('sit'))) { const w = [...new Set(mine.filter((k) => k.kind === 'seat').map(other))].sort(); return { state: 'table', text: w.length ? `Ngồi cùng bàn với Người ${w.join(', ')}` : 'Ngồi ở bàn', short: 'ngồi ở bàn', with: w[0], since: e.a }; }
  if ((e = pick('together'))) return { state: 'together', text: `Đứng cạnh ${personName(other(e))}`, short: `cạnh ${other(e)}`, with: other(e), since: e.a };
  if ((e = pick('shelf'))) return { state: 'shelf', text: `Xem ${e.cat && e.cat !== 'other' ? CATS[e.cat].name.toLowerCase() : 'kệ'}`, since: e.a };
  return q && q.v >= 0.35 ? { state: 'walk', text: 'Đang đi' } : { state: 'still', text: 'Đứng yên' };
}
