---
description: Giao task code có phạm vi cho Antigravity (agy), model chọn theo quota, rồi review diff
argument-hint: "<task> (nêu file được sửa)"
allowed-tools: Bash(agy usage:*), Bash(scripts/agy_code.sh:*), Bash(git status:*), Bash(git diff:*), Bash(python3 -m pytest:*), Read
---
Giao cho Antigravity task: $ARGUMENTS

1. `git status --porcelain` phải sạch; nếu không, hỏi người dùng có commit trước không (không tự commit thay đổi
   của người khác).
2. Chạy `agy usage`, tóm tắt một dòng quota.
3. Tự đọc code liên quan, chốt interface/chữ ký hàm, rồi gọi
   `AGY_SCOPE="<đường dẫn repo-relative được sửa>" scripts/agy_code.sh "<prompt>"` (`AGY_MODEL` để trống = auto).
   Prompt có đủ 4 phần: mục tiêu; tệp được sửa/tạo (khớp AGY_SCOPE); ràng buộc/convention; tiêu chí nghiệm thu.
   Dặn agy không chạy lệnh shell trừ những lệnh đã thêm vào `AGY_ALLOW`. Không đưa secret vào prompt.
4. Sau khi chạy (bắt buộc): đọc toàn bộ `git diff` + file mới, chạy `python3 -m pytest -q`.
   Đạt → báo người dùng, giữ lại (commit khi người dùng đồng ý). Sai → sửa nhỏ, hoặc bỏ thay đổi của agy;
   không giao lại cùng task quá 2 vòng. Exit code: xem mục agy trong CLAUDE.md.
