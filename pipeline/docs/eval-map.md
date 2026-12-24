# Layer 2: đánh giá bản đồ với `map.png` + ground truth (kho 008)

Code: [`src/camera2d/evaluate_map.py`](../src/camera2d/evaluate_map.py). Chạy trên Colab (dữ liệu không tải về máy):

```bash
python -m camera2d.evaluate_map --scene-dir data/hf/MTMC_Tracking_2026/train/Warehouse_008 \
    --bev data/output/bev_sam3/Warehouse_008      # -> eval.json, eval_overlay.png
```

Chỉ các kho **train** có `map.png` và `ground_truth.json`. Kho 027 (test) không chấm được.

## Căn toạ độ

- Trường `homography` trong `calibration.json` là phép chiếu sàn (thế giới) → ảnh camera. Nó khớp với calibration
  của ta: sai lệch 0 px trên các điểm thử.
- `map.png` (1920×1080) là ảnh render nhìn từ trên xuống, **không** phải ảnh nhãn. Pixel bản đồ được tính:
  `u = (x + tx)·s`, `v = H − (y + ty)·s`, với `t = translationToGlobalCoordinates`, `s = scaleFactor` (49.05 px/m).
  Trục y bị **lật**. Bản không lật thì vật cản không trùng với kệ; bản lật thì trùng.
- Theo `map.png`, kho 008 là hình vuông 20.2 × 20.2 m: x từ −10.1 đến 10.1, y từ −20.1 đến 0.1.

## Các chỉ số

| Chỉ số | Ý nghĩa |
|---|---|
| `outline_inside_room` / `room_covered` | phần đường bao của ta nằm trong phòng / phần phòng được ta phủ |
| `walkways.coverage` | phần sàn có người hoặc robot đi qua (ground truth, 1/10 số khung) nằm trong đường bao của ta |
| `walkways.false_obstacle` | phần sàn đó (trong đường bao) mà ta lại đánh dấu là vật cản |
| `obstacle_on_walkway` / `obstacle_core_on_walkway` | phần diện tích vật cản của ta có người đi qua; bản "core" bỏ viền 30 cm |
| `walls.per_wall` | khoảng cách (cm) từ các điểm trên mỗi bức tường đến mép phòng trong `map.png` |
| `registration` | độ lệch tổng thể giữa ảnh sàn ghép (bước 3) và `map.png` (tương quan pha trên ảnh cạnh) |

## Kết quả (2026-12-16, kho 008, 4 camera: 0000, 0003, 0007, 0010, calibration đã tinh chỉnh)

| | SAM 2.1 (`bev_v5`) | SAM 3 + thùng hàng (`bev_sam3`) |
|---|---|---|
| Đường bao nằm trong phòng | 99.8% | 100% |
| Phòng được phủ | 50.6% (205 m²) | 55.1% (223 m²) |
| Lối đi được phủ | 59.0% | 59.7% |
| Lối đi bị gán nhầm là vật cản | 15.1% | 15.2% |
| Vật cản có người đi qua (toàn bộ / bỏ viền 30 cm) | 51.4% / 46.0% | **29.1% / 30.6%** |
| Tường: số lượng, tổng dài | 2, 12.0 m | 9, 28.6 m |
| Tường cách mép phòng ≤ 50 cm | 4.0 m | 4.2 m |
| Độ lệch ảnh sàn so với `map.png` | 1.6 cm (response 0.23) | 1.5 cm (response 0.15) |

Nhận xét:
- **Căn toạ độ đúng.** Ảnh sàn ghép chỉ lệch khoảng 1.5 cm so với `map.png`, và toàn bộ đường bao nằm trong phòng.
  Tuy vậy response thấp (0.15–0.23), nên chỉ số này chủ yếu xác nhận rằng hệ toạ độ đã khớp.
