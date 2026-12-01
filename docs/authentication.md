# Authentication

Credential lookup is scoped to a provider. The order is:

1. an explicit Python `api_key=` argument;
2. the provider's configured environment variable, such as `TYPESAFE_API_KEY` or `LIQUID_API_KEY`;
3. that provider's OS keyring entry;
4. that provider's user-level plaintext credential file.

TypeSafe keeps its legacy keyring entry and credential-file path. Liquid and custom profiles use separate provider-scoped keyring usernames and credential files. Schema 2 may name the environment variable with `api_key_env`; it does not store the key.

Decision validation and compilation do not read credentials or contact the Jev
API.

## CLI management

For TypeSafe, the hidden interactive prompt and environment-variable workflow remain the default:

```bash
pyjev auth set
pyjev auth status
pyjev auth test
export TYPESAFE_API_KEY='...'
pyjev auth test --json
```

Select Liquid explicitly to manage or test its separate credential. The built-in profile has no default model, so provide one to `auth test`:

```bash
pyjev auth set --provider liquid
pyjev auth status --provider liquid --json
export LIQUID_API_KEY='...'
export LIQUID_MODEL='your-model-id'
pyjev auth test --provider liquid --model "$LIQUID_MODEL" --json
```

`auth test` makes one minimal request through the selected provider adapter and reports only the credential source, status, and model metadata. Liquid test output also identifies the provider. Neither successful nor failed output includes a credential value. `auth status` and `auth delete` also accept `--provider` and `--json`; deletion affects only the selected provider's persisted credential and does not unset an active environment variable.
Missing credentials, authentication rejection, network failures, and API failures use runtime exit code `1` and safe status messages.

The explicit `--api-key` option remains available for compatibility:

```bash
pyjev auth set --api-key '...'
pyjev auth set --provider liquid --api-key '...'
```

It is **unsafe** because shell history, process listings, or CI command logs may expose the value. Prefer the hidden prompt for interactive use and the provider's environment variable for non-interactive use. If a secret must be supplied by a pipeline, keep it in the environment or protected stdin rather than command arguments.

:::{warning}
`--storage file` stores the key as plaintext in a provider-specific file under the user's configuration directory. Restrictive permissions are helpful but do not make the key encrypted.
:::

## Credential sources

`auth status` identifies the effective source as `environment`, `keyring`, or
`file`. It reports `missing` as an error. Errors, JSON output, and diagnostic
messages must not include the key contents.

Project `.pyjev.toml` files must never contain API keys. Keep credentials out of
source control, compiled decision previews, documentation builds, and logs.
