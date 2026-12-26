# AGENTS.md — đọc trước khi làm việc với folder này

Áp dụng cho mọi người và mọi agent (Claude Code, opencode, Codex, ...).

Project: tạo layout 2D (top-down / floor plan) từ ảnh camera, phục vụ Retail Analytics: bản đồ vector tỷ lệ mét với 4 nhóm
đối tượng (`shelf`, `checkout`, `portal`, `zone_x`) trên nền ranh giới cửa hàng + không gian đi lại; **không** tái dựng nội thất
hay kiến trúc chi tiết. Nguyên tắc: đơn giản về ngữ nghĩa, chính xác về hình học, đầy đủ cho phân tích hành vi
([docs/decision.md](docs/decision.md)). Chi tiết code: [README.md](README.md).

Cấu trúc: `pipeline/` (Python: camera → bản đồ, track người; script Colab/Kaggle ở `pipeline/scripts/`), `viewer/` (trang three.js),
`scripts/` + `tests/` ở gốc (công cụ cho agent). Test: `python3 -m pytest -q` ở gốc repo, `npm test` trong `viewer/`.
Repo gốc từ 2026-12-24; `camera-2d-layout` là bản cũ, chỉ giữ lịch sử và `data/`.

## Bắt buộc khi bắt đầu mỗi phiên làm việc

1. Chạy `scripts/check_env.sh` và báo kết quả cho người dùng:
   - **Colab CLI**: đã cài chưa, còn máy nào đang mở không (máy mở tốn compute unit: hỏi người dùng rồi `colab stop`),
     còn bao nhiêu compute unit.
   - **Kaggle**: SSH `kaggle` có kết nối được không (nếu có: CPU/GPU, project đã push chưa). Kaggle khó bật nên
     thường sẽ `[FAIL]`: đó là bình thường, không phải lỗi.
   - **opencode**: đã cài chưa, các model free hiện có.
2. Nếu Kaggle `[FAIL]`: không làm gì, **không** tự sửa tunnel/`~/.ssh/config` và không nhắc đi nhắc lại. Kaggle do người dùng
   tự bật khi họ muốn (hướng dẫn: [pipeline/docs/kaggle-ssh-guide.md](pipeline/docs/kaggle-ssh-guide.md), `setKaggle <host>`).
3. Đọc bộ nhớ dự án bằng AKAI (mục dưới): `python3 "${AKAI_HOME:-$HOME/code/AKAI}/tools/akai/akai.py" prime --root . --text`.
   Máy không có AKAI thì bỏ qua, đọc thẳng `notes/*.md` và `.akai/progress.md`.

## Bộ nhớ dự án (AKAI)

`notes/` giữ các quyết định, sự thật và quy ước còn hiệu lực, có trích nguồn; `.akai/` giữ task và nhật ký phiên. Lý do đầy đủ vẫn nằm ở
[docs/decision.md](docs/decision.md), số đo chi tiết ở [pipeline/docs/progress.md](pipeline/docs/progress.md). Chạy ở gốc repo,
`akai` dưới đây là `python3 "${AKAI_HOME:-$HOME/code/AKAI}/tools/akai/akai.py"`:

- **Hỏi về dự án**: `akai ask "<key>" --root .` (key có trong kết quả `prime`, ví dụ `shelf.rule`). Note viết bằng tiếng Anh và `ask` chỉ khớp từ,
  nên câu hỏi tiếng Việt thường không ra: hãy hỏi bằng key. Khi `answer` là null thì chưa có câu trả lời, chỉ có ứng viên để hỏi lại bằng key;
  không có note phù hợp thì nói rõ là không có, không đoán. Luôn nêu các `caveats`.
- **Khi có quyết định mới**: vẫn ghi `docs/decision.md`, rồi `akai add` (key mới) hoặc `akai supersede <id>` (thay note cũ), kèm `--source file:<đường dẫn>`.
  Ngưỡng nằm trong code thì trích file code. Không xoá note cũ, không ghi secret.
