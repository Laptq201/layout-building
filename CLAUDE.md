@AGENTS.md

Claude Code: hook SessionStart (`.claude/settings.json`) tự chạy `scripts/check_env.sh` khi mở session;
kết quả có trong context — tóm tắt trạng thái Colab CLI + Kaggle + opencode cho người dùng ở câu trả lời đầu tiên.

## Cộng tác với Antigravity (`agy`) — chỉ dành cho Claude

Claude là tech lead, chịu trách nhiệm cuối. Chỉ gọi agy qua 2 script, không gọi `agy` trực tiếp,
không bao giờ dùng `--dangerously-skip-permissions`. Cả 2 script chạy agy trong `bwrap`: hệ thống file
chỉ đọc, `$HOME` bị ẩn (trừ `~/.gemini`), env bị xoá, `/run` bị ẩn, D-Bus chỉ tới keyring (qua
`xdg-dbus-proxy`), PID/IPC riêng. Cờ `--sandbox` của agy không chặn ghi file ra ngoài — đã kiểm tra. Log ở
`~/.local/state/agy_logs/`. Còn mở: mạng (agy cần API).

1. **Phản biện — `scripts/agy_review.sh "<prompt>"`** (repo chỉ đọc, `--mode plan`, 300 s). Dùng trước thay đổi kiến trúc lớn hoặc để cross-check logic vừa viết.
   Chỉ nhận điểm có căn cứ kỹ thuật, tự kiểm chứng lại.
2. **Giao code — `scripts/agy_code.sh "<prompt>"`** (`--mode accept-edits`, 600 s). Chỉ ghi được các đường dẫn trong `AGY_SCOPE`
   (bắt buộc); `.git`, `scripts/`, `pipeline/scripts/`, `AGENTS.md`, `CLAUDE.md`, `.claude/`, `.mcp.json`... luôn chỉ đọc.
   Lệnh shell bị chặn trừ các lệnh khai báo chính xác trong `AGY_ALLOW` (mặc định không có; Claude tự chạy test sau).
   - Trước khi gọi: working tree sạch (commit trước), khoanh phạm vi bằng `AGY_SCOPE="pipeline/src/... pipeline/tests/..."`.
   - Prompt phải có 4 phần: mục tiêu; tệp được sửa/tạo (cấm tệp khác); ràng buộc/convention; tiêu chí
     nghiệm thu (lệnh test phải pass).
   - Sau khi gọi (bắt buộc): đọc toàn bộ `git diff`, chạy `python3 -m pytest -q`. Đạt → giữ/tinh chỉnh
     rồi commit. Sai → `git checkout -- . && git clean -fd -- <tệp mới>`. Không giao lại cùng task quá 2 vòng.
   - Exit code: 1 tree bẩn, 2 thiếu prompt, 3 sửa ngoài `AGY_SCOPE`, 4 prompt chứa secret, 5 thiếu bwrap, 7 thư mục log là symlink, 8 hết quota, 9 không đọc được usage.
- **Chọn model**: mặc định `AGY_MODEL=auto` — script gọi `agy usage --json` rồi `scripts/agy_route.py` chọn theo
  quota còn lại (min của weekly/5h mỗi nhóm): Gemini ≥ 30% → `gemini-4-neon-high` (review) / `gemini-4-carbon-medium`
  (code); nếu không, nhóm Claude/GPT ≥ 15% → `claude-sonnet-5-5-high|medium`; nếu không, Gemini ≥ 5% → bản `-low`;
  hết → exit 8. **Dùng quota sắp được làm mới trước**: nhóm nào có weekly reset trong ≤ 24 h thì ngưỡng chính hạ còn 10%
  (`AGY_ROUTE_SOON_H`, `AGY_ROUTE_MIN_SOON`), vì phần dư sắp hết hạn dù không dùng. Đặt `AGY_MODEL=<id>` (xem `agy models`) để bỏ qua router.
- **Slash command**: `/agy-review <câu hỏi>`, `/agy-code <task>` (luôn xem `agy usage` trước), `/opencode-research
  <chủ đề>` (opencode chỉ web search + gom nguồn; không cần xem usage, chỉ `opencode models | grep free`).
- Headless agy: một tool bị từ chối (ghi file ở review, đọc ngoài repo, lệnh shell chưa allow) **huỷ cả lượt** →
  prompt phải dặn rõ không làm những việc đó.
