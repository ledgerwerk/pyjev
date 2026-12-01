---
schema_version: 2
object_type: release_entry
versioning:
  schema_version: 1
  revision: 1
entry_id: entry-0002
release_version: v0.2.0
kind: added
summary:
  Added canonical identities and schema-validated state contracts with deterministic
  projection before provider execution
status: accepted
audience: null
scopes: []
source_refs:
  - git:e78752f3eefe78b3fc1046737bedadc218dd154c
paths:
  - pyjev/identity.py
  - pyjev/state.py
  - pyjev/paths.py
  - pyjev/compile.py
  - pyjev/engine.py
  - tests/test_identity.py
  - tests/test_state_contracts.py
  - tests/test_compile.py
issues: []
prs: []
sources:
  - git:e78752f3eefe78b3fc1046737bedadc218dd154c
  - tl:task-0014
contributors:
  - "@holgern"
breaking: false
internal: false
order: 2
---
