---
format: 2
id: dec_furniture-movable-rule
key: furniture.movable-rule
type: decision
state: active
sources:
  - file:pipeline/src/camera2d/track_refine.py@sha256:e03c200d102b
updated: 2026-12-26
supersedes: []
superseded_by: null
---
A furniture obstacle such as a cart is removed only when at least 2 tracked persons (MIN_PERSONS) walk through it. Time spent inside does not count, because people seated at a table stand inside its footprint; the old time-based rule wrongly removed such a table. Shelves with 3D evidence are never removed this way.
