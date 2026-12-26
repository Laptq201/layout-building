---
format: 2
id: note_00-overview
key: project.overview
type: fact
state: active
sources:
  - file:README.md@sha256:088a537b7daa
updated: 2026-12-26
supersedes: []
superseded_by: null
---
layout-building turns images from several fixed, calibrated store cameras into a metric top-down map of the shop and the tracks of people walking on it. pipeline/ (Python) makes the map and tracks; viewer/ (three.js) shows them. The two share only viewer/scenes/<scene>.json, written by camera2d.store_scene. No real Vinamilk store has been tested yet: public MMPTrack recordings stand in.
