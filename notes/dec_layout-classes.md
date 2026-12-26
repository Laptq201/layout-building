---
format: 2
id: dec_layout-classes
key: layout.classes
type: decision
state: active
sources:
  - file:docs/decision.md@sha256:ee3a02fe0add
updated: 2026-12-26
supersedes: []
superseded_by: null
---
The product is a retail-analytics layout, not an architectural or interior reconstruction. It has four object classes: shelf, checkout, portal, zone_x. Store boundary and walkable space are base geometry, not objects. Unknown or occluded areas never become zone_x by default. Decided 2026-12-19.
