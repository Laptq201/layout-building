---
format: 2
id: dec_input-rgb-only
key: input.rgb-only
type: decision
state: active
sources:
  - file:docs/decision.md@sha256:ee3a02fe0add
updated: 2026-12-26
supersedes: []
superseded_by: null
---
The pipeline uses RGB from 6-7 fixed cameras and must not use depth maps, because real stores only have RGB. Decided 2026-12-16.