- **Tường đúng hướng nhưng lùi vào trong.** Tường dài nhất (13.7 m, tường dưới) chạy từ y = −19.76 đến −19.11, còn
  tường thật ở y = −20.1. Tức là lệch 34–99 cm và nghiêng khoảng 2.7°. Tường phải ở x ≈ 9.75 so với 10.1 (lệch
  khoảng 35 cm). Tường trên ở y ≈ −0.7 so với 0.1. Nguyên nhân: ta đặt tường ở nơi mask sàn dừng lại, mà mask sàn
  thường dừng trước chân tường (len chân tường, dải không gán nhãn, hàng hoá). Một phần dải này có thể là độ dày của
  tường trong ảnh render. Dữ liệu cho thấy người và robot chỉ đi tới y = −19.4 và x = 8.3. Bốn bức tường ngắn
  (0.75–2 m) nằm ở mặt trước của kệ, không phải tường thật (lệch 1–2.5 m).
- **SAM 3 giảm vật cản sai từ 51% xuống 29% diện tích.** Phần còn lại gần như đều đến từ ba khối:
  - #1 (7.4 m², quanh x 0.7, y −4.2): 73% lõi có người và robot đi qua.
  - #2 (15.9 m², quanh x 4.6, y −5.6): 26%.
  - #8 (0.9 m², quanh x 5.7, y −10.8): chỉ xe Transporter đi qua, tức là một vật di động bị lọt vào ảnh nền median.

  #1 và #2 là "lỗ" trong sàn: phần sàn bị khuất sau thùng hàng khi nhìn từ camera 0000. Với chỉ 4 camera, phần
  khuất này bị tính là vật cản.
- Độ phủ chỉ khoảng 55–60% vì mới dùng 4 trên 12 camera của kho 008.

## Việc tiếp theo gợi ý

1. Dùng cả 12 camera của kho 008 (notebook hiện chạy `data_prep ... --cams 0 3 7 10`). Có thêm góc nhìn thì phần
   khuất sau hàng hoá sẽ thu nhỏ lại.
2. Đẩy tường ra tới chân tường thật, dựa vào mask tường. Hoặc ít nhất bỏ các đoạn "tường" ngắn nằm ở mặt trước của kệ.
3. Chỉ coi một khối là vật cản khi chính nó (không phải phần khuất sau nó) được nhìn thấy. Khối #1 và #2 sẽ được
   gọi là `occluded` thay vì vật cản.

## Đủ 12 camera (Warehouse_008, SAM 3)

Pipeline: prep 12 cam → SAM 3 (`seg_sam3_v6`) → FlexGlue refine (`refine12`) → `bev_sam3_12` → vectorize → eval.

- Refine: 16 cặp dùng được (cam 0–4, 6, 7). Cam 5, 8, 9, 10, 11 không có cặp đủ điểm trên sàn nên giữ calibration gốc.
  Sau refine, các camera lệch nhau ~1 cm.
- **Lỗi tìm thấy:** khi có 12 camera, các điểm contact nối thành một vòng kín bao quanh cả dãy kệ.
  Một lỗ 0.2 m² chạm vào vòng đó bị vẽ thành một obstacle 66 m² nằm trên lối đi.
  **Sửa** (`find_obstacles`): polygon chỉ lấy theo chính lỗ đó. Box chỉ cộng thêm các điểm contact cách lỗ ≤ 1 m (`near_contact_cm`).
  Có test `test_small_hole_on_a_contact_loop_stays_small`.

| (sau khi sửa) | 4 cam | 12 cam |
|---|---|---|
| room_covered | 0.551 | **0.755** |
| walkway coverage | 0.597 | **0.905** |
| false_obstacle | 0.159 | 0.157 |
| obstacle_on_walkway / core | 0.315 / 0.33 | 0.354 / 0.308 |
| walls (số / m / trong 50 cm) | 9 / 28.6 / 4.2 | 17 / 49.1 / 2.0 |
| registration | 1.5 cm | 0.4 cm |

Trước khi sửa, bản 12 cam có false_obstacle 0.428.

