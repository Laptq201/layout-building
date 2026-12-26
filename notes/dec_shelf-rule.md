---
format: 2
id: dec_shelf-rule
key: shelf.rule
type: decision
state: active
sources:
  - file:pipeline/src/camera2d/retail_layout.py@sha256:7e496d9af377
updated: 2026-12-26
supersedes: []
superseded_by: null
---
An obstacle is a shelf only if it has triangulated 3D points AND is at least 2.0 m long with length/width >= 3.0 (SHELF_MIN_LENGTH_M, SHELF_MIN_ASPECT). Otherwise it is a zone_x candidate. Limit: a real shelf shorter than 2 m becomes zone_x; the thresholds come from only two environments.
