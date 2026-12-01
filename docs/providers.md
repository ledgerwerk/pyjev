# Providers and capability limits

PyJev separates a decision contract from the provider that executes it. A provider profile selects an adapter, endpoint, credential environment variable, default model, and the capabilities verified by that adapter. `DecisionEngine` and `AsyncDecisionEngine` accept provider selections; the legacy `Jev` and `AsyncJev` APIs keep TypeSafe as their default.

Provider selection is explicit. PyJev checks the selected adapter's declared capabilities before making a request and never switches providers after an error. `pyjev provider list` and `pyjev provider show NAME` inspect profiles without reading credentials or contacting a provider. Their `--json` output contains profile metadata and environment-variable names, never credential values.

## Built-in profiles

| Profile    | Adapter and endpoint                                                | Credential environment | Default model                 |
| ---------- | ------------------------------------------------------------------- | ---------------------- | ----------------------------- |
| `typesafe` | Official `typesafe-sdk` client and its configured TypeSafe endpoint | `TYPESAFE_API_KEY`     | Resolved by the TypeSafe SDK  |
| `liquid`   | `system-one-sdk` adapter at `https://api.liquid.ai/decisions`       | `LIQUID_API_KEY`       | None, pass a model explicitly |

The Liquid profile uses the official TypeSafe SDK transport against the Liquid decisions endpoint. This is a deliberately bounded, SDK-backed adapter, not a native general-purpose Liquid SDK integration. Only the primitives that the configured adapter has verified are advertised.

| Capability                        | `typesafe`                                 | `liquid` |
| --------------------------------- | ------------------------------------------ | -------- |
| Noul, Choice, Score               | Yes                                        | Yes      |
| Box                               | Yes, experimental upstream                 | No       |
| Structured entries and bundles    | Yes                                        | Yes      |
| Assets and images                 | Yes, image opt-in is experimental upstream | No       |
| Model listing through the adapter | Yes                                        | No       |
| Maximum Choice options            | 255                                        | 255      |
| Maximum Score levels              | 10                                         | 10       |

Inspect the active capability data instead of assuming profiles are interchangeable:

```bash
pyjev provider list
pyjev provider show liquid --json
```

The `models` command checks `model_listing` before constructing a client. For example, `pyjev models --provider liquid` fails locally because the Liquid adapter does not provide verified model listing. Box, assets, and images are likewise rejected for Liquid before a provider request.

## Selecting a built-in profile

The direct commands and named `decide` command accept an explicit `--provider` option. Liquid also needs a model:

```bash
export LIQUID_API_KEY='...'
export LIQUID_MODEL='your-model-id'
pyjev choice "Which team?" --option billing --option engineering \
  --provider liquid --model "$LIQUID_MODEL" --state "Duplicate charge"
```

The Python engine takes the same explicit selection:

```python
from pyjev import DecisionEngine

with DecisionEngine(provider="liquid", model="d1.2") as engine:
    result = engine.choice(
        "Which team?",
        state="Duplicate charge",
        choices={"billing": "Billing issue", "engineering": "Technical issue"},
    )
```

Schema 1 remains TypeSafe-default. Schema 2 may select a project default provider or a decision-specific binding:

```toml
[pyjev]
schema = 2
default_provider = "liquid"

[decision.ticket-route]
type = "choice"
provider = "liquid"
question = "Which team should handle this support request?"

[decision.ticket-route.options]
billing = "Billing, invoice, payment, or refund issue"
engineering = "Technical problem or product bug"
```

Use `--provider` to override a configured selection for a supported command. No provider is selected implicitly based on credentials, and a failure never triggers fallback. See [Authentication](authentication.md) for provider-isolated keyring, file, and environment credentials.

## Custom System One-compatible endpoints

Schema 2 can define another profile for an endpoint that implements the System One request and response contract understood by `typesafe-sdk`:

```toml
[pyjev]
schema = 2
default_provider = "staging"

[provider.staging]
type = "system-one"
base_url = "https://decision.example.com"
api_key_env = "STAGING_API_KEY"
model = "staging-model"

[decision.ticket-route]
type = "choice"
provider = "staging"
question = "Which team should handle this support request?"

[decision.ticket-route.options]
billing = "Billing issue"
engineering = "Technical issue"
```

`base_url` must be an absolute HTTP or HTTPS URL without embedded credentials, query parameters, or a fragment. Put the key in `STAGING_API_KEY` or use the provider-scoped keyring or credential-file APIs. The `auth` CLI currently manages built-in profiles; custom profile setup can call `pyjev.credentials.set_api_key(..., provider="staging")` or `set_file_api_key(..., provider="staging")` after retrieving the secret securely. Never put credentials in the TOML file or URL.

A schema 2 `system-one` profile uses the existing `system-one-sdk` adapter and receives the same verified capability set as Liquid: Noul, Choice, Score, structured entries, bundles, up to 255 Choice options, and up to 10 Score levels. It does not gain Box, assets, images, or model listing by setting a different URL. PyJev does not claim support for arbitrary provider APIs or arbitrary SDKs.

Provider profiles loaded from a schema 2 file are available to configuration-driven evaluation commands such as `decision test`, `decision check`, `decision calibrate`, and `decision benchmark`. For direct Python engine use, register a `ProviderProfile` in the process-local registry:

```python
from pyjev import DecisionEngine
from pyjev.providers import ProviderProfile, register_provider_profile

register_provider_profile(
    ProviderProfile(
        name="staging",
        adapter="system-one-sdk",
        base_url="https://decision.example.com",
        credential_env="STAGING_API_KEY",
        default_model="staging-model",
    )
)

with DecisionEngine(provider="staging") as engine:
    result = engine.noul("Is this request in scope?", state="support request")
```

Custom profiles are process-local registrations in Python. The CLI starts with its built-in profiles; it does not load arbitrary Python plugins. A custom endpoint must be tested against the adapter before deployment, and its configured capabilities must not exceed the behavior verified by that adapter.

## Inspecting schema 2 without execution

Provider declarations and bindings are validated offline. These commands do not resolve credentials or contact the endpoint:

```bash
pyjev decision validate --config .pyjev.toml
pyjev decision compile ticket-route --state "Duplicate charge" --config .pyjev.toml
```

`decision test`, `decision check`, `decision calibrate`, and `decision benchmark` execute provider requests and require the selected profile's credential and model configuration. See [CLI and exit codes](cli.md) and [Getting started](getting-started.md) for the corresponding workflows.
