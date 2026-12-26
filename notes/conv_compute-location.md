---
format: 2
id: conv_compute-location
key: compute.location
type: convention
state: active
sources:
  - file:AGENTS.md@sha256:6d06dc2b22ff
updated: 2026-12-26
supersedes: []
superseded_by: null
---
Heavy computation runs on Colab through the colab CLI, CPU by default and T4 only when needed; stop the machine when done. Kaggle is used only when the user turns it on. The personal machine only captures cameras, edits code and runs light tests. Datasets are never downloaded to it.