- **`SOURCE-STALE`**: file nguồn đã đổi. Đọc lại note; còn đúng thì `akai refresh <id> --root .`, sai thì `supersede`. Không refresh khi chưa đọc.
- **Cuối phiên**: `akai task set <id> --status done --root .` chỉ sau khi đã kiểm chứng; `akai progress log --done "..." --failed "..." --next "..." --root .`;
  `akai lint --root . --strict --text` phải sạch. Người dùng duyệt `notes/` qua `git diff` trước khi commit.
- **Đang dùng thử AKAI**: ghi vào `--failed` khi `ask` không ra note có thật, `SOURCE-STALE` báo thừa, hoặc hai agent ghi đè nhau.
- agy và opencode chạy trong bwrap (ẩn `$HOME`) nên không gọi được AKAI: agent chính tự đưa nội dung note cần thiết vào prompt.

## Quy tắc chạy

- **Tính toán nặng chạy trên Colab (qua Colab CLI, xem mục Colab bên dưới) hoặc Kaggle**, không chạy trên máy cá nhân
  (4GB RAM, GTX 1650). Máy cá nhân chỉ: chụp camera (`python -m camera2d.capture` trong `pipeline/`), sửa code, test nhẹ (`pytest`).
- **Mặc định dùng Colab.** Kaggle khó bật: **chỉ người dùng quyết định và kích hoạt** (agent không tự đề nghị bật, không tự
  dựng lại tunnel). Khi `check_env.sh` thấy Kaggle `[OK]` (người dùng đã bật), **dùng Kaggle liên tục** cho tính toán trong
  phiên đó (đừng tắt hay bỏ phiên Kaggle vì nó khó bật lại). CPU Kaggle miễn phí có thể dùng cho việc CPU, nhưng cũng
  chỉ khi người dùng chọn.
- Mặc định dùng **CPU**, chỉ bật GPU (T4) khi thật sự cần (SAM 3, FlexGlue). Tắt máy Colab ngay khi xong.
- Quy trình Kaggle: `pipeline/scripts/kaggle_push.sh` → `pipeline/scripts/kaggle_run.sh <lệnh>` → `pipeline/scripts/kaggle_run.sh log` →
  `pipeline/scripts/kaggle_pull.sh`. Session mất sau ~12h (kéo kết quả về trước đó), GPU giới hạn ~30h/tuần.

## Dữ liệu và quick test

- **Không tải dataset (NVIDIA PhysicalAI-SmartSpaces, video, ground_truth, depth) về máy cá nhân.**
  Chỉ tải trên Kaggle hoặc Colab. Được phép đọc metadata (danh sách file, `calibration.json` nhỏ) để xem cấu trúc.
