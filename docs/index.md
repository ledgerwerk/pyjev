# pyjev

**Decisions as Code for Python applications, shell, and CI.**

PyJev lets a team declare, inspect, test, and execute reusable decision contracts independently of a particular provider. `Jev` and `AsyncJev` keep their TypeSafe defaults; schema 1 remains compatible. Provider-neutral engines and verified TypeSafe and Liquid profiles provide explicit portability without automatic fallback.

Use the official TypeSafe SDK directly for isolated calls or low-level TypeSafe transport controls. Use PyJev when the decision itself needs a stable contract, offline inspection, reusable interpretation, or caller-owned policy.

## Why pyjev?

- Embed Jev in Python applications with dependency injection and typed results.
- Declare stable named decisions and bundles once, then reuse them from Python,
  shell, CI, or an agent workflow.
- Inspect and compile requests without credentials, client construction, or
  network access.
- Preserve probabilities, confidence, usage, request IDs, and raw metadata.
- Gate automation explicitly without consuming a low-confidence value by mistake.
- Expose provider-specific capability sets and let the official TypeSafe SDK own
  its transport, retries, authentication, and API error semantics.

## 60-second workflow

```bash
cat > .pyjev.toml <<'EOF'
[pyjev]
schema = 1

[decision.ticket-route]
type = "choice"
question = "Which team should handle this support request?"

[decision.ticket-route.options]
billing = "Billing or refunds"
engineering = "Technical problem or product bug"
sales = "Purchasing or procurement"
EOF

pyjev decision validate
pyjev decision compile ticket-route --state "Stripe checkout fails"
echo "Stripe checkout fails" | pyjev decide ticket-route --json
```

The same contract is available to Python callers:

```python
from pyjev import Jev

with Jev() as jev:
    result = jev.decide("ticket-route", state="Stripe checkout fails")

print(result.value, result.confidence, result.probabilities)
```

## Direct dynamic decisions

For criteria that depend on runtime deterministic logic, use `Jev`/`AsyncJev`
or the direct `pyjev choice`, `pyjev noul`, and `pyjev score` commands. The CLI
is a useful shell and CI interface to pyjev's application layer, not its only
abstraction.

## Documentation

```{toctree}
:maxdepth: 2
:hidden:

getting-started
why-pyjev
concepts
structured-content
recipes
python-api
images
cli
evaluation
recording
providers
named-decisions
patterns
confidence
authentication
agent-skill
debugging
examples
comparisons
api/index
development
changelog
```

- [Getting started](getting-started.md)
- [Why pyjev?](why-pyjev.md)
- [Named decisions](named-decisions.md)
- [Decision patterns](patterns.md)
- [Python API](python-api.md)
- [Image inputs](images.md)
- [Structured question content](structured-content.md)
- [Semantic recipes](recipes.md)
- [CLI and exit codes](cli.md)
- [Evaluation workflows](evaluation.md)
- [Decision records, replay, and re-evaluation](recording.md)
- [Provider profiles and capabilities](providers.md)
- [Confidence policy](confidence.md)
- [Authentication](authentication.md)
- [Agent skill](agent-skill.md)
- [pyjev vs jev-cli](comparisons.md)
- [Runnable examples](examples.md)
