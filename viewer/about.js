// "Cách hoạt động": what is measured and what is illustration, in one picture; and the guided tour.
const ROW = [['6 camera', 'video cùng một lúc'], ['AI nhận người', 'từng khung hình'], ['Ghép một người', 'qua mọi camera'], ['Bản đồ mét', 'ai, ở đâu, lúc nào'], ['Phân tích', 'kệ, quầy, đường đi']];
const box = (x, y, [t, s], cls = '') => `<g class="nd ${cls}"><rect x="${x}" y="${y}" width="160" height="72" rx="8"/><text x="${x + 80}" y="${y + 33}" class="t">${t}</text><text x="${x + 80}" y="${y + 53}" class="s">${s}</text></g>`;
export function howItWorks(motion, cams = 6) {
  const m = motion ? `Lệch thường gặp ${Math.round(motion.error_m_median * 100)} cm` : 'tọa độ thật của cửa hàng';
  const svg = `<svg viewBox="0 0 960 328" role="img" aria-labelledby="how-title how-desc"><title id="how-title">Từ camera tới bản đồ</title><desc id="how-desc">Video của ${cams} camera cho ra vị trí từng người trên bản đồ mét. Phân tích và tương tác được tính từ bản đồ. Lời thoại là minh họa.</desc>
<defs><marker id="how-a" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="8" markerHeight="8" orient="auto"><path d="M0 0L8 4L0 8z"/></marker></defs>
<g class="ar"><path d="M184 84H210"/><path d="M372 84H398"/><path d="M560 84H586"/><path d="M748 84H774"/><path d="M104 120V244a8 8 0 0 0 8 8H210"/><path d="M372 252H472a8 8 0 0 0 8-8V176a8 8 0 0 1 8-8H620a8 8 0 0 0 8-8V122"/><path d="M708 120V214"/><path d="M748 252H774" class="dash"/></g>
${ROW.map((r, i) => box(24 + i * 188, 48, i === 3 ? ['Bản đồ mét', m] : i ? r : [`${cams} camera`, r[1]], i === 3 ? 'focal' : '')).join('')}${box(212, 216, ['Kệ, quầy, tường', 'đo từ chính camera'])}${box(588, 216, ['Tương tác', 'đứng cạnh, đi cùng'])}${box(776, 216, ['Lời thoại', 'viết mẫu theo ngữ cảnh'], 'dash')}
</svg>`;
  return `<header><h2 id="how-h">Cách hoạt động</h2><button class="btn square" id="how-x" aria-label="Đóng"><span data-icon="x"></span></button></header><div class="how-pic">${svg}</div>
<div class="how-two"><section><h3>Đo từ video</h3><p>Vị trí từng người, đang đi hay đứng, đứng trước kệ nào, có ai ở cạnh, ở quầy bao lâu. Nét liền trong hình.</p></section><section><h3>Minh họa</h3><p>Lời thoại, nhóm hàng trên kệ, nhà phố và kho. Video không có tiếng, nên bản đồ không biết người ta nói gì. Nét đứt trong hình.</p></section></div>`;
}
