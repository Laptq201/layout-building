// What the people of the store do, as data: change the numbers and the words here (or live in the page).
export const DEFAULT_RULES = {
  slowMps: 0.35, shelfReachM: 1.0,                                         // "standing at a shelf"
  greet: { on: true, radiusM: 4, forS: 2.5 },
  approach: { on: true, dwellS: 6, standM: 0.9, cooldownS: 60, leaveM: 2.2 },
  consult: { on: true, lineS: 3.2 },
  offer: { on: true },
  restock: { on: true, idleS: 6, workS: 7 },
  observe: { on: true, nearM: 1.3, forS: 4 },
  walkMps: { staff: 1.15, customer: 0.85 },
};
export const GREETINGS = ['Dạ, em chào anh/chị ạ!', 'Chào anh/chị, mời anh/chị xem hàng ạ.', 'Em chào anh/chị, cần gì cứ gọi em nhé!'];
// Sample words, to be approved by the brand: no prices, no promotions, no health claims, nothing about infant formula.
export const DEFAULT_SCRIPTS = [
  { id: 'family', cats: ['fresh'], title: 'Sữa tươi cho gia đình', lines: [
    { who: 'staff', text: 'Dạ anh/chị đang tìm sữa cho cả nhà mình dùng ạ?' },
    { who: 'customer', text: 'Ừ, nhà mình bốn người, uống mỗi ngày.' },
    { who: 'staff', text: 'Vậy anh/chị xem thử sữa tươi Vinamilk loại hộp lớn, rót cho cả nhà rất tiện.', action: 'offer' },
    { who: 'customer', text: 'Loại này có không đường không em?' },
    { who: 'staff', text: 'Dạ có ạ, anh/chị xem trên mặt hộp có ghi rõ không đường, ít đường hay có đường.' } ] },
  { id: 'lowsugar', cats: ['fresh'], title: 'Ít đường', lines: [
    { who: 'staff', text: 'Dạ anh/chị cần em tìm giúp loại nào không ạ?' },
    { who: 'customer', text: 'Mình muốn loại ít ngọt.' },
    { who: 'staff', text: 'Dạ, bên em có loại không đường và ít đường ở kệ này ạ.' },
    { who: 'staff', text: 'Em gửi anh/chị hộp này xem thử bảng thành phần ở mặt sau nhé.', action: 'offer' },
    { who: 'customer', text: 'Cảm ơn em, để mình xem.' } ] },
  { id: 'breakfast', cats: ['yogurt', 'drinkyo'], title: 'Bữa sáng nhanh', lines: [
    { who: 'staff', text: 'Anh/chị đang chọn đồ cho bữa sáng ạ?' },
    { who: 'customer', text: 'Đúng rồi, sáng nào cũng vội.' },
    { who: 'staff', text: 'Vậy hộp sữa nhỏ mang theo là gọn nhất, em đưa anh/chị xem ạ.', action: 'offer' },
    { who: 'staff', text: 'Thêm hũ sữa chua Vinamilk nữa là đủ một bữa nhẹ buổi sáng.' },
    { who: 'customer', text: 'Hay đó, cho mình lấy cả hai.' } ] },
  // for every other section; {nhóm} = what that part of the shelf sells
  { id: 'any', cats: null, title: 'Hỏi chung', lines: [
    { who: 'staff', text: 'Dạ khu này là {nhóm}, anh/chị cần em tìm giúp loại nào không ạ?' },
    { who: 'customer', text: 'Mình đang xem thử thôi.' },
    { who: 'staff', text: 'Dạ anh/chị cứ xem thoải mái, cần gì gọi em nhé.' } ] },
];
/** Staged people are numbered NV1, K1; people a tracker numbered are just numbers. */
export const personName = (id) => { const m = /^(NV|K)(\d+)$/.exec(id); return m ? `${m[1] === 'NV' ? 'Nhân viên' : 'Khách'} ${m[2]}` : `Người ${id}`; };
