# Dùng opencode agent làm nguồn lực hỗ trợ

opencode là coding agent chạy trong terminal (đã cài: `opencode v2.4.5`, `/home/linuxbrew/.linuxbrew/bin/opencode`).
Ưu điểm chính: có **model miễn phí** qua OpenCode Zen, nên có thể giao các việc phụ (viết code nhỏ, viết test,
đọc log, tóm tắt paper, thử ý tưởng) mà không tốn tiền, song song với việc chính.

## 1. Lệnh cơ bản

```bash
opencode                                  # mở TUI tương tác trong thư mục hiện tại
opencode run "<yêu cầu>"                  # chạy một lần, in kết quả rồi thoát (dùng trong script)
opencode run -m opencode/deepseek-v4.1-flash-free "<yêu cầu>"   # chọn model
opencode run -c "<yêu cầu tiếp>"          # tiếp tục session gần nhất
opencode run -f path/to/file "<yêu cầu>"  # đính kèm file (ảnh, log, ...)
opencode run --archived ...               # không làm rối danh sách session (cho script)
opencode run --auto ...                   # tự duyệt quyền — chỉ dùng khi đã hiểu rủi ro
opencode run -w <ten> ...                 # chạy trong git worktree riêng (cần repo git)
opencode models | grep free               # danh sách model miễn phí hiện có trên máy này
opencode session                          # quản lý session
```

Trong TUI: `/models` để đổi model, Tab để đổi agent (`build` sửa code, `plan` chỉ đọc/lập kế hoạch).

## 2. Model miễn phí (OpenCode Zen)

**Danh sách free thay đổi thường xuyên** (model khuyến mãi có thể biến mất). Luôn kiểm tra lại bằng
`opencode models | grep free` trước khi dùng.

### Trên máy này (`opencode models`, 2026-12-15)

| Model id | Ghi chú |
|---|---|
| `opencode/deepseek-v4.1-flash-free` | Đã test chạy OK. Theo nguồn cộng đồng: **zero-retention** → hợp với code riêng tư |
| `opencode/hy4-flash-free` | Theo nguồn cộng đồng: **zero-retention** |
| `opencode/mimo-v2.6-flash-free` | Có mặt ổn định ở nhiều danh sách gần đây |
| `opencode/nemotron-3.5-lightning-free` | Nhanh, có mặt ổn định ở nhiều danh sách |
| `opencode/nemotron-3.5-super-vl-free` | **VL = đọc được ảnh** → hữu ích để xem frame camera / ảnh layout output |
| `opencode/muse-ember-1.1-free` | |
| `opencode/flint-v1.1-free` | |
| `opencode/iceman-free` | |
| `opencode/subq-savant-1.4-free` | |
| `opencode/tidepool-alpha-free` | Bản alpha, có thể không ổn định |

### Trên web (tham khảo, các nguồn không khớp nhau)
Các trang tổng hợp (11/2026–12/2026) còn nhắc tới: Big Pickle, GLM-5.3-Flash, MiniMax M3.1 Flash, Jev 1.13,
Nemotron 3 Ultra, MiMo-V2.5, LongCat 2.5 Preview, Ling 3.0 Flash. Những model này **không** có trong danh sách
free trên máy này lúc ghi chú → có thể đã hết free hoặc cần cập nhật opencode (`opencode upgrade`).

Nguồn: [OpenCode Zen docs](https://dev.opencode.ai/docs/zen/),
[betterclaw: free models list, limits, data use](https://www.betterclaw.io/blog/opencode-free-models),
[freeinference.dev](https://freeinference.dev/providers/opencode-zen/),
[freetokens.fyi](https://freetokens.fyi/channels/opencode-zen).

### Lưu ý dữ liệu
- Một số model free có thể **dùng prompt để huấn luyện**; số khác zero-retention. Với code/dữ liệu riêng tư
  ưu tiên `deepseek-v4.1-flash-free` hoặc `hy4-flash-free` (kiểm tra lại chính sách trên docs Zen).
- Không đưa API key, mật khẩu, private key, `credentials.txt` vào prompt hay file đính kèm.
- Model free có rate limit; gặp lỗi 429 thì đổi model hoặc chờ.

## 3. Cách dùng trong project layout-building

Gợi ý chia việc: agent chính (Claude Code) lo kiến trúc và việc khó; opencode + model free lo việc phụ, lặp nhiều.

```bash
cd ~/code/layout-building
M=opencode/deepseek-v4.1-flash-free

# Viết thêm test / sửa lỗi nhỏ
opencode run -m $M "Viết thêm pytest cho camera2d.layout.birdseye với điểm không hợp lệ"

# Đọc log chạy trên Kaggle
pipeline/scripts/kaggle_run.sh log > /tmp/run.log
opencode run -m $M -f /tmp/run.log "Giải thích lỗi trong log này và đề xuất cách sửa"

# Xem ảnh output bằng model VL
opencode run -m opencode/nemotron-3.5-super-vl-free -f data/output/<frame>_layout.png \
  "Layout 2D này có hợp lý không? Các đường tường có bị đứt/nhiễu không?"

# Tìm hiểu hướng tiếp theo (chế độ chỉ đọc)
opencode run --agent plan -m $M "Đề xuất cách thêm monocular depth (Depth Anything) vào pipeline layout.py"
```

### Kết hợp với Kaggle
- opencode chạy trên **máy cá nhân** (nhẹ, chỉ gọi API) — không cần cài trên Kaggle.
- Quy trình: sửa code (tự làm / Claude / opencode) → `pipeline/scripts/kaggle_push.sh` → `pipeline/scripts/kaggle_run.sh ...`
  → `pipeline/scripts/kaggle_pull.sh` → nhờ model VL nhận xét ảnh output.
- Có thể cài opencode trên Kaggle qua SSH nếu muốn agent tự chạy lệnh ở đó, nhưng session Kaggle mất sau ~12h
  nên phải cài lại mỗi lần.

## 4. Nên / không nên

| Nên | Không nên |
|---|---|
| Giao việc nhỏ, rõ ràng, dễ kiểm tra (test, refactor nhỏ, giải thích log) | Giao thay đổi lớn không review |
| Dùng `--agent plan` khi chỉ cần ý kiến | Dùng `--auto` ở thư mục có dữ liệu quan trọng |
| Review diff trước khi giữ thay đổi (nên `git init` project) | Tin tuyệt đối vào model free cho phần thuật toán chính |
| Kiểm tra lại danh sách free định kỳ | Gửi dữ liệu riêng tư cho model có thể dùng prompt để train |
