# Test SAM 3: tách người + segment floor / tường / kệ trên dữ liệu NVIDIA

Mục tiêu: xem SAM 3 có segment đúng `floor`, `wall`, `shelf`, `cabinet`, `door` trên ảnh nền sạch không,
trước khi xây phần map (Step 3–4). Chưa làm tracking.

## Dữ liệu NVIDIA (`nvidia/PhysicalAI-SmartSpaces`, `MTMC_Tracking_2026`)

| Scene | Có gì | Tách người bằng |
|---|---|---|
| `train/Warehouse_008` (synthetic, 12 cam) | videos, `calibration.json`, `map.png`, `ground_truth.json` (131MB), `depth_maps/*.h5` (4–13GB/cam, **không tải**) | box 2D của mọi object chuyển động (Person, robot AgilityDigit, ...) trong `ground_truth.json` + median |
| `test/Warehouse_027` (thật, 7 cam) | videos, `calibration.json` | chỉ median theo thời gian |

`calibration.json` có `intrinsicMatrix`, `extrinsicMatrix`, `cameraMatrix`, `homography`, `scaleFactor`
cho từng camera (không có hệ số méo ống kính).

Kết quả thử local (Warehouse_027, Camera_0000, 40 frame): median xóa gần hết người; còn **bóng mờ** của
người đứng yên lâu (góc trên phải) và vài vệt nhỏ. Lớp `person` của SAM 3 dùng để phát hiện chỗ còn sót.
Nếu sót nhiều: tăng `--frames`, hoặc (sau này) che người từng frame bằng SAM 3 / detector trước khi median.

## Chuẩn bị (một lần)

1. Vào https://huggingface.co/facebook/sam3, đăng nhập, **đồng ý license** (checkpoint bị gated).
   Hiện token HF trên máy này **chưa** có quyền (403 GatedRepoError lúc 2026-12-15).
2. Kaggle → Add-ons → Secrets: thêm `HF_TOKEN` (token HF loại read).

## Quick test trên Colab (khuyến nghị cho lần đầu)

Notebook `notebooks/sam3_quicktest.ipynb` (sinh bằng `python scripts/make_colab_nb.py`), đã có trên Google Drive:
https://colab.research.google.com/drive/1Lp5jKsuDXzHsa7AtpFlYMdwSd-pmhLLy
Runtime → Change runtime type → T4 GPU; thêm secret `HF_TOKEN` (biểu tượng chìa khóa, bật Notebook access);
Runtime → Run all. Dữ liệu chỉ tải trong Colab.

## Mỗi lần test (Kaggle, Accelerator **GPU T4**)

Cell notebook (sau khi dựng sshd + tunnel theo [kaggle-ssh-guide.md](kaggle-ssh-guide.md)) — ghi token ra file
để các lệnh chạy qua SSH dùng được:
```
from kaggle_secrets import UserSecretsClient; import os
os.makedirs("/root/.cache/huggingface", exist_ok=True)
open("/root/.cache/huggingface/token", "w").write(UserSecretsClient().get_secret("HF_TOKEN"))
```

Máy cá nhân:
```bash
setKaggle <host>.trycloudflare.com && scripts/check_env.sh
scripts/kaggle_push.sh
ssh kaggle "pip install -q -U transformers accelerate && python -c 'from transformers import Sam3Model; print(\"sam3 ok\")'"
scripts/kaggle_run.sh 'python -m camera2d.data_prep MTMC_Tracking_2026/train/Warehouse_008 --cams 0 1 2 3 --frames 60 && python -m camera2d.data_prep MTMC_Tracking_2026/test/Warehouse_027 --frames 60 --no-gt && python -m camera2d.segmentation data/raw/*/Camera_*_bg.png --out data/output/seg'
scripts/kaggle_run.sh log        # lặp lại đến khi [finished]
scripts/kaggle_pull.sh
```

Lưu ý: `data/raw` trên Kaggle không tự về máy; muốn kéo ảnh nền về thì
`ssh kaggle "tar czf - -C /kaggle/working/layout-building data/raw" | tar xzf - -C .`

## Đọc kết quả (`data/output/seg/`)

- `*_overlay.png`: màu theo lớp (floor xanh lá, wall xanh dương, shelf cam, cabinet tím, door vàng,
  person đỏ), viền trắng = **contact edge** (đáy vật chạm sàn — dùng cho map ở Step 4).
