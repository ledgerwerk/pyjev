---
schema_version: 2
object_type: release_entry
versioning:
  schema_version: 1
  revision: 1
entry_id: entry-0003
release_version: v0.2.0
kind: added
summary:
  Added JSONL decision evaluation with primitive metrics, bounded execution,
  privacy-safe reports, and strict baselines
status: accepted
audience: null
scopes: []
source_refs: []
paths:
  - pyjev/evaluation/dataset.py
  - pyjev/evaluation/metrics.py
  - pyjev/evaluation/runner.py
  - pyjev/evaluation/report.py
  - pyjev/evaluation/baseline.py
  - pyjev/cli.py
  - tests/test_evaluation_dataset.py
  - tests/test_evaluation_metrics.py
  - tests/test_evaluation_runner.py
  - tests/test_evaluation_baseline.py
  - docs/evaluation.md
issues: []
prs: []
sources:
  - tl:task-0014
contributors:
  - "@holgern"
breaking: false
internal: false
order: 3
---
