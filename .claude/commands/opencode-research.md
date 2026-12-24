---
description: Nhờ opencode (model free) web search và gom nguồn; Claude tự phân tích
argument-hint: "<chủ đề cần tìm nguồn>"
allowed-tools: Bash(opencode run:*), Bash(opencode models:*)
---
Thu thập nguồn bằng opencode cho chủ đề: $ARGUMENTS

1. `opencode models | grep free` để lấy danh sách model free hiện có (không cần kiểm tra usage). Mặc định
   `opencode/deepseek-v4.1-flash-free`; nếu không còn trong danh sách thì chọn model free khác, ưu tiên
   zero-retention (`hy4-flash-free`); ảnh thì `nemotron-3.5-super-vl-free`.
2. `opencode run --archived -m <model> "<yêu cầu>"`: chỉ giao **web search + gom nguồn** (link, trích dẫn ngắn,
   năm, ý chính). Không giao viết code hay kết luận thiết kế. Không gửi key/mật khẩu/dữ liệu riêng tư.
3. Claude tự đọc nguồn quan trọng, kiểm chứng và tổng hợp ý tưởng; ghi nguồn đã dùng.