- `summary.json`: mỗi ảnh/lớp: số instance, score cao nhất, % diện tích.
- `*_seg.npz`: mask bool từng lớp + `*_contact` + scores.

Tiêu chí "đạt" để đi tiếp:
- `floor` phủ đúng vùng sàn đi được, không lấn lên kệ/tường; `person` ≈ 0%.
- Mỗi dãy kệ thấy được đều có mask `shelf`; contact edge nằm ở chân kệ, không ở cạnh đứng.
- Sai nhiều → thử `--threshold 0.3`, đổi prompt trong `CLASSES` (`segmentation.py`), hoặc thêm model ADE20K
  để đối chiếu floor/wall.

Có thể nhờ model VL của opencode nhận xét nhanh overlay:
`opencode run -m opencode/nemotron-3.5-super-vl-free -f data/output/seg/Camera_0000_bg_overlay.png "Mask floor/shelf có đúng không?"`

## Kết quả lần 1 (2026-12-15, Colab T4, Grounding DINO base + SAM 2.1 large, `--threshold 0.3`)

SAM 3 chưa chạy (tài khoản HF chưa được duyệt). Ảnh nền: 7 cam Warehouse_027 + 4 cam Warehouse_008 (0, 3, 7, 10).
Lần chạy này hai scene ghi đè nhau ở Camera_0000/0003 — đã sửa (tên output có tiền tố scene).

| Lớp | Nhận xét |
|---|---|
| floor | Tốt ở đa số camera (cả thật lẫn synthetic), biên sát chân kệ/tường |
| wall | Tốt |
| shelf | **Yếu**: kệ pallet lớn (khung thép xanh) thường bị bỏ sót; xe đẩy lại được gán shelf |
| cabinet | **Sai nặng**: có camera cả sàn bị gán cabinet (box Grounding DINO phủ gần cả ảnh); vách ngăn cubicle bị gán cabinet |
| door | Cửa thật nhận đúng; có false positive (xe đẩy bị gán door) |
| person | Gần 0 trên ảnh nền — tách người bằng median/GT hoạt động |

Hướng sửa: lọc box quá lớn (> ~50% ảnh) cho lớp vật thể; prompt cụ thể hơn (`pallet rack`, `metal shelving`);
với map 2D có thể gộp shelf + cabinet thành một lớp "vật cản trên sàn"; so với SAM 3 khi có quyền.

## Kết quả lần 2 (cùng ảnh nền, đã sửa)

Thay đổi: tên output có tiền tố scene; bỏ instance vật thể có box > 50% ảnh hoặc mask > 70% nằm trên sàn;
prompt kệ `shelf` + `pallet rack` + `metal shelving`; thêm lớp `obstacle` = shelf ∪ cabinet (contact edge tính trên obstacle và wall).

| Ảnh | floor | shelf | cabinet | obstacle | Ghi chú |
|---|---|---|---|---|---|
| 027 Cam 0006 | 0% → **62%** | 10% | 63% → **0%** | 10% | lỗi "cả sàn là cabinet" đã hết (bỏ 2 `counter`) |
| 027 Cam 0003 | 16% | 1% → **6%** | 18% | 25% | kệ pallet thép giờ nhận được; vách cubicle vẫn là cabinet (vẫn là vật cản → chấp nhận) |
| 027 Cam 0000 | 54% | 6% → 11% | 1% | 12% | |
| 027 Cam 0001 | 30% | 0% → 3% | 1% | 4% | |
| 008 Cam 0007 | 18% | 0% → 3% | 0% | 3% | **bị bỏ nhầm** 1 `pallet rack` + 1 `metal shelving`: kệ lớn chiếm gần hết khung → luật box > 50% loại mất |
| 008 Cam 0010 | 23% | 4% → 2% | 1% | 3% | kệ lớn phía sau vẫn bị bỏ sót |

Còn lại: luật box > 50% làm mất kệ lớn khi camera đứng gần (chỉ luật "mask nằm trên sàn" là đủ để bắt lỗi cabinet=sàn);
kệ synthetic của 008 vẫn khó; xe đẩy đôi khi là `door`; lớp `person` bắt được bóng mờ người đứng yên ở 027 cam 0, 5, 6.

## Kết quả lần 3 (bỏ luật box > 50%, `max_box_frac` mặc định 1.0)

Kết quả **giống hệt lần 2** ở cả 11 ảnh: luật box chưa từng loại instance nào. Kiểm tra trực tiếp 008 Cam 0007:

