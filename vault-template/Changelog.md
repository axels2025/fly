---
type: docs
---
# Changelog

## 2026-12-18 · Dashboard health and search coverage

- Each run checks up to six due pages independently of the planner. Failed pages rotate to the back. The dashboard lists sources needing setup or a manual check separately.
- Pages with HTTP/2 protocol errors get one retry over HTTP/1.1. Daily guides, explainers, fee policies and terms pages move to a weekly schedule.
- Empty fare searches appear separately from errors. A cached empty result no longer counts as another failure. Return sales can try one more stay length within the sale rules and existing search budget.

Newest first. Every change to the agent's behaviour is logged here.
