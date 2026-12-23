# Staff and customers: situations to recognise

A made-up "model store" shows the equipment a Vinamilk store needs and 13 staged service situations. It exists so that the detector, the page and
the figures are ready before real video arrives. It is not based on a survey of a real store, and no public description of Vinamilk's service
procedure was found: equipment, layout and every threshold are proposals for Vinamilk to correct.

    node viewer/scenario.mjs                      # viewer/scenes/store_model.json and store_model_truth.json
    cd pipeline && PYTHONPATH=src python3 -m camera2d.interactions --scene ../viewer/scenes/store_model.json \
        --truth ../viewer/scenes/store_model_truth.json --out ../viewer/scenes/store_model_events.json
    sh viewer/pages.sh store_model                # viewer/dist/store_model.html

The staged scene has the same format as a real recording, so real tracks go through the same command. A real scene file needs two additions:
`zones` (door, till_staff, till_customer, queue, stock: drawn once per store) and `role` for each person.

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
| Customers together | came in together and stay together | |
| Trap: customer beside a busy staff member | reported as advice with low confidence | needs body direction |
| Trap: staff walks past | nothing reported | |

## Measured on the staged store

38 true events, 2 staff, 14 customers, 8:43 minutes. Mean of 20 noise seeds; noise = smooth position error per axis, with 3% of the time missing.

| Position error per axis | Precision | Recall | Precision, high confidence only | Recall, high confidence only |
| --- | --- | --- | --- | --- |
| none | 0.95 | 1.00 | | |
| 0.10 m | 0.93 | 0.96 | 0.98 | 0.93 |
| 0.15 m | 0.92 | 0.94 | 0.98 | 0.91 |
| 0.20 m | 0.89 | 0.91 | 0.93 | 0.89 |
| 0.30 m | 0.80 | 0.73 | 0.84 | 0.70 |

This checks the rules, not real accuracy: the rules were corrected on this same script, roles were given without errors, and nobody lost their
identity. The people tracker's median error on the sample recordings is 11 to 19 cm. The two false claims without noise (staff working beside a
customer; staff and customer leaving in the same direction) are both marked low confidence.

## Before real video

1. **Roles.** Label about 200 to 500 crops of staff in uniform and as many of customers from the store's own cameras (an estimate, to be adjusted
   by the first results), classify every crop, and decide per track by vote. A track without a clear majority stays `unknown` and is not counted. Time behind the till and use
   of the stock door are a second, independent sign.
2. **Zones.** Mark the door, both sides of the till, the queue and the stock door once per store.
3. **Cameras.** One should see the till from the side (both sides of the counter), one the door, one the stock door.
4. **Identity.** The stock room has no camera, so the tracker must recognise the staff member coming out; otherwise "fetching" cannot be found.
5. **Truth.** Mark about an hour of real video by hand, score with the same command, then set the thresholds.
6. **Consent.** Tell staff and customers about the recording as the law and company policy require; report figures per shift, not per named person,
   unless the company has agreed that with its staff.