| Instance | score | box | diện tích mask | trên sàn | Kết luận |
|---|---|---|---|---|---|
| pallet rack #1 | 0.34 | 47% | 3% | 0% | giữ — nhưng mask chỉ là **khung thép mảnh**, không gồm hàng trên kệ |
| pallet rack #2 | 0.40 | 53% | 6.9% | 93% | loại đúng — mask thực ra là mặt sàn |
| metal shelving #1/#2 | 0.40/0.35 | 48%/53% | 3%/6.9% | 0%/93% | giống pallet rack |

Vậy luật "mask nằm trên sàn" làm đúng việc. Vấn đề thật: với kệ synthetic, SAM 2.1 từ box của kệ chỉ cắt
khung thép (3% ảnh) chứ không cả khối kệ + hàng → shelf coverage thấp. Hướng xử lý cho map: lấp đầy mask vật cản
(convex hull / closing trong box) trước khi lấy contact edge; hoặc thử SAM 3 khi có quyền.

## Kết quả lần 4 (lấp đầy mask vật cản bằng convex hull)

Mỗi instance shelf/cabinet được thay bằng convex hull đặc (`fill_instances`, tắt bằng `--no-fill`), sau khi đã
lọc instance nằm trên sàn. Coverage obstacle và số pixel đường chân chạm sàn (lần 3 → lần 4):

| Ảnh | obstacle | contact px |
|---|---|---|
| 008 Cam 0000 | 2% → 2% | 44 → 284 |
| 008 Cam 0003 | 13% → 24% | 409 → 630 |
| 008 Cam 0007 | 3% → 32% | 31 → 245 |
| 008 Cam 0010 | 3% → 11% | 146 → 792 |
| 027 Cam 0000 | 12% → 27% | 98 → 563 |
| 027 Cam 0001 | 4% → 5% | 1 → 23 |
| 027 Cam 0002 | 3% → 20% | 173 → 545 |
| 027 Cam 0003 | 25% → 53% | 100 → 325 |
| 027 Cam 0004 | 3% → 18% | 100 → 713 |
| 027 Cam 0005 | 7% → 43% | 214 → 975 |
| 027 Cam 0006 | 10% → 12% | 40 → 422 |

Floor chỉ giảm 0–3 điểm (phần kệ trước đây bị tính nhầm là sàn). Xem overlay 008 Cam 0007 và 027 Cam 0002/0003/0005:
kệ thành khối đặc ôm sát, không tràn ra lối đi.

Còn lại:
- 008 Cam 0000 và 027 Cam 0001: kệ vẫn gần như không được phát hiện (lỗi ở bước detect, không phải ở mask).
- 027 Cam 0002: kệ bị gán nhãn `cabinet`. Không ảnh hưởng tới map vì `obstacle` gộp cả hai.
- Convex hull sẽ lấp sai nếu một instance chứa hai kệ cách nhau một lối đi. Chưa gặp trường hợp này trong 11 ảnh.

## Kết quả lần 5: SAM 3 + lớp thùng hàng (2026-12-16, Colab T4, `--threshold 0.4`, `seg_sam3_v6`)

Thay đổi:
- Thêm lớp `goods` ("cardboard box", "wooden crate", "pallet") vào nhóm vật cản. Trước đó, thùng gỗ và thùng
  carton xếp sát tường hay giữa sàn không được tô (chỉ có kệ/tủ).
- `goods` **không** được lấp bao lồi. Thùng hàng vốn đã đặc, còn một dãy hàng chạy dọc hai bức tường có hình chữ L,
  nên bao lồi của nó phủ luôn cả mảng tường ở giữa (lần chạy thử `seg_sam3_v5`: một tam giác lên tới trần).

| Camera | goods (vật / % ảnh) | obstacle % (SAM 2.1 lần 4 → SAM 3) |
|---|---|---|
| 008 0000 / 0003 / 0007 / 0010 | 82/17%, 62/13%, 76/16%, 87/31% | 2→18, 24→34, 32→45, 11→52 |
| 027 0000…0006 | 28, 0, 35, 55, 62, 60, 33 vật (0–26%) | 27→23, 5→4, 20→22, 53→37, 18→19, 43→46, 12→12 |

SAM 3 tìm được thùng hàng mà Grounding DINO + SAM 2.1 bỏ sót. Tuy nhiên, vách ngăn văn phòng màu xám ở 008 không
còn được gán nhãn (SAM 2.1 gọi nó là cabinet).
