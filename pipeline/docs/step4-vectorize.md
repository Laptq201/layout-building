# Step 4 — bản đồ vector (store_map.json + bản vẽ)

Code: [vectorize_map.py](../src/camera2d/vectorize_map.py). Đầu vào là `bev.npz` của Step 3.

```bash
python -m camera2d.vectorize_map --bev data/output/bev      # mọi scene trong thư mục
```

Kết quả nằm trong `data/output/bev/<scene>/`: `store_map.json` và `store_map.png` (bản vẽ kiểu CAD, lưới 1 m).

## Các bước

1. **Làm sạch sàn**: dùng phép mở 15 cm để xoá các vệt mảnh ở xa, chỉ giữ mảnh ≥ 1 m², đóng khe 50 cm, lấp lỗ.
   Kết quả gọi là "envelope".
2. **Hướng nhà (Manhattan)**: lấy hướng cạnh chiếm đa số của sàn (modulo 90°). Đỉnh histogram sau đó được tinh
   chỉnh bằng trung bình vòng; trên dữ liệu tổng hợp sai số ≤ 0.06°.
3. **Đường bao**: raster hoá envelope trên lưới 25 cm trong hệ đã xoay, ra đa giác vuông góc. Sau đó xoá các bậc
   ngắn hơn 50 cm (đoạn ngắn được gộp vào đoạn kề dài hơn). Cạnh nào có điểm chân tường dọc theo nó (≥ 30% chiều
   dài, trong vòng 30 cm) thì là `wall`, còn lại là `boundary`, tức mép vùng camera nhìn thấy.
4. **Vật cản**:
   - Lỗ trong sàn nằm sát điểm chân kệ thì là `obstacle`.
   - Lỗ không có chân kệ nào thì là `occluded`: có thể là kệ chưa phát hiện được, hoặc chỉ là vùng camera không thấy.
   - Mỗi vật cản có `polygon` (hình vuông góc của chính cái lỗ, vì kệ cộng bóng khuất thường thành chữ L)
     và `corners` (khung chữ nhật thẳng theo hướng nhà).
   - Cụm điểm chân kệ không nằm cạnh lỗ nào thì thành một hình chữ nhật mỏng.
   - Gom cụm: các điểm cách nhau < 30 cm thuộc cùng một cụm. Cách này tương đương DBSCAN với min_samples=1,
     làm bằng phép giãn rồi tìm thành phần liên thông.

## Kết quả (Colab, dữ liệu từ Step 3)

| Scene | Hướng | Sàn thấy được | Diện tích đường bao | Tường | Vật cản | Occluded |
|---|---|---|---|---|---|---|
| Warehouse_008 | 89.6° | 159.6 m² | 202.3 m² | 0 | 9 | 14 |
| Warehouse_027 | 79.6° | 139.5 m² | 164.8 m² | 0 | 8 | 8 |

- **008**: ba khối kệ lớn phía trên khớp với các vùng tối trên ảnh chiếu sàn. Các dãy kệ phía dưới chỉ ra
  `occluded`, vì bước 2 không tìm thấy chân kệ của chúng: Camera_0000 vốn phát hiện kệ kém.
- **027**: dãy kệ chính thành một khối chữ L, không còn là hình chữ nhật khổng lồ như khi dùng khung bao.
- **Không nhận được tường nào** (lần chạy đầu): bước 2 gần như không cho điểm chân tường. Đã sửa, xem mục bên dưới.
  Vì vậy mọi cạnh đều là `boundary`. Cần sửa ở bước 2, ví dụ lấy mép trên của mask sàn ở chỗ giáp mask tường.
- Đường bao rộng hơn thật khoảng nửa ô lưới (~10–20 cm) do làm tròn theo lưới 25 cm.

## Sửa chân tường (bước 2)