**Nhận xét:**
- 12 camera phủ thêm nhiều sàn và lối đi.
- Tường vẫn nằm lùi vào trong phòng 50–170 cm, nên chỉ 2 m tường nằm trong vòng 50 cm.
  Việc tiếp theo là đẩy tường ra đúng chân tường thật.

## Đẩy tường ra chân tường thật bằng "bóng tường" (12 camera)

Pipeline: prep 12 cam → SAM 3 (`seg_sam3_v7`) → refine (`refine12`) → `bev_v7` → vectorize → eval.

**Cách làm:**
- `homography.build_bev` warp thêm mask `wall` lên mặt sàn, thành lớp `wall_shadow` (tầm xa = `max_range` + 4 m).
  Pixel của tường rơi xuống mặt sàn nằm *sau* chân tường. Mép gần nhất của lớp này chính là chân tường,
  ở những chỗ có camera nhìn thấy chân tường.
- `vectorize_map.push_walls`: với mỗi cạnh của đường viền (trong hệ trục Manhattan), đi ra ngoài theo pháp tuyến tối đa 3 m.
  Ghi lại khoảng cách đầu tiên chạm bóng tường. Nếu ≥ 30% chiều dài cạnh có chạm thì đẩy cạnh ra theo
  percentile 20 của các khoảng cách đó. Lấy percentile thấp vì hàng hoá che chân tường ở một số đoạn.
  Cạnh có bóng (`shadow_hit` ≥ 0.5) được tính là tường. `store_map.json` ghi thêm `shadow_hit` và `pushed_m`.
- **Lỗi tìm thấy ở lần chạy đầu:** đường viền sau khi làm đơn giản không vuông góc tuyệt đối (lệch 0.3–2.6°).
  Code cũ chỉ đẩy cạnh lệch dưới ~0.06°, nên bức tường 20 m ở đáy và bức 6.5 m ở trên bị bỏ qua (hit = 0).
  **Sửa:** nhận cạnh lệch ≤ 10° (`max_tilt_deg`). Đỉnh nằm chung giữa hai cạnh cùng trục thì lấy trung bình độ đẩy
  thay vì cộng hai lần. Có test `test_slightly_tilted_edge_is_pushed` và `test_walls_pushed_onto_the_wall_shadow`.

| Warehouse_008, 12 cam | trước (không đẩy) | đẩy, lần 1 (chỉ cạnh thẳng) | **đẩy, nhận cạnh lệch ≤ 10°** |
|---|---|---|---|
| outline (m²) / room 404 m² | — | 325 | **360** |
| outline_inside_room | — | 0.99 | 0.983 |
| room_covered | 0.755 | 0.796 | **0.876** |
| walkway coverage | 0.905 | 0.931 | **0.938** |
| false_obstacle | 0.157 | 0.156 | 0.155 |
| walls: số / tổng m | 17 / 49.1 | 21 / 57.8 | 23 / 69.9 |
| tường trong 25 cm (m) | — | 13.4 | **36.1** |
| tường trong 50 cm (m) | 2.0 | 19.2 | **55.6** (80% tổng chiều dài) |
| registration | 0.4 cm | 0.4 cm | 0.4 cm |

Warehouse_027 (không có ground truth): outline 168 → 170 m², 20 tường.

**Nhận xét:**
- Bóng tường là tín hiệu tốt: 80% chiều dài tường giờ nằm trong 50 cm quanh tường thật (trước đây là 4%).
  Đường viền vẫn nằm trong phòng (98%).
- Phần còn lệch: các đoạn ngắn ở mặt trước kệ, và những góc mà không camera nào nhìn thấy chân tường (hit < 0.3).
- Có thể làm tiếp: tách bóng tường của từng camera (một camera nhìn thấy chân tường là đủ), hoặc dùng khoảng cách tới
  chân tường của bức tường song song phía đối diện để kiểm tra chéo.

