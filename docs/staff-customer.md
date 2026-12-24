# Staff and customers: situations to recognise

A made-up "model store" shows the equipment a Vinamilk store needs and 16 staged service situations. It exists so that the detector, the page and
the figures are ready before real video arrives. Uniforms and equipment follow public photos on vinamilk.com.vn (looked at on 2026-12-24, not copied
into this repository); sizes, positions and every threshold are our own proposals for Vinamilk to correct. No public description of the uniform
rules or of the service procedure was found.

- <https://www.vinamilk.com.vn/life-at-vinamilk/vinamilk-store>
- <https://www.vinamilk.com.vn/events-news/vinamilk-gioi-thieu-mo-hinh-trai-nghiem-dinh-duong-hien-dai-tai-phnom-penh>

Seen in the photos: sales and till staff in a blue polo with white trim and usually dark trousers, no cap or apron; tasting-bar staff (at an opening event) in a cream
shirt and a light apron on blue straps; a blue tiled till with two screens and a queue belt; red coolers and freezers in one store; low display
tables; and, mainly in larger stores, a tasting bar, tables to sit at, a children's corner and gifts.

The layout follows the project owner's description of the stores, not a photo: tall units stand against the walls, and horizontal ice cream chests,
white with blue patches, lie in the middle of the floor. The packs (fresh milk, yogurt, drinks, nut milk, condensed and powdered milk, ice cream), the display cartons, the name over the door and the cow are
drawn in `viewer/goods.js` after looking at the product pages on vinamilk.com.vn (2026-12-24). No photo, label scan or logo file is included, and
the name is set in the page's own font: replace them with Vinamilk's own artwork if the company provides it. In the scene file the units are shelves with `kind` `wall`, `fridge` or `freezer`.

    node viewer/scenario.mjs                      # viewer/scenes/store_model.json and store_model_truth.json
    cd pipeline && PYTHONPATH=src python3 -m camera2d.interactions --scene ../viewer/scenes/store_model.json \
        --truth ../viewer/scenes/store_model_truth.json --out ../viewer/scenes/store_model_events.json
    sh viewer/pages.sh store_model                # viewer/dist/store_model.html

The staged scene has the same format as a real recording, so real tracks go through the same command. A real scene file needs two additions:
`zones` (door, till_staff, till_customer, queue, stock, and where they exist tasting_staff, tasting_customer, seats, kids: drawn once per store) and `role` for each person.

## Situations

| Situation | Seen from positions as | Not decidable from positions |
| --- | --- | --- |
| Greeting | staff within 2.5 m in the first 15 s, within 3 m of the door | whether anything was said |
| Nobody greets | 15 s without staff near | |
| Customer waits at a shelf | still at a shelf for 20 s, no staff within 1.5 m | whether they want help |
| Advice at the shelf | both still, within 1.5 m, 5 s or more | what it was about |
| Taking a customer to another shelf | walking the same way within 1.8 m, then stopping together (otherwise low confidence) | |
| Fetching goods from the stock room | staff leaves, enters the stock door, returns to the same customer | which goods |
| Restocking | staff still at a shelf for 8 s, no advice going on | restocking or checking dates |
| Payment | customer at the till, staff behind it | payment, return or pick-up of an online order: needs the till's data |
| Till unattended / queue | customer there and no staff; three or more waiting | |
| Customers together | came in together and stay together; time in the children's corner is left out | |
| Tasting | customer in front of the bar, staff behind it | whether they tasted |
| Sitting or playing | 20 s or more at the tables or in the children's corner; never reported as waiting | |
| Handing over a basket | reported as advice | needs the basket to be recognised |
| Trap: customer beside a busy staff member | reported as advice with low confidence | needs body direction |
| Trap: staff walks past | nothing reported | |

## Measured on the staged store

47 true events, 3 staff, 17 customers, 11:31 minutes. Mean of 20 noise seeds; noise = smooth position error per axis, with 3% of the time missing.

| Position error per axis | Precision | Recall | Precision, high confidence only | Recall, high confidence only |
| --- | --- | --- | --- | --- |
| none | 0.96 | 1.00 | | |
| 0.10 m | 0.94 | 0.97 | 0.99 | 0.95 |
| 0.15 m | 0.93 | 0.96 | 0.98 | 0.94 |
| 0.20 m | 0.90 | 0.92 | 0.94 | 0.90 |
| 0.30 m | 0.82 | 0.71 | 0.86 | 0.70 |

This checks the rules, not real accuracy: the rules were corrected on this same script, roles were given without errors, and nobody lost their
identity. The people tracker's median error on the sample recordings is 11 to 19 cm. The two false claims without noise (staff working beside a
customer; staff and customer leaving in the same direction) are both marked low confidence.

## Before real video

1. **Roles.** Label about 200 to 500 crops of staff in uniform and as many of customers from the store's own cameras (an estimate, to be adjusted
   by the first results), classify every crop, and decide per track by vote. A track without a clear majority stays `unknown` and is not counted. Colour alone is not enough:
   customers wear blue too, and ceilings and tills are blue. Time behind the till and use of the stock door are a second, independent sign. Staff at
   the tasting bar dress differently and need their own examples. The public photos are too few and too close to train on.
2. **Zones.** Mark the door, both sides of the till, the queue and the stock door once per store.
3. **Cameras.** One should see the till from the side (both sides of the counter), one the door, one the stock door.
4. **Identity.** The stock room has no camera, so the tracker must recognise the staff member coming out; otherwise "fetching" cannot be found.
5. **Truth.** Mark about an hour of real video by hand, score with the same command, then set the thresholds.
6. **Consent.** Tell staff and customers about the recording as the law and company policy require; report figures per shift, not per named person,
   unless the company has agreed that with its staff.
