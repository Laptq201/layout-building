---
format: 2
id: fact_checkout-detection
key: checkout.detection
type: fact
state: active
sources:
  - file:pipeline/docs/progress.md@sha256:66db48031745
  - file:pipeline/src/camera2d/checkout.py@sha256:ffaf1024bef6
updated: 2026-12-26
supersedes: []
superseded_by: null
---
Since 2026-12-23 the checkout counter is found in all 8 retail recordings: register seen by 2+ cameras, desk mask under it, fitted rectangle, median over the recordings of the room (room_counter). This replaces the partial result of 2026-12-22 in docs/decision.md (retail_1, 3, 4 only). Open: put_counter is not part of the Colab scene script; store 2 has no counter because only one camera sees a register; GOOD_COST was chosen on the same 8 recordings.
