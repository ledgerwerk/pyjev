---
schema_version: 2
object_type: release_entry
versioning:
  schema_version: 1
  revision: 1
entry_id: entry-0004
release_version: v0.2.0
kind: added
summary:
  Added provider-free behavioral diffs, CI checks, deterministic calibration,
  and explicit-provider benchmarks
status: accepted
audience: null
scopes: []
source_refs: []
paths:
  - pyjev/evaluation/diff.py
  - pyjev/evaluation/calibration.py
  - pyjev/evaluation/benchmark.py
  - pyjev/cli.py
  - tests/test_evaluation_diff.py
  - tests/test_evaluation_calibration.py
  - tests/test_evaluation_benchmark.py
  - docs/evaluation.md
issues: []
prs: []
sources:
  - tl:task-0014
contributors:
  - "@holgern"
breaking: false
internal: false
order: 4
---