- Chạy song song nhiều task code: dùng `git worktree` riêng, không chung thư mục.
- Không đưa key, mật khẩu, dữ liệu riêng tư vào prompt.
- Quy tắc giao code: xem mục "Phân bổ việc theo quota" bên dưới (thay quy tắc cũ "code giao Haiku").

## Phân bổ việc theo quota (từ 2026-12-18: quota Claude Code sắp hết)

Claude giữ phần đắt về suy luận, giao phần còn lại đi. Thứ tự ưu tiên cho mỗi loại việc:

| Việc | 1st | 2nd | Cuối cùng |
|---|---|---|---|
| Viết code / test theo spec rõ | `agy_code.sh` (router tự chọn model) | opencode free (task nhỏ, 1–2 file) | Haiku subagent |
| Phản biện / cross-check logic | `agy_review.sh` | opencode free | Claude tự xem |
| Web search, gom nguồn | opencode free | — | — |
| Xem/nhận xét ảnh output | opencode `nemotron-3.5-super-vl-free` | Claude | — |
| Spec, chẩn đoán, review diff, pytest, chạy Colab | Claude | — | — |

- Đầu mỗi task code: chạy `agy usage --json` (rẻ). Nếu agy exit 8 (hết quota) → opencode → Haiku.
- opencode chỉ qua `scripts/opencode_run.sh` (bwrap: `$HOME` ẩn, env xoá, không secret trong prompt), chọn model free theo vai trò
  và tự đổi model nếu cái ưu tiên đã biến mất khỏi `opencode models`:
  - `OC_ROLE=code OC_SCOPE="<đường dẫn>" scripts/opencode_run.sh "<prompt 4 phần như agy>"`: repo chỉ đọc trừ `OC_SCOPE`
    (bắt buộc, tồn tại, không `scripts/`/`pipeline/scripts/`/`.git`/`AGENTS.md`/`CLAUDE.md`/`.claude`), tree phải sạch; task nhỏ 1–3 file.
    Sau đó vẫn bắt buộc đọc `git diff` + `pytest`, sai thì `git checkout -- .`.
  - `OC_ROLE=research`: web search + gom nguồn, **không mount repo**. `OC_ROLE=vision OC_IMAGE=<ảnh>`: nhận xét ảnh output.
  - `OC_MODEL=opencode/<id>` để bỏ qua bộ chọn. Exit: 1 tree bẩn, 2 dùng sai, 3 sửa ngoài scope, 4 secret, 5 thiếu bwrap, 6 không có model.
- Colab: dùng `colab` CLI (AGENTS.md, mục Colab); không điều khiển bằng chuột. Trình duyệt chỉ để người dùng bấm cấp quyền Drive (mở link trong khung Browser). Job worker qua Drive là dự phòng.
- Claude tiết kiệm token: đọc diff theo `--stat` trước rồi chỉ phần cần; chờ job dài bằng một lần sleep dài thay
  vì poll nhiều; ít screenshot (dùng `find`/text); tóm tắt ngắn.

## MCP `agent-router` (giao việc nền, chạy trong bwrap)

Server `agent-router` (repo `~/code/agent-router`, đăng ký ở `.mcp.json`) giao việc code nền cho opencode (free) và agy theo quota.
Nó chạy mỗi CLI trong bwrap cùng profile với `scripts/agy_*.sh` / `opencode_run.sh` ($HOME ẩn, env xoá, hệ thống file chỉ đọc,
chỉ worktree riêng ghi được); không có đường chạy ngoài hộp. Adapter `claude` bị tắt (cần đăng nhập `~/.claude`).

- `delegate_task(prompt, task_type, target_files, repo_path, allow_edits)` → `job_id` ngay; `check_job(job_id)` → trạng thái, `diff_stat`, `patch_path`;
  `get_router_status()` → hạn mức, cooldown.
- Dùng cho việc tự chứa, rõ phạm vi (test, refactor nhỏ, boilerplate). Prompt vẫn phải có 4 phần và dặn "NO terminal"; không đưa secret.
- Quy tắc cũ vẫn áp dụng: đọc toàn bộ patch (`patch_path`) và `git diff` sau khi áp dụng, chạy `python3 -m pytest -q`, sai thì bỏ patch.
  Không áp patch vào `scripts/`, `pipeline/scripts/`, `AGENTS.md`, `CLAUDE.md`, `.claude/`. Repo phải có commit (worktree tách từ HEAD).
- Việc nhạy cảm (đụng Colab, secret, `scripts/`) vẫn do Claude làm; hạn mức agy xem `get_router_status()` hoặc `agy usage --json`.
