---
format: 2
id: fact_interactions-status
key: interactions.status
type: fact
state: active
sources:
  - file:docs/staff-customer.md@sha256:25681a65b4ff
  - file:pipeline/src/camera2d/interactions.py@sha256:7f1e15445009
updated: 2026-12-26
supersedes: []
superseded_by: null
---
Staff-customer interactions are detected from positions plus given roles, and scored only on the staged store_model scene. The score checks the rules, not real accuracy. Staff/customer roles are not recognised yet: a classifier needs images from the store itself.
