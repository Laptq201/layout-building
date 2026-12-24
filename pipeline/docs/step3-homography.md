# Step 3 — chiếu xuống mặt sàn chung (bird's-eye view)

Code: [calibration.py](../src/camera2d/calibration.py), [homography.py](../src/camera2d/homography.py).

## Cách làm

- `calibration.json` của NVIDIA: `cameraMatrix` = K[R|t], hệ toạ độ thế giới tính bằng **mét**, trục Z hướng lên,
  camera cao khoảng 2.5–3 m. Mặt sàn Z=0 nên có homography `G = P[:, [0,1,3]]` (sàn → ảnh).
  Trường `homography` trong file là ánh xạ khác (có lẽ sang map.png), không dùng.
- Chỉ chiếu những gì **nằm trên sàn**: mask sàn và đường chân vật cản/tường chạm sàn (từ bước 2).
  Không chiếu mask kệ: vật cao 2 m chiếu xuống Z=0 sẽ bị kéo dài ra xa camera.
- Lưới bản đồ mặc định 1 px = 1 cm. Bỏ phần sàn xa hơn `--max-range` (25 m) tính từ camera.
- Đường chân vật được chiếu từng điểm (forward splat). Nếu warp ngược thì sẽ mất các đường mảnh 1 px.

```bash
python -m camera2d.homography --seg data/output/seg_gsam2_v4 \
    --calib data/hf/MTMC_Tracking_2026/test/Warehouse_027/calibration.json --out data/output/bev
```

Kết quả cho mỗi scene, trong `data/output/bev/<scene>/`:
- `bev.npz`: các lớp `floor_votes`, `seen`, `obstacle_contact`, `wall_contact`, cùng `x0, y1, cm_per_px`.
- `bev_texture.png`: ảnh nền chiếu xuống sàn rồi lấy trung bình.
- `map.png`: bản đồ màu.
- `report.json`: thống kê, xem mục đo độ khớp bên dưới.

## Đo độ khớp giữa camera (thay cho Layer 1)

Với mỗi cặp camera cùng thấy ≥ 1 m² sàn, tính độ lệch giữa hai ảnh chiếu bằng **phase correlation**
trên ảnh cạnh, trong vùng sàn chung đã thu hẹp vào 25 cm. Thu hẹp để loại chân tường và chân kệ: chúng có
chiều cao nên mỗi camera chiếu ra một chỗ khác (thị sai).
- `shift_cm`: độ lệch. `response` (0–1): độ tin cậy, chỉ tin khi ≥ ~0.3. Sàn trơn thì response ≈ 0.
- Test tổng hợp: dựng sai camera 30 cm thì đo được ~30 cm; dựng đúng thì ~0.
  Thử NCC trước đó nhưng bỏ vì trên sàn thật nó luôn ≈ 0.

## Kết quả (Colab, mask gsam2 lần 4)

**Warehouse_008** (train, 4 camera 0/3/7/10), bản đồ 22.5 × 22.0 m. Mọi cặp camera lệch **≤ 1.8 cm**
(response 0.31–0.69). Nhìn ảnh: viền ô kẻ và vạch sàn vẫn liền một nét ở vùng nhiều camera cùng thấy.
Calibration dùng thẳng được.

**Warehouse_027** (test, 7 camera), bản đồ 24.4 × 23.2 m, ghép thành hành lang hình chữ L.
- Sàn trơn nên đa số cặp có response < 0.25, không kết luận được. Xem trực tiếp các cặp 0002/0004 và
  0002/0006: vạch trong sàn trùng khớp.
- **Camera_0003 lệch khoảng 0.5–0.6 m**: 0003/0005 lệch 65 cm (response 0.31), 0003/0006 lệch 56 cm (0.37).
  Ảnh chồng đỏ/xanh thấy rõ một vạch sàn thành hai đường song song.
  Scene test có `vggt_reprojection_error.txt`, nên calibration ở đây có lẽ do ước lượng (VGGT), kém chính xác hơn.
- Các vệt xám toả ra bên phải là sàn chỉ một camera thấy ở rất xa, hoặc tường/kệ bị bước 2 nhận nhầm là sàn.

## Còn lại

- **Tinh chỉnh homography bằng ghép ảnh** (bước 3 theo kế hoạch ban đầu: ghép điểm đặc trưng trong mask sàn
  giữa các cặp camera rồi tối ưu cả đồ thị). Cần cho 027 Camera_0003, và cho camera không có calibration.
  Phép đo `shift_cm` ở trên dùng được làm thước đo trước và sau khi tinh chỉnh.
- Lọc các vệt sàn xa chỉ một camera thấy (ví dụ yêu cầu ≥ 2 phiếu ở vùng xa camera), trước bước 4.


> Cập nhật: lệch của Camera_0003 (kho 027) đã được sửa ở Step 3b bằng FlexGlue, xem [step3b-refine.md](step3b-refine.md).