Quy tắc cũ đi từ phía tường: điểm thấp nhất của mask tường, có sàn nằm ngay dưới trong vòng 6 px. Trên dữ liệu
thật, mask tường và mask sàn **không bao giờ chạm nhau**. Giữa chúng luôn có một dải không được gán nhãn: phần
dưới của tường, len chân tường, hoặc hàng hoá. Dải này rộng 30–90 px (trung vị) ở kho 027 và 200–420 px ở kho
008. Vì vậy cả bản đồ 008 chỉ có 50 pixel chân tường.

Quy tắc mới (`wall_contact_edges`) đi từ phía sàn:
- Lấy mép trên của mask sàn. Điểm này nằm đúng trên mặt sàn, nên chiếu xuống bản đồ không bị sai.
- Quét lên tối đa 8% chiều cao ảnh (~86 px). Nếu gặp tường trước khi gặp vật cản thì đó là chân tường.
- Khe hở lớn hơn mức đó thường là hàng hoá đứng trước tường. Mép sàn ở chỗ đó không phải vị trí tường, nên bỏ qua.

Kết quả với mask cũ, calibration đã tinh chỉnh (`bev_v5`):

| Kho | Tường | Độ dài tường / đường bao | Độ phủ chân tường (tường / cạnh khác) |
|---|---|---|---|
| 027 | 6 (dài nhất 9.4 m) | — | 0.44–1.0 / ≤ 0.09 |
| 008 | 2 (8.0 m, 4.0 m) | 12 m / 89 m | 0.40–0.45 / 0 |

Ở kho 008, phần lớn tường bị kệ và hàng hoá che, nên đa số cạnh vẫn là `boundary`. Đây là giới hạn của những gì
camera nhìn thấy, không phải lỗi phát hiện.

## SAM 3 + thùng hàng (`bev_sam3`, calibration đã tinh chỉnh)

| Bản đồ | Kho | Tường | Dài tường / tổng cạnh | Vật cản | Bị che | Diện tích vật cản |
|---|---|---|---|---|---|---|
| SAM 2.1 (`bev_v5`) | 027 | 6 | 29.0 / 73.7 m | 9 | 9 | 25.9 m² |
| SAM 2.1 (`bev_v5`) | 008 | 2 | 12.0 / 89.3 m | 9 | 14 | 60.5 m² |
| SAM 3 (`bev_sam3`) | 008 | 9 | 28.6 / 82.8 m | 19 | 3 | 52.8 m² |
| SAM 3, tầm 25 m | 027 | 13 | 36.2 / 109.0 m | 7 | 11 | 24.9 m² |
| SAM 3, tầm 15 m (`bev_sam3_r15`) | 027 | 12 | 44.2 / 79.8 m | 6 | 8 | 24.1 m² |

- 008: các vùng trước đây bị đánh dấu "bị che" (14) giờ phần lớn đã thành khối hàng cụ thể (19 vật cản, chỉ còn 3
  vùng bị che), và tường tăng từ 12 m lên 28.6 m.
- 027 với tầm 25 m: SAM 3 gán nhãn sàn ở rất xa (camera 2 có sàn lên tới hàng 11 của ảnh, nhìn qua cửa). Khi chiếu
  xuống, chỗ đó thành hai "gai" dài ra ngoài kho. Với `--max-range 15` (kho chỉ rộng khoảng 15 m), hai gai biến mất,
  và đường bao gồm 12 bức tường dài tổng 44 m.
- Chưa đối chiếu với `map.png` (ground truth). Các con số trên chỉ cho biết tường và hàng được phát hiện nhiều hơn,
  chưa nói được chúng có nằm đúng chỗ hay không.

## Còn lại

- Chân tường ở bước 2: nhận wall contact cả khi giữa tường và sàn có một khe nhỏ.
- ~~Tinh chỉnh homography bằng FlexGlue~~: đã làm, xem [step3b-refine.md](step3b-refine.md). Notebook giờ chạy Step 4 trên `bev_refined`.
- Đánh giá với dữ liệu thật: `map.png` của kho 008 là ảnh bản đồ do NVIDIA cung cấp; có thể so đường bao và
  vị trí kệ với nó (Layer 2).
