---
format: 2
id: fact_tracking-accuracy
key: tracking.accuracy
type: fact
state: active
sources:
  - file:README.md@sha256:088a537b7daa
  - file:pipeline/docs/progress.md@sha256:66db48031745
updated: 2026-12-26
supersedes: []
superseded_by: null
---
Independent tracking checks with frozen code: retail_4 has the right head count in 89.7% of seconds, IDF1 0.970, 8 id switches; store_2 has 94.2%, IDF1 0.989, 1 switch. Figures for retail_0 and retail_2 are not independent, they were used for tuning. All recordings are staged actors, not a real store.