## Khép kín tường (v8): lưới BEV rộng hơn + nối theo đường tường

Chỉ số mới trong `evaluate_map` (`perimeter_within_25cm/50cm`): phần chu vi phòng thật (map.png) có tường dự đoán
nằm trong 25/50 cm, tức "bao được bao nhiêu tường" (recall). Các chỉ số `within_*_m` cũ đo tường dự đoán có
đúng chỗ không (precision). Ảnh `eval_overlay.png` tô **hồng** các đoạn chu vi còn hở.

**Chẩn đoán trên v7** (73% chu vi được bao): phần hở gần như đều nằm ở tường phải (x = 10.1), cụ thể là các đoạn
y −19.6…−13.1 và −9.8…−2.0. Có ba nguyên nhân:
1. **Lưới BEV bị cắt sát.** Lưới = bbox của sàn + 1 m, nên chỉ cách tường phải 38 cm và tường trên 65 cm.
   Bóng tường (nằm *sau* chân tường) bị rơi ra ngoài lưới.
   **Sửa** (`homography.build_bev`, `wall_margin = 3 m`): khi có mask tường, lưới rộng thêm 3 m mỗi phía.
2. **Góc phòng bị làm đơn giản thành cạnh chéo** (56°), mà cạnh chéo thì không đẩy được.
   **Sửa** (`vectorize_map.manhattanize`): tách cạnh chéo thành hai cạnh vuông góc qua góc nằm ngoài vùng sàn.
3. **Có đoạn tường không camera nào thấy chân** (kệ cao che), nên không có bóng tường nào.
   **Sửa** (`vectorize_map.snap_to_wall_lines`): các cạnh đã chạm bóng tạo thành "đường tường" (gom theo trục và phía,
   sai lệch ≤ 30 cm). Cạnh chưa được xác nhận sẽ được kéo ra đường tường cùng hướng gần nhất, trong phạm vi 3 m,
   nếu đường đó có ≥ 2 m bằng chứng và không có bóng tường nằm giữa. Cạnh được kéo vẫn tính là tường (`snapped: true`).
   Code bước 2 và 3 do subagent Haiku viết theo spec; đã review và có test.

| Warehouse_008, 12 cam | v7 | v8a: lưới +3 m | **v8: + manhattanize + snap** |
|---|---|---|---|
| chu vi được bao trong 50 cm | 73.3% | 79.2% | **93.5%** |
| chu vi được bao trong 25 cm | 49.7% | 58.6% | **83.9%** |
| tường đúng chỗ (trong 50 cm) / tổng | 55.6 / 69.9 m | 63.1 / 73.4 m | **76.7 / 79.6 m (96%)** |
| room_covered | 0.876 | 0.883 | **0.935** |
| outline_inside_room | 0.983 | 0.979 | 0.978 |
| walkway coverage | 0.938 | 0.941 | 0.929 |
| false_obstacle | 0.155 | 0.137 | 0.138 |

Warehouse_027 (không có ground truth): outline 170 → 188 m², 30 tường. Bằng mắt, hình chữ L vẫn được giữ nguyên.

**Còn lại:** khoảng 5 m ở góc trên bên phải (tường phải y −3.9…0 và tường trên x 8.8…10). Không camera nào thấy chân tường ở đó,
và cạnh chéo ở góc vẫn bị đánh dấu là `boundary`.
Rủi ro của bước snap: chưa kiểm tra xem cạnh có chồng lên đường tường theo chiều dài hay không, nên ở phòng có
hình dạng phức tạp hơn, một đường tường ở xa vẫn có thể kéo một cạnh ra. Hiện chỉ có giới hạn 3 m và kiểm tra bóng tường chặn lại.

## Khép tường dựa trên bằng chứng camera (v9: `close_walls`)

