---
schema_version: 2
object_type: release_entry
versioning:
  schema_version: 1
  revision: 1
entry_id: entry-0001
release_version: v0.2.0
kind: added
summary:
  Added TypeSafe and Liquid profiles, provider-neutral engines, schema 2 bindings,
  and pre-request capability checks
status: accepted
audience: null
scopes: []
source_refs:
  - git:a5d075aa69486fe395715a2656de1bd850c2592c
paths:
  - pyjev/engine.py
  - pyjev/providers/base.py
  - pyjev/providers/capabilities.py
  - pyjev/providers/profiles.py
  - pyjev/providers/registry.py
  - pyjev/providers/system_one.py
  - pyjev/providers/typesafe.py
  - pyjev/decisions.py
  - pyjev/questions.py
  - pyjev/credentials.py
  - tests/test_engine.py
  - tests/test_async_engine.py
  - tests/test_provider_capabilities.py
  - tests/test_provider_liquid_profile.py
  - tests/test_schema2_config.py
  - tests/test_v020_compatibility.py
issues: []
prs: []
sources:
  - git:a5d075aa69486fe395715a2656de1bd850c2592c
  - tl:task-0014
contributors:
  - "@holgern"
breaking: false
internal: false
order: 1
---
