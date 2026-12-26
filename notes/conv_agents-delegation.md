---
format: 2
id: conv_agents-delegation
key: agents.delegation
type: convention
state: active
sources:
  - file:CLAUDE.md@sha256:a398f9e0b2c4
updated: 2026-12-26
supersedes: []
superseded_by: null
---
Claude keeps specs, diagnosis, diff review, pytest and Colab runs. Code with a clear spec goes to agy_code.sh first, then opencode free, then a Haiku subagent. This replaces the 2026-12-16 split in docs/decision.md. Always read the full diff and run pytest before keeping delegated code.