Bước snap của v8 kéo cạnh ra "đường tường gần nhất" từ **một phía**. Kết quả đúng với 008, nhưng một phần dựa vào
việc ta biết phòng có dạng hình chữ nhật. v9 thay bước đó: một cạnh chỉ được dời khi có bằng chứng từ camera, và mỗi
bức tường mang nhãn `evidence` trong `store_map.json`.

Bằng chứng có được từ BEV:
- **Sàn đã thấy là cận dưới**: tường không thể đứng trên phần sàn camera đã nhìn thấy.
- **Bóng tường là cận trên**: pixel tường ở độ cao z > 0 chiếu xuống mặt sàn sẽ rơi *sau* chân tường.
- **Đường tường**: toạ độ (theo trục, phía ngoài) của những cạnh mà camera thấy được chân tường.

Các mức bằng chứng:
| `evidence` | điều kiện |
|---|---|
| `base` | camera thấy chân tường (bóng tường ở sát cạnh): đẩy cạnh ra như v7 |
| `bracket` | chân tường bị che, nhưng có bóng tường trên ≥ 30% chiều dài cạnh. Một đường tường đã xác nhận nằm trong khoảng [sàn đã thấy, mép bóng] thì cạnh được đặt lên đường đó. `bound_cm` ghi lại khoảng này. |
| `bridge` | một chuỗi cạnh chưa xác nhận nằm giữa **hai** cạnh đã xác nhận (`base` hoặc `bracket`). Hai cạnh đó phải cùng một đường (lệch ≤ 50 cm) hoặc tạo thành một góc vuông. Phép nối không được cắt mất sàn đã thấy, không được có bóng tường nằm phía trong, chỉ được mở rộng ra ngoài, và sâu tối đa 3 m. |
| `None` | không có bằng chứng: giữ nguyên, cạnh là `boundary` |

Nguồn tham khảo (opencode tìm, Claude đọc và chọn lọc):
- HorizonNet (CVPR 2019) và bài so sánh của Zou et al. 2021: chỉ tự suy ra tường bị che khi các tường hai bên khớp nhau. Đây là quy tắc "không kéo một phía".
- Jia et al. (CVPRW 2022): góc bị che được suy ra bằng giao điểm của hai mặt tường Manhattan.
- Floor-SP (ICCV 2019): gộp các cạnh gần thẳng hàng.
- Voxel / space carving (Seitz 2000; CMU 2014): không gian tia camera đi qua là không gian trống. Đây là lý do sàn đã thấy làm cận dưới.

Chẩn đoán trên dữ liệu thật đã tìm ra một lỗi: khi dời một cạnh mà cạnh thẳng hàng kế bên giữ nguyên, đỉnh chung bị kéo
theo và tạo thành cạnh chéo. Đa giác giờ được dựng lại từ toạ độ của từng cạnh; hai cạnh thẳng hàng lệch nhau được nối bằng một bậc vuông góc.
Bước kiểm tra camera chạy trên vùng crop quanh từng đoạn hở. Bản đầu tiên giãn ảnh trên toàn lưới và mất hơn 10 phút; bản hiện tại chạy cả 2 kho trong 138 s, tính cả eval.

| Warehouse_008, 12 cam | v8 (snap một phía) | v9a (chỉ `bracket` + nối từng cạnh) | **v9 (`bracket` + nối cả đoạn hở)** |
|---|---|---|---|
| chu vi được bao trong 50 cm | 93.5% | 84.2% | **99.5%** |
| chu vi được bao trong 25 cm | 83.9% | 75.3% | **89.8%** |
| tường đúng chỗ (trong 50 cm) / tổng | 76.7 / 79.6 m | 68.5 / 73.9 m | **80.0 / 82.5 m (97%)** |
| room_covered | 0.935 | 0.910 | **0.937** |
| outline_inside_room | 0.978 | 0.979 | 0.977 |

