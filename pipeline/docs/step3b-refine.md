# Step 3b — tinh chỉnh homography sàn bằng FlexGlue

Code: [refine_homography.py](../src/camera2d/refine_homography.py). Chạy trên GPU (Colab T4); mỗi kho mất khoảng 1 phút.

```bash
pip install git+https://github.com/cvg/LightGlue.git git+https://github.com/cvg/FlexGlue.git
python -m camera2d.refine_homography --calib <scene>/calibration.json --seg data/output/seg_gsam2_v4 --model homography
python -m camera2d.homography --calib data/output/refine/<scene>/calibration_refined.json --scene <scene> \
    --seg data/output/seg_gsam2_v4 --out data/output/bev_refined
```

Kết quả nằm trong `data/output/refine/<scene>/`:
- `calibration_refined.json`: giống calibration.json, chỉ thay các cột sàn của `cameraMatrix`. Mỗi camera có thêm
  trường `floorCorrection`.
- `matches.npz`: điểm ghép FlexGlue. Lần chạy sau dùng lại file này, trừ khi thêm `--rematch`.
- `refine_report.json`.

## Cách làm

1. **Ghép điểm**: chạy FlexGlue (điểm ALIKED, ảnh 640 px) trên ảnh nền của mọi cặp camera. Chỉ giữ cặp điểm nằm
   trong mask sàn của **cả hai** camera, sau khi mask đã co 15 px để bỏ chân tường và chân kệ.
2. **Chiếu xuống sàn**: dùng calibration hiện có để chiếu từng điểm xuống mặt sàn. Lọc ngoại lai bằng RANSAC phép
   đồng dạng, ngưỡng 0.3 m. Cặp camera dùng được phải có ≥ 15 inlier.
3. **Giải chung cho mọi camera**: mỗi camera có một phép hiệu chỉnh C_c trên mặt sàn, sao cho mọi cặp điểm ghép
   trùng nhau: C_a(Xa) ≈ C_b(Xb). Dùng Gauss-Newton với trọng số Huber.
   - **Phần dịch + xoay**: dùng prior L1 theo nhóm, để ưu tiên sửa ít camera nhất. Nếu dùng L2, sai số của một
     camera hỏng sẽ bị chia đều sang mọi camera.
   - **Phần co giãn + phối cảnh** (model `homography`): prior L2 nhỏ, và tổng tham số trên mọi camera buộc bằng 0.
   - **Khử trôi chung**: sau khi giải, ước lượng phép biến đổi chung rồi bỏ đi, để trung bình các camera vẫn nằm
     đúng chỗ calibration đặt.
   - Lý do cần các ràng buộc trên: các điểm ghép chỉ ràng buộc camera **với nhau**. Một biến dạng áp lên mọi camera
     cùng lúc thì dữ liệu không thấy được. Thiếu ràng buộc, lời giải tự co mọi sàn về một điểm (lúc đó mọi camera
     đều "khớp"), hoặc trôi đi 3–50 m.

Một lỗi cũ được sửa cùng lúc trong `calibration.py`: trước đây P được chia cho P[2,3], và phép chia này đổi dấu độ
sâu khi gốc toạ độ thế giới nằm sau camera. Khi đó `image_to_floor` coi mọi pixel là "không phải sàn". Bây giờ P
được chuẩn hoá về đúng K[R|t].

## Chẩn đoán kho 027

Ban đầu, các điểm ghép trên sàn giữa hai camera lệch nhau 0.1–1.5 m. Ví dụ cặp 0002&0004 lệch 1.2 m, với 448/448
điểm đều nhất quán. Tam giác hoá 3D các cặp điểm này cho Z ≈ −0.04 đến −0.36 m và sai số chiếu lại 5–20 px.
- Nếu là ảnh phản chiếu trên sàn bóng thì Z phải sâu hơn nhiều.
- Sai số chiếu lại lớn nghĩa là hai tia nhìn không cắt nhau.

Vậy calibration của kho 027 sai thật. Sai số lại không phải kiểu dịch/xoay cứng: model `rigid` chỉ giảm độ lệch
xuống 0.1–1.1 m. Model `homography` sửa được (test tổng hợp: camera tưởng mình cao 3.3 m trong khi thật là 3 m).

## Kết quả

Độ lệch trung vị của điểm ghép (m), trước → sau, model `homography`:

| Kho | Cặp | Trước | Sau |
|---|---|---|---|
| 027 | 14 cặp dùng được | 0.10 – 1.54 | 0.025 – 0.157 (trung vị ~0.07) |
| 008 | 0000 & 0003 (cặp duy nhất ghép được trên sàn) | 0.004 | 0.003 |

- Mỗi camera của kho 027 dịch trung vị 0.14–0.6 m, tối đa 1–1.8 m ở rìa xa.
- Ở kho 008, calibration vốn đã khớp tới mm. Camera 0007 và 0010 không ghép được với camera nào trên sàn, nên được
  giữ nguyên.

Kiểm tra độc lập bằng thước đo Step 3 (lệch vân sàn sau khi chiếu, đơn vị cm, kèm response) trên kho 027:

| Cặp | Trước | Sau |
|---|---|---|
| 0003 & 0005 | 65.1 @ 0.31 | **3.0 @ 0.74** |
| 0003 & 0006 | 55.7 @ 0.37 | **4.8 @ 0.34** |
| 0002 & 0004 | 122.8 @ 0.03 | **2.3 @ 0.77** |
| 0004 & 0005 | 105.2 @ 0.02 | 1.3 @ 0.39 |
| 0000 & 0005 | 65.9 @ 0.15 | 4.7 @ 0.46 |
| 0003 & 0004 | 12.1 @ 0.29 | 4.4 @ 0.69 |

- 11/16 cặp sau tinh chỉnh có response ≥ 0.3 (đo tin cậy được) và đều lệch ≤ 5.2 cm.
- 3 cặp còn lại có response < 0.2, nên số đo của chúng không có ý nghĩa: 0000&0001, 0001&0006, 0004&0006.
- Lỗi Camera_0003 lệch ~0.5–0.6 m ghi trong step3-homography.md đã được sửa.

Ở Step 4, bản vẽ kho 027 có dãy kệ phía dưới thành một hình chữ nhật thẳng; trước đó nó bị vẹo do hai camera
chồng lệch nhau. Hướng nhà 78.2° (trước là 79.6°), sàn thấy được 138.5 m², 9 vật cản.

## Giới hạn

- FlexGlue cần GPU. Weights của nó (541 MB) có backbone DINOv3, theo DINOv3 License. Code FlexGlue theo MIT.
- Chỉ sửa mặt phẳng sàn. Cột Z của P giữ nguyên, nên không dùng P đã sửa để chiếu các điểm cao hơn sàn.
- Camera không ghép được với camera nào trên sàn thì giữ nguyên calibration.
- Vị trí tuyệt đối của bản đồ là trung bình của calibration các camera. Ghép ảnh không sửa được sai số chung của
  tất cả camera.
