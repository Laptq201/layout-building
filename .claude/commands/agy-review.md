---
description: Nhờ Antigravity (agy) phản biện chỉ-đọc, model chọn theo quota
argument-hint: "<câu hỏi phản biện: file/hàm cần xem, điều cần soi>"
allowed-tools: Bash(agy usage:*), Bash(scripts/agy_review.sh:*), Read
---
Phản biện bằng Antigravity cho yêu cầu: $ARGUMENTS

1. Chạy `agy usage` và tóm tắt một dòng quota còn lại (Gemini / Claude-GPT, weekly + 5h).
2. Gọi `scripts/agy_review.sh "<prompt>"` (để `AGY_MODEL` trống = `auto`: router chọn model theo quota;
   chỉ đặt `AGY_MODEL` nếu người dùng chỉ định). Prompt phải nêu rõ file/hàm cần đọc, câu hỏi cụ thể, giới hạn
   số ý, và **dặn agy không ghi file, không chạy lệnh, không đọc ngoài repo** — ở headless, một tool bị từ chối
   sẽ huỷ cả lượt. Không đưa key/mật khẩu/dữ liệu riêng tư vào prompt.
3. Đọc kết quả với thái độ kiểm chứng: tự xác minh từng ý trong code trước khi tiếp thu; báo người dùng ý nào
   đúng/sai/chưa rõ, kèm model đã dùng (dòng `agy-route:`).