Nhãn bằng chứng ở 008: 16 `base`, 4 `bracket`, 3 `bridge` (dài 1.5, 4.6 và 8.4 m, tất cả ở tường trái và tường phải).
Đoạn hở 8.4 m ở tường phải (y −10.3…−1.9) không camera nào thấy, nhưng được chặn ở hai đầu bởi tường đã xác nhận
tại x = 10.2 và x = 10.6. Warehouse_027: 28 tường; hình chữ L giữ nguyên.
Code (`close_walls`, `_rebuild`, chạy `manhattanize` lần hai sau bước đẩy) do Haiku viết theo spec; Claude review; 40 test.

## Vật cản: khoét bằng sàn đã thấy (free-space carving)

Chẩn đoán trên 008 (v9): 34% diện tích vật cản nằm trên lối đi người qua lại. Phần sai lớn nhất đến từ các lỗ sàn nhỏ
(0.1–0.6 m²): khi đường viền của lỗ không dựng được, chúng bị nới thành hộp khoảng 2×2 m theo các điểm tiếp xúc trong vòng 1 m.
Bên trong các hộp đó có 2–3 camera **đã thấy sàn**.
Quy tắc rút từ Kuhn & Henrich 2009 và Yguel 2006: không camera nào thấy được sàn bên dưới một vật. Ô nào có ít nhất 1 camera
thấy là sàn thì là không gian trống, nên bị khoét khỏi vật cản (`find_obstacles(floor_votes=...)`). Phần còn lại vỡ thành
từng mảnh; mảnh nhỏ hơn 0.1 m² bị bỏ. Mỗi vật cản ghi `carved_m2` (diện tích đã khoét).

| Warehouse_008 | v9 | **v9 + khoét** |
|---|---|---|
| false_obstacle (lối đi bị đánh dấu là vật cản) | 0.138 | **0.096** |
| obstacle_on_walkway | 0.339 | **0.244** |
| obstacle_core_on_walkway (bỏ viền 30 cm) | 0.296 | **0.110** |
| số vật cản | 41 | 30 |

Phần còn sai là những vùng không camera nào thấy sàn nhưng người vẫn đi qua. Ví dụ là khối 13 m² cạnh dãy kệ: sàn ở đó
bị kệ che khỏi mọi camera. Để tách "bị che" khỏi "có vật" cần lập luận theo từng camera: mỗi ô là trống, bị che hay có vật
(Yguel 2006; nón che phía sau vật có chiều cao h). Hiện BEV chỉ lưu số phiếu cộng dồn của tất cả camera, nên chưa làm được việc này.

## Kiểm tra trên kho thứ hai: Warehouse_009 (v9 + khoét vật cản, không chỉnh tham số)

Chạy y hệt 008: 12 camera, SAM 3, refine FlexGlue, `bev_v8`, `close_walls`, carving.

| Chỉ số | 008 | **009** |
|---|---|---|
| perimeter_within_50cm | 0.995 | **0.968** |
| perimeter_within_25cm | 0.898 | **0.733** |
| tường đúng chỗ (50 cm) / tổng | 80.0 / 82.5 m | 82.8 / 87.0 m |
| outline_inside_room | 0.977 | 0.977 |
| room_covered | 0.937 | 0.931 |
| false_obstacle | 0.096 | 0.082 |
| obstacle_on_walkway | 0.244 | 0.274 |
| obstacle_core_on_walkway | 0.110 | 0.130 |

009: 49 cạnh, trong đó `base` 14, `bracket` 6, `bridge` 5, không có bằng chứng 24. Có 26 vật cản và 3 vùng bị che.

**Lưu ý:** 009 có cùng kích thước phòng với 008 (404.4 m², hướng 89.7°). Vì vậy đây chỉ là kiểm tra khi camera và
cách xếp hàng khác đi, chưa phải kiểm tra trên một hình phòng khác. Chu vi trong 50 cm vẫn tốt, nhưng trong 25 cm
giảm từ 0.90 xuống 0.73: vị trí tường lệch 25–50 cm ở nhiều đoạn hơn. Bước tiếp theo nên thử một kho có hình phòng khác.
