---
format: 2
id: dec_furniture-ghost-rule
key: furniture.ghost-rule
type: decision
state: active
sources:
  - file:pipeline/src/camera2d/furniture.py@sha256:6b33a815bb02
updated: 2026-12-26
supersedes: []
superseded_by: null
---
A furniture footprint is dropped as a ghost when one camera sees floor through at least 0.7 of its top (FURN_SEE_THROUGH). Reason: the plane sweep can make a footprint on empty floor. Limit: chosen on only three ghosts, all in one store.