- **Colab: dùng Colab CLI chính thức** (`google-colab-cli`, lệnh `colab`; cài bằng `uv tool install google-colab-cli`, đã
  đăng nhập). Không điều khiển Colab bằng chuột hay chụp màn hình. Kết quả kiểm chứng: [pipeline/docs/progress.md](pipeline/docs/progress.md)
  (mục "Colab CLI").
  1. **Tạo máy và đưa code lên**: `colab new -s <tên> [--gpu T4]` (bỏ cờ = CPU); `tar czf src_cli.tar.gz -C pipeline src` rồi
     `colab upload -s <tên> src_cli.tar.gz /content/src_cli.tar.gz`. Giữ **một máy cho cả đợt thử** để đỡ phải cấp quyền lại.
  2. **Mount Drive** (`colab drivemount -s <tên>`): mỗi máy mới cần người dùng cấp quyền một lần (dùng được cả trên điện thoại).
     - Chạy nền: `(sleep 100; echo) | BROWSER=true timeout 290 colab drivemount -s <tên> > dm.log 2>&1 &`. CLI mở trang
       cấp quyền trong trình duyệt mặc định mà người dùng không thấy; Enter phải tới trong ~2 phút nên nạp sẵn bằng sleep.
     - Đọc link `https://accounts.google.com/...` từ `dm.log`, **dán vào tin nhắn trả lời dạng link bấm được**. Người dùng
       mở link, chọn đúng tài khoản, bấm "Tiếp tục" / "Cho phép", rồi nhắn "Đã bấm". Link chỉ dùng cho đúng máy đó.
       Người dùng ngồi ở máy tính thì có thể mở thêm link trong khung Browser của app (`show_pane preview`).
     - Đọc `dm.log` tìm "Mounted at /content/drive". Nếu "mount failed" / "Connection was lost" (bấm trễ): chạy lại
       `echo | colab drivemount -s <tên>` một lần, quyền đã lưu nên không phải bấm lại. Agent không tự bấm nút cấp quyền.
  3. **Chạy job**: upload script rồi chạy nền qua `colab exec` (`subprocess.Popen("nohup bash x.sh > /content/x.log 2>&1 &")`),
     sau đó đọc đuôi log bằng `colab exec`. `colab exec` có read timeout 10 s khi kernel bận, và có thể báo "Connection was
     lost" lúc GPU chạy nặng: máy vẫn sống, chạy lại lệnh đọc log. Script mẫu (đặt `SCENE=retail_N`):
     - `pipeline/scripts/colab_scene_cpu.sh`: map từ cache (CPU): shelf_points, homography, furniture, vectorize, evaluate, zones;
     - `pipeline/scripts/colab_sam3_t4.sh`: SAM 3 trên T4, offline, không token (cần `pip install -q -U transformers accelerate`);
     - `pipeline/scripts/colab_flexglue_t4.sh`: FlexGlue refine trên T4 (tự cài LightGlue/FlexGlue từ GitHub).
  4. **Lấy kết quả và tắt máy**: `colab download` chỉ cho file kết quả nhỏ (json/png). Xong thì `colab stop -s <tên>`, rồi kiểm
     tra `colab sessions` và `colab usage` (compute unit còn lại).
  - **Token HF**: SAM 3 (`facebook/sam3`, có khoá) đã được lưu ở `MyDrive/c2d_results/hf_weights/sam3`; máy CLI dùng
    `C2D_SAM3=<đường dẫn đó> HF_HUB_OFFLINE=1` nên **không cần token**. Token chỉ nằm trong Colab Secrets và chỉ dùng một lần
    trong notebook runner (`c2d_dlsam3.sh`) để tải trọng số về Drive; **không bao giờ ghi token vào file, prompt, log hay
    lịch sử lệnh**. FlexGlue tải từ GitHub; backend `gsam2` cũng không cần token.
  - **Dự phòng khi CLI hỏng**: job worker qua Drive ([pipeline/docs/specs/spec_colab_worker.md](pipeline/docs/specs/spec_colab_worker.md)): người dùng mở
    `c2d_runner.ipynb`, mount Drive, chạy `c2d_worker_start.sh`; agent thả job vào `MyDrive/c2d_jobs/inbox/<id>.sh`, đọc
    `c2d_jobs/status.json` (cũ hơn 3 phút = runtime chết); dừng bằng file `STOP`.
  - Không in biến môi trường / secret vào log. Không dùng tunnel (ngrok...) vào Colab. Thư mục `c2d_jobs` để private.

## Dùng opencode agent làm nguồn lực phụ

Xem [docs/opencode-agent.md](docs/opencode-agent.md). Tóm tắt:
- Giao việc nhỏ, dễ kiểm tra cho opencode với model free:
  `opencode run --archived -m opencode/deepseek-v4.1-flash-free "<yêu cầu>"`
  (viết test, refactor nhỏ, giải thích log Kaggle, tóm tắt tài liệu).
- Xem/nhận xét ảnh output: `-m opencode/nemotron-3.5-super-vl-free -f <ảnh>`.
- Danh sách model free thay đổi: kiểm tra `opencode models | grep free` (đã có trong `check_env.sh`).
- Luôn review kết quả của opencode trước khi giữ. Không gửi key/mật khẩu/dữ liệu riêng tư.

## Bảo mật

- Không bao giờ upload private key, không ghi mật khẩu vào file hay prompt.
- **Token Hugging Face** (`HF_TOKEN`) chỉ nằm trong Colab Secrets: không ghi vào file, prompt, log hay lịch sử lệnh (mục Colab nói cách tránh cần token).
- Không commit `data/raw`, `data/output` (đã có trong `.gitignore`).
