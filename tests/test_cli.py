import json
from pathlib import Path
from types import SimpleNamespace

import click
from typer.testing import CliRunner

import pyjev.cli as cli
from pyjev.batch import BatchError
from pyjev.cli import app
from pyjev.credentials import CredentialError
from pyjev.decisions import ChoiceDecision
from pyjev.evaluation import EvaluationCaseResult, EvaluationReport, save_baseline
from pyjev.recording import DecisionRecord, RecordPrivacy, load_records, write_records
from pyjev.results import ChoiceResult

runner = CliRunner()


def _flatten_cli_output(output: str) -> str:
    return " ".join(click.unstyle(output).replace("│", " ").split())


def test_version():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout.strip()


class FakeAuthJev:
    def __init__(self, result=None, error=None):
        self.result = result or SimpleNamespace(model="jev-test")
        self.error = error
        self.calls = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return None

    def auth_test(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.result


def test_auth_test_human_output(monkeypatch):
    fake = FakeAuthJev()
    monkeypatch.setattr(cli, "Jev", lambda: fake)
    monkeypatch.setattr(cli, "credential_source", lambda: "keyring")

    result = runner.invoke(app, ["auth", "test"])

    assert result.exit_code == 0
    assert "credential: keyring" in result.stdout
    assert "status: valid" in result.stdout
    assert "model: jev-test" in result.stdout
    assert fake.calls == 1


def test_auth_test_json_output(monkeypatch):
    monkeypatch.setattr(cli, "Jev", lambda: FakeAuthJev())
    monkeypatch.setattr(cli, "credential_source", lambda: "environment")

    result = runner.invoke(app, ["auth", "test", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "credential_source": "environment",
        "model": "jev-test",
        "ok": True,
    }


def test_auth_test_missing_credential_does_not_construct_client(monkeypatch):
    def unexpected_client():
        raise AssertionError("client must not be constructed")

    monkeypatch.setattr(cli, "Jev", unexpected_client)
    monkeypatch.setattr(cli, "credential_source", lambda: "missing")

    result = runner.invoke(app, ["auth", "test", "--json"])

    assert result.exit_code == 1
    assert json.loads(result.stdout) == {
        "credential_source": "missing",
        "error": "Could not resolve the configured credential.",
        "ok": False,
        "status": "local_error",
    }


def test_auth_test_rejection_never_prints_secret(monkeypatch):
    secret = "secret-key"
    error = cli.TypeSafeAuthenticationError(401, {}, None, secret)
    monkeypatch.setattr(cli, "Jev", lambda: FakeAuthJev(error=error))
    monkeypatch.setattr(cli, "credential_source", lambda: "environment")

    result = runner.invoke(app, ["auth", "test", "--json"])

    assert result.exit_code == 1
    assert json.loads(result.stdout) == {
        "credential_source": "environment",
        "error": "TypeSafe authentication failed.",
        "ok": False,
        "status": "rejected",
    }
    assert secret not in result.output


def test_auth_test_connection_failure_is_safe(monkeypatch):
    monkeypatch.setattr(cli, "Jev", lambda: FakeAuthJev(error=cli.TypeSafeAPIConnectionError("offline")))
    monkeypatch.setattr(cli, "credential_source", lambda: "keyring")

    result = runner.invoke(app, ["auth", "test"])

    assert result.exit_code == 1
    assert "credential: keyring" in result.output
    assert "status: unavailable" in result.output
    assert "Could not reach TypeSafe." in result.output
    assert "offline" not in result.output


def test_auth_set_help_warns_about_api_key_leakage():
    result = runner.invoke(app, ["auth", "set", "--help"])
    assert result.exit_code == 0
    assert "unsafe" in result.output
    assert "shell history" in result.output


def test_choice_requires_two_options():
    result = runner.invoke(
        app,
        ["choice", "Route?", "--state", "x", "--option", "only-one"],
    )
    assert result.exit_code != 0
    assert "at least two" in result.output


def test_auth_set_prompts_and_stores_in_working_keyring(monkeypatch, tmp_path):
    stored = []
    monkeypatch.setattr(cli, "set_api_key", lambda key: stored.append(key))
    monkeypatch.setattr(cli, "credential_file_path", lambda: tmp_path / "credentials")
    monkeypatch.setattr(cli, "set_file_api_key", lambda key: (_ for _ in ()).throw(AssertionError("file fallback")))

    result = runner.invoke(app, ["auth", "set", "--storage", "keyring"], input="secret-key\n")

    assert result.exit_code == 0
    assert stored == ["secret-key"]
    assert "Stored TypeSafe API key in the OS keyring." in result.output
    assert not (tmp_path / "credentials").exists()


def test_auth_set_broken_keyring_interactive_accepts_file_fallback(monkeypatch, tmp_path):
    path = tmp_path / "credentials"
    monkeypatch.setattr(cli, "credential_file_path", lambda: path)
    monkeypatch.setattr(
        cli,
        "set_api_key",
        lambda key: (_ for _ in ()).throw(
            CredentialError(
                "Could not store the API key in the OS keyring: backend unavailable.",
            )
        ),
    )
    written = []

    def write_file(key):
        written.append(key)
        path.write_text(key + "\n", encoding="utf-8")
        return path

    monkeypatch.setattr(cli, "set_file_api_key", write_file)
    result = runner.invoke(app, ["auth", "set"], input="secret-key\ny\n")

    assert result.exit_code == 0
    assert written == ["secret-key"]
    assert "backend unavailable." in result.output
    assert "plaintext" in result.output
    assert "Store the API key there?" in result.output
    assert "Stored TypeSafe API key in" in result.output
    assert "secret-key" not in result.output


def test_auth_set_broken_keyring_interactive_decline_does_not_write(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "credential_file_path", lambda: tmp_path / "credentials")
    monkeypatch.setattr(
        cli,
        "set_api_key",
        lambda key: (_ for _ in ()).throw(CredentialError("keyring unavailable")),
    )
    monkeypatch.setattr(cli, "set_file_api_key", lambda key: (_ for _ in ()).throw(AssertionError("file fallback")))

    result = runner.invoke(app, ["auth", "set"], input="secret-key\nn\n")

    assert result.exit_code == 1
    assert "API key was not stored" in result.output
    assert not (tmp_path / "credentials").exists()
    assert "secret-key" not in result.output


def test_auth_set_explicit_key_after_keyring_failure_never_confirms(monkeypatch):
    monkeypatch.setattr(
        cli,
        "set_api_key",
        lambda key: (_ for _ in ()).throw(CredentialError("keyring unavailable")),
    )

    def fail_confirm(*args, **kwargs):
        raise AssertionError("unexpected confirmation")

    monkeypatch.setattr(cli.typer, "confirm", fail_confirm)

    result = runner.invoke(app, ["auth", "set", "--api-key", "secret-key"])

    assert result.exit_code == 1
    assert "--storage file" in result.output
    assert "secret-key" not in result.output


def test_auth_set_explicit_file_storage_warns_and_never_calls_keyring(monkeypatch, tmp_path):
    path = tmp_path / "credentials"
    stored = []
    monkeypatch.setattr(cli, "credential_file_path", lambda: path)
    monkeypatch.setattr(cli, "set_api_key", lambda key: (_ for _ in ()).throw(AssertionError("keyring call")))
    monkeypatch.setattr(cli, "set_file_api_key", lambda key: stored.append(key) or path)

    result = runner.invoke(app, ["auth", "set", "--api-key", "secret-key", "--storage", "file"])

    assert result.exit_code == 0
    assert stored == ["secret-key"]
    assert "plaintext" in result.output
    assert "Stored TypeSafe API key in" in result.output
    assert "secret-key" not in result.output


def test_auth_set_keyring_mode_does_not_fallback(monkeypatch):
    monkeypatch.setattr(
        cli,
        "set_api_key",
        lambda key: (_ for _ in ()).throw(CredentialError("keyring unavailable")),
    )
    monkeypatch.setattr(cli, "set_file_api_key", lambda key: (_ for _ in ()).throw(AssertionError("file fallback")))

    result = runner.invoke(app, ["auth", "set", "--api-key", "secret-key", "--storage", "keyring"])

    assert result.exit_code == 1
    assert "keyring unavailable" in result.output
    assert "plaintext" not in result.output
    assert "secret-key" not in result.output


def test_auth_status_reports_file_source(monkeypatch, tmp_path):
    path = tmp_path / "credentials"
    monkeypatch.setattr(cli, "credential_source", lambda: "file")
    monkeypatch.setattr(cli, "credential_file_path", lambda: path)

    result = runner.invoke(app, ["auth", "status"])

    assert result.exit_code == 0
    assert f"API key stored in {path} (plaintext file)." in result.output


def test_auth_delete_reports_active_environment(monkeypatch):
    monkeypatch.setattr(cli, "delete_api_key", lambda: True)
    monkeypatch.setenv("TYPESAFE_API_KEY", "secret-key")

    result = runner.invoke(app, ["auth", "delete"])

    assert result.exit_code == 0
    assert "Deleted stored API key." in result.output
    assert "TYPESAFE_API_KEY is still set and remains the active credential." in result.output
    assert "secret-key" not in result.output


def test_auth_status_liquid_isolated_from_typesafe_environment(monkeypatch) -> None:
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setenv("TYPESAFE_API_KEY", "typesafe-secret")
    monkeypatch.delenv("LIQUID_API_KEY", raising=False)

    def source(provider="typesafe", *, env_name=None):
        calls.append((provider, env_name))
        return "missing"

    monkeypatch.setattr(cli, "credential_source", source)
    result = runner.invoke(app, ["auth", "status", "--provider", "liquid", "--json"])

    assert result.exit_code == cli.EXIT_RUNTIME_ERROR
    assert calls == [("liquid", "LIQUID_API_KEY")]
    assert json.loads(result.stdout) == {
        "credential_source": "missing",
        "ok": False,
        "provider": "liquid",
    }
    assert "typesafe-secret" not in result.output


def test_auth_set_liquid_uses_provider_specific_file_without_echoing_key(monkeypatch, tmp_path: Path) -> None:
    path = tmp_path / "credentials.d" / "liquid"
    stored: list[tuple[str, str]] = []
    monkeypatch.setattr(cli, "credential_file_path", lambda provider="typesafe": path)
    monkeypatch.setattr(
        cli,
        "set_file_api_key",
        lambda api_key, *, provider="typesafe": stored.append((api_key, provider)) or path,
    )
    monkeypatch.setattr(
        cli, "set_api_key", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("keyring call"))
    )

    result = runner.invoke(
        app,
        ["auth", "set", "--provider", "liquid", "--api-key", "liquid-secret", "--storage", "file"],
    )

    assert result.exit_code == 0
    assert stored == [("liquid-secret", "liquid")]
    assert str(path) in result.output
    assert "liquid-secret" not in result.output


def test_auth_delete_liquid_does_not_delete_typesafe_and_hides_credentials(monkeypatch) -> None:
    deleted: list[str] = []
    monkeypatch.setattr(cli, "delete_api_key", lambda provider="typesafe": deleted.append(provider) or True)
    monkeypatch.setenv("TYPESAFE_API_KEY", "typesafe-secret")
    monkeypatch.setenv("LIQUID_API_KEY", "liquid-secret")

    result = runner.invoke(app, ["auth", "delete", "--provider", "liquid", "--json"])

    assert result.exit_code == 0
    assert deleted == ["liquid"]
    assert json.loads(result.stdout) == {
        "environment_credential_active": True,
        "provider": "liquid",
        "removed": True,
    }
    assert "typesafe-secret" not in result.output
    assert "liquid-secret" not in result.output


def test_auth_test_liquid_uses_requested_provider_and_never_outputs_key(monkeypatch) -> None:
    construction: dict[str, object] = {}
    monkeypatch.setattr(cli, "credential_source", lambda provider="typesafe", **kwargs: "environment")

    class FakeLiquidEngine:
        def __init__(self, *, provider, model):
            construction.update(provider=provider, model=model)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return None

        def noul(self, question, *, state):
            assert question == "Is this an authentication test?"
            assert state == "authentication test"
            return SimpleNamespace(model="liquid-test-model")

    monkeypatch.setattr(cli, "DecisionEngine", FakeLiquidEngine)
    result = runner.invoke(
        app,
        ["auth", "test", "--provider", "liquid", "--model", "liquid-model", "--json"],
    )

    assert result.exit_code == 0
    assert construction == {"provider": "liquid", "model": "liquid-model"}
    assert json.loads(result.stdout) == {
        "credential_source": "environment",
        "model": "liquid-test-model",
        "ok": True,
        "provider": "liquid",
    }
    assert "liquid-secret" not in result.output


def test_auth_test_liquid_redacts_provider_authentication_error(monkeypatch) -> None:
    secret = "liquid-secret"
    monkeypatch.setattr(cli, "credential_source", lambda provider="typesafe", **kwargs: "environment")

    class RejectingLiquidEngine:
        def __init__(self, *, provider, model):
            del provider, model

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return None

        def noul(self, question, *, state):
            del question, state
            raise cli.TypeSafeAuthenticationError(401, {}, None, secret)

    monkeypatch.setattr(cli, "DecisionEngine", RejectingLiquidEngine)
    result = runner.invoke(app, ["auth", "test", "--provider", "liquid", "--model", "model", "--json"])

    assert result.exit_code == cli.EXIT_RUNTIME_ERROR
    assert json.loads(result.stdout) == {
        "credential_source": "environment",
        "error": "Authentication failed for provider 'liquid'.",
        "ok": False,
        "provider": "liquid",
        "status": "rejected",
    }
    assert secret not in result.output


def test_auth_status_handles_credential_file_error(monkeypatch):
    monkeypatch.setattr(
        cli,
        "credential_source",
        lambda: (_ for _ in ()).throw(CredentialError("Could not read credential file /tmp/x: denied")),
    )

    result = runner.invoke(app, ["auth", "status"])

    assert result.exit_code == 1
    assert "Could not read credential file" in result.output


class FakeChoiceJev:
    def __init__(self, confidence: float = 0.95):
        self.confidence = confidence
        self.calls = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return None

    def choice(self, question, *, state, choices):
        del question, state, choices
        self.calls += 1
        return ChoiceResult(
            value="engineering",
            confidence=self.confidence,
            probabilities={"billing": 1 - self.confidence, "engineering": self.confidence},
            model="test-model",
            usage={},
            raw={"choice": "engineering", "confidence": self.confidence},
            request_id="test-request",
        )


def test_cli_pluck_selects_from_public_result_dictionary(monkeypatch):
    fake = FakeChoiceJev()
    monkeypatch.setattr(cli, "Jev", lambda **kwargs: fake)
    result = runner.invoke(
        app,
        [
            "choice",
            "Route?",
            "--state",
            "ticket",
            "--option",
            "billing",
            "--option",
            "engineering",
            "--pluck",
            "choice",
        ],
    )
    assert result.exit_code == 0
    assert result.stdout.strip() == "engineering"
    assert fake.calls == 1


def test_cli_pluck_missing_path_is_an_error(monkeypatch):
    fake = FakeChoiceJev()
    monkeypatch.setattr(cli, "Jev", lambda **kwargs: fake)
    result = runner.invoke(
        app,
        [
            "choice",
            "Route?",
            "--state",
            "ticket",
            "--option",
            "billing",
            "--option",
            "engineering",
            "--pluck",
            "missing",
        ],
    )
    assert result.exit_code == 2
    assert "no key 'missing'" in result.output


def test_cli_pluck_cannot_bypass_a_failed_confidence_gate(monkeypatch):
    fake = FakeChoiceJev(confidence=0.4)
    monkeypatch.setattr(cli, "Jev", lambda **kwargs: fake)
    result = runner.invoke(
        app,
        [
            "choice",
            "Route?",
            "--state",
            "ticket",
            "--option",
            "billing",
            "--option",
            "engineering",
            "--min-confidence",
            "0.8",
            "--pluck",
            "choice",
        ],
    )
    assert result.exit_code == cli.EXIT_CONFIDENCE
    assert result.stdout == ""
    assert "--pluck is unavailable" in result.stderr
    assert "engineering" not in result.output


def test_cli_json_gate_keeps_explicit_result_wrapper(monkeypatch):
    fake = FakeChoiceJev(confidence=0.4)
    monkeypatch.setattr(cli, "Jev", lambda **kwargs: fake)
    result = runner.invoke(
        app,
        [
            "choice",
            "Route?",
            "--state",
            "ticket",
            "--option",
            "billing",
            "--option",
            "engineering",
            "--min-confidence",
            "0.8",
            "--json",
        ],
    )
    assert result.exit_code == cli.EXIT_CONFIDENCE
    payload = json.loads(result.stdout)
    assert payload["gate"]["passed"] is False
    assert payload["result"]["choice"] == "engineering"


def test_cli_rejects_competing_output_flags_before_api(monkeypatch):
    fake = FakeChoiceJev()
    monkeypatch.setattr(cli, "Jev", lambda **kwargs: fake)
    result = runner.invoke(
        app,
        [
            "choice",
            "Route?",
            "--state",
            "ticket",
            "--option",
            "billing",
            "--option",
            "engineering",
            "--json",
            "--pluck",
            "choice",
        ],
    )
    assert result.exit_code == cli.EXIT_USAGE
    assert fake.calls == 0


def test_cli_rejects_malformed_pluck_path_before_api(monkeypatch):
    fake = FakeChoiceJev()
    monkeypatch.setattr(cli, "Jev", lambda **kwargs: fake)
    result = runner.invoke(
        app,
        [
            "choice",
            "Route?",
            "--state",
            "ticket",
            "--option",
            "billing",
            "--option",
            "engineering",
            "--pluck",
            "answers..value",
        ],
    )
    assert result.exit_code == 2
    assert "invalid pluck path" in result.output
    assert fake.calls == 0


def test_run_supports_structured_pluck(monkeypatch):
    monkeypatch.setattr(
        cli,
        "_run_api",
        lambda action, *, model=None, provider=None: {"answers": {"intent": {"value": "billing"}}},
    )
    result = runner.invoke(
        app,
        ["run", "--pluck", "answers.intent.value"],
        input='{"state":"ticket","questions":{"intent":"Where should this go?"}}',
    )
    assert result.exit_code == 0
    assert result.stdout.strip() == "billing"


def test_structured_decision_show_and_compile_preserve_json_content(tmp_path: Path) -> None:
    config = tmp_path / ".pyjev.toml"
    config.write_text(
        """[decision.route]
type = "choice"
question = { task = "Route", fields = ["subject", "body"] }

[decision.route.options.billing]
covers = ["refund"]

[decision.route.options.engineering]
covers = ["bug"]
""",
        encoding="utf-8",
    )

    shown = runner.invoke(app, ["decision", "show", "route", "--config", str(config)])
    assert shown.exit_code == 0
    assert 'question={"fields": ["subject", "body"], "task": "Route"}' in shown.stdout
    assert "{'task':" not in shown.stdout

    shown_json = runner.invoke(app, ["decision", "show", "route", "--config", str(config), "--json"])
    assert json.loads(shown_json.stdout)["question"] == {"task": "Route", "fields": ["subject", "body"]}

    compiled = runner.invoke(
        app,
        ["decision", "compile", "route", "--config", str(config), "--state", '{"subject":"refund"}', "--state-json"],
    )
    assert compiled.exit_code == 0
    payload = json.loads(compiled.stdout)
    assert payload["request"]["questions"]["answer"]["instructions"] == {
        "task": "Route",
        "fields": ["subject", "body"],
    }


def test_named_box_cli_rejects_before_client_construction(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / ".pyjev.toml"
    config.write_text(
        """[decision.find-logo]
type = "box"
question = "the logo in photo"

[decision.visual-inspection]
type = "bundle"

[decision.visual-inspection.questions.location]
type = "box"
question = "the logo in photo"
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "Jev", lambda **kwargs: (_ for _ in ()).throw(AssertionError("client was constructed")))

    for name in ("find-logo", "visual-inspection"):
        result = runner.invoke(app, ["decide", name, "--config", str(config), "--state", "photo"])
        assert result.exit_code == cli.EXIT_USAGE
        assert "Python API" in result.output
        assert "Jev(images=True)" in result.output
        assert "image input" in result.output


def test_raw_box_cli_request_rejects_before_client_construction(monkeypatch) -> None:
    monkeypatch.setattr(cli, "Jev", lambda **kwargs: (_ for _ in ()).throw(AssertionError("client was constructed")))
    result = runner.invoke(
        app,
        ["run"],
        input='{"state":"photo","questions":{"location":{"type":"box","instructions":"the logo"}}}',
    )
    assert result.exit_code == cli.EXIT_USAGE
    assert "Python API" in result.output
    assert "Jev(images=True)" in result.output


def test_text_structured_named_decision_remains_cli_executable(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / ".pyjev.toml"
    config.write_text(
        '[decision.route]\ntype="choice"\nquestion={task="Route",fields=["subject","body"]}\n'
        '[decision.route.options]\nbilling="Billing"\nengineering="Engineering"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        cli,
        "_run_api",
        lambda action, *, model=None, provider=None: FakeChoiceJev().choice(None, state=None, choices=None),
    )

    result = runner.invoke(app, ["decide", "route", "--config", str(config), "--state", "ticket"])
    assert result.exit_code == 0
    assert "choice=engineering" in result.stdout


def test_decide_applies_named_policy_override_and_binding_policy_with_exit_three(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / ".pyjev.toml"
    config.write_text(
        '[pyjev]\nschema = 2\ndefault_provider = "typesafe"\n\n'
        '[decision.route]\ntype = "choice"\nquestion = "Choose a route"\npolicy = "production"\n\n'
        '[decision.route.options]\nyes = "Yes"\nno = "No"\n\n'
        '[policy.production]\ntype = "confidence"\nminimum = 0.7\n\n'
        '[policy.strict]\ntype = "confidence"\nminimum = 0.9\n',
        encoding="utf-8",
    )
    result = ChoiceResult("yes", 0.8, {"yes": 0.8, "no": 0.2}, "concrete-model", {}, {})
    monkeypatch.setattr(cli, "_named_decision_result", lambda *args, **kwargs: result)

    rejected = runner.invoke(app, ["decide", "route", "--config", str(config), "--policy", "strict", "--json"])
    assert rejected.exit_code == cli.EXIT_CONFIDENCE
    assert json.loads(rejected.stdout) == {"policy": "strict", "passed": False, "rejected": ["answer"]}

    suppressed = runner.invoke(
        app,
        ["decide", "route", "--config", str(config), "--policy", "strict", "--pluck", "value"],
    )
    assert suppressed.exit_code == cli.EXIT_CONFIDENCE
    assert "yes" not in suppressed.output
    assert "--pluck is unavailable" in suppressed.output

    accepted = runner.invoke(app, ["decide", "route", "--config", str(config), "--value"])
    assert accepted.exit_code == cli.EXIT_OK
    assert accepted.stdout.strip() == "yes"


def test_decision_baseline_refuses_overwrite_without_force_and_supports_force(tmp_path: Path, monkeypatch) -> None:
    config, dataset = _decision_test_files(tmp_path)
    output = tmp_path / "baseline.json"
    report = _evaluation_report(case_ids=("case-1",), accuracy=1.0, provider="liquid")
    calls: list[tuple[str, dict]] = []

    async def evaluate(decision, evaluation_dataset, profile, **kwargs):
        calls.append((profile.name, kwargs))
        return report

    monkeypatch.setattr(cli, "_evaluate_dataset_async", evaluate)
    arguments = [
        "decision",
        "baseline",
        "route",
        "--dataset",
        str(dataset),
        "--out",
        str(output),
        "--config",
        str(config),
        "--provider",
        "liquid",
        "--model",
        "d1.2",
        "--concurrency",
        "2",
        "--fail-fast",
        "--tag",
        "smoke",
        "--case",
        "case-1",
        "--json",
    ]

    created = runner.invoke(app, arguments)
    assert created.exit_code == cli.EXIT_OK
    artifact = json.loads(output.read_text(encoding="utf-8"))
    assert artifact["format"] == "pyjev.evaluation.baseline"
    assert artifact["schema_version"] == 1
    assert artifact["case_count"] == 1
    assert "state" not in artifact
    assert "raw" not in artifact
    assert json.loads(created.stdout) == artifact
    assert calls[0][0] == "liquid"
    assert calls[0][1]["model"] == "d1.2"
    assert calls[0][1]["concurrency"] == 2
    assert calls[0][1]["fail_fast"] is True

    refused = runner.invoke(app, arguments)
    assert refused.exit_code == cli.EXIT_USAGE
    assert "use --force to overwrite" in _flatten_cli_output(refused.output)
    assert len(calls) == 1

    replaced = runner.invoke(app, [*arguments, "--force"])
    assert replaced.exit_code == cli.EXIT_OK
    assert len(calls) == 2


def test_decide_record_appends_privacy_safe_jsonl_by_default(tmp_path: Path, monkeypatch) -> None:
    config, _ = _decision_test_files(tmp_path)
    record_path = tmp_path / "nested" / "records.jsonl"
    result = ChoiceResult(
        "yes",
        0.9,
        {"yes": 0.9, "no": 0.1},
        "concrete-model",
        {"input_tokens": 1, "api_key": "usage-secret"},
        {
            "answer": "yes",
            "api_key": "raw-secret",
            "Authorization": "Bearer header-secret",
        },
    )
    monkeypatch.setattr(cli, "_named_decision_result", lambda *args, **kwargs: result)
    arguments = [
        "decide",
        "route",
        "--config",
        str(config),
        "--provider",
        "liquid",
        "--state",
        "private-state",
        "--record",
        str(record_path),
    ]

    first = runner.invoke(app, arguments)
    assert first.exit_code == cli.EXIT_OK
    first_line = record_path.read_text(encoding="utf-8").splitlines()[0]
    second = runner.invoke(app, arguments)
    contents = record_path.read_text(encoding="utf-8")
    lines = contents.splitlines()

    assert second.exit_code == cli.EXIT_OK
    assert len(lines) == 2
    assert lines[0] == first_line
    data = json.loads(lines[0])
    assert data["execution"]["provider"] == "liquid"
    assert data["execution"]["model"] == "concrete-model"
    assert "state" not in data
    assert "raw_response" not in data
    for secret in ("private-state", "usage-secret", "raw-secret", "header-secret"):
        assert secret not in contents


def test_decide_record_privacy_opt_ins_and_flag_dependencies(tmp_path: Path, monkeypatch) -> None:
    config, _ = _decision_test_files(tmp_path)
    result = ChoiceResult(
        "yes",
        0.9,
        {"yes": 0.9, "no": 0.1},
        "model-1",
        {},
        {"answer": "yes", "api_key": "raw-secret"},
    )
    monkeypatch.setattr(cli, "_named_decision_result", lambda *args, **kwargs: result)
    output = tmp_path / "opt-in.jsonl"
    opted_in = runner.invoke(
        app,
        [
            "decide",
            "route",
            "--config",
            str(config),
            "--provider",
            "liquid",
            "--state",
            "private-state",
            "--record",
            str(output),
            "--record-state",
            "--record-raw",
        ],
    )
    data = json.loads(output.read_text(encoding="utf-8"))

    assert opted_in.exit_code == cli.EXIT_OK
    assert data["state"] == "private-state"
    assert data["raw_response"] == {"answer": "yes"}
    assert "raw-secret" not in output.read_text(encoding="utf-8")

    missing_record = runner.invoke(
        app,
        ["decide", "route", "--config", str(config), "--record-state", "--record-raw"],
    )
    assert missing_record.exit_code == cli.EXIT_USAGE
    assert "require --record" in _flatten_cli_output(missing_record.output)


def _decision_record(
    record_id: str,
    *,
    confidence: float = 0.9,
    model: str = "model-1",
    state=None,
    include_state: bool = False,
) -> DecisionRecord:
    decision = ChoiceDecision(name="route", question="Choose a route", options={"yes": "Yes", "no": "No"})
    result = ChoiceResult(
        "yes",
        confidence,
        {"yes": confidence, "no": 1 - confidence},
        model,
        {},
        {"answer": "yes"},
    )
    arguments = {"record_id": record_id}
    if include_state:
        arguments["state"] = state
    return DecisionRecord.from_result(decision, result, "liquid", **arguments)


def _schema2_policy_config(path: Path) -> Path:
    path.write_text(
        "[pyjev]\nschema = 2\n\n"
        '[decision.route]\ntype = "choice"\nquestion = "Choose a route"\n'
        'policy = "production"\nstate_schema = { type = "object", required = ["ticket"] }\n\n'
        '[decision.route.options]\nyes = "Yes"\nno = "No"\n\n'
        '[policy.production]\ntype = "confidence"\nminimum = 0.8\n',
        encoding="utf-8",
    )
    return path


def test_decision_replay_is_offline_and_filters_by_record_id(tmp_path: Path, monkeypatch) -> None:
    config = _schema2_policy_config(tmp_path / ".pyjev.toml")
    records_path = tmp_path / "records.jsonl"
    write_records(records_path, [_decision_record("accepted"), _decision_record("rejected", confidence=0.4)])

    def fail_if_called(*args, **kwargs):
        raise AssertionError("offline replay must not construct providers or look up credentials")

    monkeypatch.setattr(cli, "DecisionEngine", fail_if_called)
    monkeypatch.setattr(cli, "get_api_key", fail_if_called)
    accepted = runner.invoke(
        app,
        [
            "decision",
            "replay",
            str(records_path),
            "--config",
            str(config),
            "--policy",
            "production",
            "--record-id",
            "accepted",
            "--json",
        ],
    )
    rejected = runner.invoke(
        app,
        [
            "decision",
            "replay",
            str(records_path),
            "--config",
            str(config),
            "--policy",
            "production",
            "--record-id",
            "rejected",
            "--json",
        ],
    )

    assert accepted.exit_code == cli.EXIT_OK
    assert json.loads(accepted.stdout)["records"][0]["passed"] is True
    assert rejected.exit_code == cli.EXIT_CONFIDENCE
    assert json.loads(rejected.stdout)["records"][0]["passed"] is False


def test_decision_reevaluate_rejects_missing_or_invalid_recorded_state_before_provider(
    tmp_path: Path, monkeypatch
) -> None:
    config = _schema2_policy_config(tmp_path / ".pyjev.toml")

    def fail_if_called(*args, **kwargs):
        raise AssertionError("invalid state must be rejected before provider construction")

    monkeypatch.setattr(cli, "DecisionEngine", fail_if_called)
    missing_path = tmp_path / "missing.jsonl"
    write_records(missing_path, [_decision_record("missing")])
    missing = runner.invoke(app, ["decision", "reevaluate", str(missing_path), "--config", str(config)])
    invalid_path = tmp_path / "invalid.jsonl"
    write_records(
        invalid_path,
        [_decision_record("invalid", state={"wrong": "value"}, include_state=True)],
        privacy=RecordPrivacy(include_state=True),
    )
    invalid = runner.invoke(app, ["decision", "reevaluate", str(invalid_path), "--config", str(config)])

    assert missing.exit_code == cli.EXIT_USAGE
    assert "does not contain state" in _flatten_cli_output(missing.output)
    assert invalid.exit_code == cli.EXIT_USAGE
    assert "JSON Schema" in _flatten_cli_output(invalid.output)


def test_decision_reevaluate_appends_output_without_changing_source_records(tmp_path: Path, monkeypatch) -> None:
    config = _schema2_policy_config(tmp_path / ".pyjev.toml")
    source_path = tmp_path / "source.jsonl"
    source_record = _decision_record("source", state={"ticket": "a"}, include_state=True)
    write_records(source_path, [source_record], privacy=RecordPrivacy(include_state=True))
    source_contents = source_path.read_bytes()
    output_path = tmp_path / "output.jsonl"
    write_records(output_path, [_decision_record("existing")])
    new_record = _decision_record("reevaluated", confidence=0.95, model="model-2")
    captured = {}

    class FakeEngine:
        def __init__(self, *, provider, model):
            captured["provider"] = provider.name
            captured["model"] = model

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return None

    def fake_reevaluate(record, engine, **kwargs):
        captured["state"] = record._state
        captured["policy"] = kwargs["policy"]
        return new_record

    monkeypatch.setattr(cli, "DecisionEngine", FakeEngine)
    monkeypatch.setattr(cli, "reevaluate_record", fake_reevaluate)
    result = runner.invoke(
        app,
        ["decision", "reevaluate", str(source_path), "--config", str(config), "--out", str(output_path), "--json"],
    )

    assert result.exit_code == cli.EXIT_OK
    assert source_path.read_bytes() == source_contents
    assert [record.record_id for record in load_records(output_path)] == ["existing", "reevaluated"]
    assert captured["provider"] == "liquid"
    assert captured["model"] == "model-1"
    assert captured["state"] == {"ticket": "a"}
    assert captured["policy"].type == "confidence"
    assert captured["policy"].minimum == 0.8
    report = json.loads(result.stdout)
    assert report["records"][0]["changed"] is True
    assert report["records"][0]["new_binding_hash"] != report["records"][0]["original_binding_hash"]
    assert report["records"][0]["policy_passed"] is True


def _decision_test_files(tmp_path: Path) -> tuple[Path, Path]:
    config = tmp_path / ".pyjev.toml"
    config.write_text(
        "[pyjev]\nschema = 1\n\n"
        '[decision.route]\ntype = "choice"\nquestion = "Choose a route"\n\n'
        '[decision.route.options]\nyes = "Yes"\nno = "No"\n',
        encoding="utf-8",
    )
    dataset = tmp_path / "cases.jsonl"
    dataset.write_text(
        "\n".join(
            [
                json.dumps({"id": "case-1", "state": {"ticket": "a"}, "expected": "yes", "tags": ["smoke"]}),
                json.dumps({"id": "case-2", "state": {"ticket": "b"}, "expected": "no", "tags": ["slow"]}),
            ]
        ),
        encoding="utf-8",
    )
    return config, dataset


def _evaluation_report(
    *,
    case_ids: tuple[str, ...],
    accuracy: float,
    provider: str = "liquid",
    model: str = "d1.2",
    failed: bool = False,
) -> EvaluationReport:
    error = (
        BatchError("worker_error", "RuntimeError", "Worker failed; exception details are omitted.") if failed else None
    )
    case_results = tuple(
        EvaluationCaseResult(
            id=case_id,
            expected="yes",
            prediction=None if failed else "yes",
            correct=None if failed else True,
            error=error,
        )
        for case_id in case_ids
    )
    return EvaluationReport(
        decision_name="route",
        contract_hash="contract-hash",
        provider=provider,
        model=model,
        binding_hash="binding-hash",
        dataset_hash="dataset-hash",
        policy_hash=None,
        case_count=len(case_ids),
        usage={"input_tokens": 1, "output_tokens": 2, "total_tokens": 3},
        metrics={"case_count": len(case_ids), "accuracy": accuracy},
        case_results=case_results,
    )


def _fake_dataset_evaluator(monkeypatch, report: EvaluationReport, captured: dict | None = None) -> None:
    async def evaluate(decision, dataset, profile, **kwargs):
        if captured is not None:
            captured.update(
                decision=decision,
                dataset=dataset,
                profile=profile,
                kwargs=kwargs,
            )
        return report

    monkeypatch.setattr(cli, "_evaluate_dataset_async", evaluate)


def test_decision_test_reports_selected_cases_as_markdown(tmp_path: Path, monkeypatch) -> None:
    config, dataset = _decision_test_files(tmp_path)
    captured = {}
    report = _evaluation_report(case_ids=("case-1",), accuracy=1.0)
    _fake_dataset_evaluator(monkeypatch, report, captured)

    result = runner.invoke(
        app,
        [
            "decision",
            "test",
            "route",
            "--dataset",
            str(dataset),
            "--config",
            str(config),
            "--provider",
            "liquid",
            "--model",
            "d1.2",
            "--concurrency",
            "2",
            "--tag",
            "smoke",
            "--case",
            "case-1",
            "--fail-fast",
            "--markdown",
            "--include-cases",
        ],
    )

    assert result.exit_code == 0
    assert "# Evaluation report: route" in result.stdout
    assert "case-1" in result.stdout
    assert "case-2" not in result.stdout
    assert captured["profile"].name == "liquid"
    assert captured["decision"].model == "d1.2"
    assert [case.id for case in captured["dataset"].cases] == ["case-1"]
    assert captured["kwargs"]["concurrency"] == 2
    assert captured["kwargs"]["fail_fast"]


def test_decision_test_applies_explicit_named_policy_and_configured_provider(tmp_path: Path, monkeypatch) -> None:
    config, dataset = _decision_test_files(tmp_path)
    config.write_text(
        '[pyjev]\nschema = 2\ndefault_provider = "typesafe"\n\n'
        '[decision.route]\ntype = "choice"\nquestion = "Choose a route"\npolicy = "production"\n\n'
        '[decision.route.options]\nyes = "Yes"\nno = "No"\n\n'
        '[policy.production]\ntype = "confidence"\nminimum = 0.7\n\n'
        '[policy.strict]\ntype = "confidence"\nminimum = 0.9\n',
        encoding="utf-8",
    )
    captured = {}
    report = _evaluation_report(case_ids=("case-1", "case-2"), accuracy=1.0, provider="typesafe")
    _fake_dataset_evaluator(monkeypatch, report, captured)

    result = runner.invoke(
        app,
        ["decision", "test", "route", "--dataset", str(dataset), "--config", str(config), "--policy", "strict"],
    )

    assert result.exit_code == 0
    assert captured["profile"].name == "typesafe"
    assert captured["kwargs"]["policy"].minimum == 0.9


def test_decision_test_execution_failure_exits_one_with_json_report(tmp_path: Path, monkeypatch) -> None:
    config, dataset = _decision_test_files(tmp_path)
    _fake_dataset_evaluator(monkeypatch, _evaluation_report(case_ids=("case-1",), accuracy=0.0, failed=True))

    result = runner.invoke(
        app,
        ["decision", "test", "route", "--dataset", str(dataset), "--config", str(config), "--json", "--include-cases"],
    )

    assert result.exit_code == cli.EXIT_RUNTIME_ERROR
    payload = json.loads(result.stdout)
    assert payload["case_results"][0]["error"]["kind"] == "worker_error"
    assert "sensitive" not in result.stdout


def test_decision_test_quality_failure_exits_four_and_keeps_json_valid(tmp_path: Path, monkeypatch) -> None:
    config, dataset = _decision_test_files(tmp_path)
    _fake_dataset_evaluator(monkeypatch, _evaluation_report(case_ids=("case-1",), accuracy=0.5))

    result = runner.invoke(
        app,
        [
            "decision",
            "test",
            "route",
            "--dataset",
            str(dataset),
            "--config",
            str(config),
            "--json",
            "--min-accuracy",
            "0.8",
        ],
    )

    assert result.exit_code == cli.EXIT_QUALITY
    assert json.loads(result.stdout)["metrics"]["accuracy"] == 0.5
    assert "Quality assertion failed" in result.output


def _save_cli_diff_baseline(path: Path, *, correct: bool, accuracy: float) -> Path:
    report = EvaluationReport(
        decision_name="route",
        contract_hash="contract-hash",
        provider="typesafe",
        model="diff-model",
        binding_hash="binding-hash",
        dataset_hash="same-dataset",
        policy_hash=None,
        case_count=1,
        usage={"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
        metrics={"accuracy": accuracy},
        case_results=(
            EvaluationCaseResult(
                id="case-1",
                expected="yes",
                prediction="yes" if correct else "no",
                correct=correct,
            ),
        ),
    )
    return save_baseline(path, report)


def _cli_diff_paths(
    tmp_path: Path,
    *,
    before_correct: bool,
    after_correct: bool,
    before_accuracy: float,
    after_accuracy: float,
) -> tuple[Path, Path]:
    before = _save_cli_diff_baseline(tmp_path / "before.json", correct=before_correct, accuracy=before_accuracy)
    after = _save_cli_diff_baseline(tmp_path / "after.json", correct=after_correct, accuracy=after_accuracy)
    return before, after


def test_decision_diff_fail_on_regression_exits_four_with_json(tmp_path: Path) -> None:
    before, after = _cli_diff_paths(
        tmp_path,
        before_correct=True,
        after_correct=False,
        before_accuracy=1.0,
        after_accuracy=0.0,
    )

    result = runner.invoke(app, ["decision", "diff", str(before), str(after), "--json", "--fail-on-regression"])

    assert result.exit_code == cli.EXIT_QUALITY
    assert json.loads(result.stdout)["summary"]["regressed"] == 1
    assert "Quality assertion failed" in result.output


def test_decision_diff_max_regressions_assertion_exits_four(tmp_path: Path) -> None:
    before, after = _cli_diff_paths(
        tmp_path,
        before_correct=True,
        after_correct=False,
        before_accuracy=1.0,
        after_accuracy=0.0,
    )

    result = runner.invoke(app, ["decision", "diff", str(before), str(after), "--max-regressions", "0"])

    assert result.exit_code == cli.EXIT_QUALITY
    assert "regressions 1 exceed maximum 0" in result.output


def test_decision_diff_minimum_accuracy_delta_assertion_exits_four(tmp_path: Path) -> None:
    before, after = _cli_diff_paths(
        tmp_path,
        before_correct=True,
        after_correct=True,
        before_accuracy=0.8,
        after_accuracy=0.7,
    )

    result = runner.invoke(app, ["decision", "diff", str(before), str(after), "--min-accuracy-delta", "0"])

    assert result.exit_code == cli.EXIT_QUALITY
    assert "accuracy delta -0.100 is below required +0.000" in result.output


def test_decision_diff_successful_comparison_exits_zero(tmp_path: Path) -> None:
    before, after = _cli_diff_paths(
        tmp_path,
        before_correct=False,
        after_correct=True,
        before_accuracy=0.25,
        after_accuracy=0.75,
    )

    result = runner.invoke(
        app,
        [
            "decision",
            "diff",
            str(before),
            str(after),
            "--markdown",
            "--include-cases",
            "--tolerance",
            "0.1",
            "--metric-tolerance",
            "accuracy=0.05",
        ],
    )

    assert result.exit_code == 0
    assert "# Evaluation diff: route" in result.stdout
    assert "| Improved | 1 |" in result.stdout
    assert "case-1" in result.stdout


def _decision_check_report(dataset_identity: str, *, regressed: bool) -> EvaluationReport:
    case_results = (
        EvaluationCaseResult(
            id="case-1",
            expected="yes",
            prediction="no" if regressed else "yes",
            correct=not regressed,
        ),
        EvaluationCaseResult(id="case-2", expected="no", prediction="no", correct=True),
    )
    return EvaluationReport(
        decision_name="route",
        contract_hash="contract-hash",
        provider="typesafe",
        model="check-model",
        binding_hash="binding-hash",
        dataset_hash=dataset_identity,
        policy_hash=None,
        case_count=2,
        usage={"input_tokens": 2, "output_tokens": 2, "total_tokens": 4},
        metrics={"case_count": 2, "accuracy": 0.5 if regressed else 1.0},
        case_results=case_results,
    )


def _decision_check_files(tmp_path: Path) -> tuple[Path, Path, Path]:
    config, dataset_path = _decision_test_files(tmp_path)
    _, dataset, _, _, _, _ = cli._prepare_evaluation_request(
        "route",
        dataset_path,
        config,
        provider=None,
        model=None,
        policy_name=None,
        tags=None,
        case_ids=None,
        min_accuracy=None,
        max_error_rate=None,
        images=False,
    )
    baseline = save_baseline(
        tmp_path / "baseline.json",
        _decision_check_report(cli.dataset_hash(dataset), regressed=False),
    )
    return config, dataset_path, baseline


def test_decision_check_quality_failure_returns_four_with_summary(tmp_path: Path, monkeypatch) -> None:
    config, dataset, baseline = _decision_check_files(tmp_path)
    _, selected_dataset, _, _, _, _ = cli._prepare_evaluation_request(
        "route",
        dataset,
        config,
        provider=None,
        model=None,
        policy_name=None,
        tags=None,
        case_ids=None,
        min_accuracy=None,
        max_error_rate=None,
        images=False,
    )
    report = _decision_check_report(cli.dataset_hash(selected_dataset), regressed=True)
    _fake_dataset_evaluator(monkeypatch, report)

    result = runner.invoke(
        app,
        [
            "decision",
            "check",
            "route",
            "--dataset",
            str(dataset),
            "--baseline",
            str(baseline),
            "--config",
            str(config),
            "--json",
            "--fail-on-regression",
        ],
    )

    assert result.exit_code == cli.EXIT_QUALITY
    assert json.loads(result.stdout)["summary"]["regressed"] == 1
    assert "Quality assertion failed" in result.output


def test_decision_check_success_returns_compact_summary(tmp_path: Path, monkeypatch) -> None:
    config, dataset, baseline = _decision_check_files(tmp_path)
    _, selected_dataset, _, _, _, _ = cli._prepare_evaluation_request(
        "route",
        dataset,
        config,
        provider=None,
        model=None,
        policy_name=None,
        tags=None,
        case_ids=None,
        min_accuracy=None,
        max_error_rate=None,
        images=False,
    )
    _fake_dataset_evaluator(monkeypatch, _decision_check_report(cli.dataset_hash(selected_dataset), regressed=False))

    result = runner.invoke(
        app,
        ["decision", "check", "route", "--dataset", str(dataset), "--baseline", str(baseline), "--config", str(config)],
    )

    assert result.exit_code == 0
    assert "Regressed: 0" in result.stdout
    assert "Improved: 0" in result.stdout
    assert "case-1" not in result.stdout


def test_decision_check_rejects_stale_baseline_before_evaluation(tmp_path: Path, monkeypatch) -> None:
    config, dataset, baseline = _decision_check_files(tmp_path)
    save_baseline(baseline, _decision_check_report("stale-dataset", regressed=False))
    captured: dict = {}
    _fake_dataset_evaluator(monkeypatch, _decision_check_report("stale-dataset", regressed=False), captured)

    result = runner.invoke(
        app,
        ["decision", "check", "route", "--dataset", str(dataset), "--baseline", str(baseline), "--config", str(config)],
        color=False,
    )

    assert result.exit_code == 2
    assert "different evaluation dataset" in _flatten_cli_output(result.output)
    assert captured == {}


def _decision_calibration_files(tmp_path: Path) -> tuple[Path, Path, str]:
    config, dataset_path = _decision_test_files(tmp_path)
    _, dataset, _, _, _, _ = cli._prepare_evaluation_request(
        "route",
        dataset_path,
        config,
        provider=None,
        model=None,
        policy_name=None,
        tags=None,
        case_ids=None,
        min_accuracy=None,
        max_error_rate=None,
        images=False,
    )
    return config, dataset_path, cli.dataset_hash(dataset)


def _decision_calibration_report(dataset_identity: str, *, all_incorrect: bool = False) -> EvaluationReport:
    return EvaluationReport(
        decision_name="route",
        contract_hash="contract-hash",
        provider="typesafe",
        model="calibration-model",
        binding_hash="binding-hash",
        dataset_hash=dataset_identity,
        policy_hash=None,
        case_count=2,
        usage={"input_tokens": 2, "output_tokens": 2, "total_tokens": 4},
        metrics={"accuracy": 0.0 if all_incorrect else 0.5},
        case_results=(
            EvaluationCaseResult(
                id="case-1",
                expected="yes",
                prediction="no" if all_incorrect else "yes",
                confidence=0.9,
                correct=not all_incorrect,
            ),
            EvaluationCaseResult(
                id="case-2",
                expected="no",
                prediction="yes",
                confidence=0.4,
                correct=False,
            ),
        ),
    )


def test_decision_calibrate_writes_policy_artifact_without_changing_config(tmp_path: Path, monkeypatch) -> None:
    config, dataset, dataset_identity = _decision_calibration_files(tmp_path)
    report = _decision_calibration_report(dataset_identity)
    _fake_dataset_evaluator(monkeypatch, report)
    original_config = config.read_bytes()
    policy_artifact = tmp_path / "artifacts" / "route-policy.json"

    result = runner.invoke(
        app,
        [
            "decision",
            "calibrate",
            "route",
            "--dataset",
            str(dataset),
            "--config",
            str(config),
            "--target-error-rate",
            "0",
            "--min-accepted",
            "1",
            "--json",
            "--policy-output",
            str(policy_artifact),
            "--policy-name",
            "route-confidence",
        ],
    )

    assert result.exit_code == 0
    assert json.loads(result.stdout)["selected_threshold"] == 0.9
    artifact = json.loads(policy_artifact.read_text(encoding="utf-8"))
    assert artifact["name"] == "route-confidence"
    assert artifact["policy"] == {"type": "confidence", "minimum": 0.9}
    assert artifact["calibration"]["accepted_count"] == 1
    assert config.read_bytes() == original_config


def test_decision_calibrate_unattainable_target_returns_four_without_artifact(tmp_path: Path, monkeypatch) -> None:
    config, dataset, dataset_identity = _decision_calibration_files(tmp_path)
    report = _decision_calibration_report(dataset_identity, all_incorrect=True)
    _fake_dataset_evaluator(monkeypatch, report)
    policy_artifact = tmp_path / "unattainable-policy.json"

    result = runner.invoke(
        app,
        [
            "decision",
            "calibrate",
            "route",
            "--dataset",
            str(dataset),
            "--config",
            str(config),
            "--target-error-rate",
            "0",
            "--policy-output",
            str(policy_artifact),
            "--json",
        ],
    )

    assert result.exit_code == cli.EXIT_QUALITY
    assert json.loads(result.stdout)["status"] == "target_error_unattainable"
    assert not policy_artifact.exists()


def test_decision_calibrate_refuses_to_overwrite_config(tmp_path: Path, monkeypatch) -> None:
    config, dataset, dataset_identity = _decision_calibration_files(tmp_path)
    captured: dict = {}
    _fake_dataset_evaluator(monkeypatch, _decision_calibration_report(dataset_identity), captured)
    original_config = config.read_bytes()

    result = runner.invoke(
        app,
        [
            "decision",
            "calibrate",
            "route",
            "--dataset",
            str(dataset),
            "--config",
            str(config),
            "--target-error-rate",
            "0",
            "--policy-output",
            str(config),
        ],
    )

    assert result.exit_code == 2
    assert "must not overwrite the config or dataset" in _flatten_cli_output(result.output)
    assert captured == {}
    assert config.read_bytes() == original_config


def _decision_benchmark_report(
    provider: str, dataset_identity: str, *, requested_model: str | None = None
) -> EvaluationReport:
    return EvaluationReport(
        decision_name="route",
        contract_hash="contract-hash",
        provider=provider,
        model=f"{provider}-model",
        binding_hash=f"{provider}-binding",
        requested_model=requested_model,
        dataset_hash=dataset_identity,
        policy_hash=None,
        case_count=2,
        usage={"input_tokens": 4, "output_tokens": 2, "total_tokens": 6},
        metrics={"case_count": 2, "accuracy": 1.0},
        case_results=(
            EvaluationCaseResult(id="case-1", expected="yes", prediction="yes", correct=True),
            EvaluationCaseResult(id="case-2", expected="no", prediction="no", correct=True),
        ),
    )


def test_decision_benchmark_runs_only_explicitly_selected_providers(tmp_path: Path, monkeypatch) -> None:
    config, dataset, _ = _decision_calibration_files(tmp_path)
    executed: list[str] = []

    async def evaluate(decision, evaluation_dataset, profile, **kwargs):
        executed.append(profile.name)
        return _decision_benchmark_report(profile.name, cli.dataset_hash(evaluation_dataset))

    monkeypatch.setattr(cli, "_evaluate_dataset_async", evaluate)
    result = runner.invoke(
        app,
        [
            "decision",
            "benchmark",
            "route",
            "--dataset",
            str(dataset),
            "--config",
            str(config),
            "--provider",
            "typesafe",
            "--provider",
            "liquid",
            "--json",
        ],
    )

    assert result.exit_code == 0
    assert executed == ["typesafe", "liquid"]
    runs = json.loads(result.stdout)["runs"]
    assert [run["provider"] for run in runs] == ["typesafe", "liquid"]
    assert all(run["usage"]["total_tokens"] == 6 for run in runs)
    assert all(run["client_observed_latency"]["scope"] == "evaluation_end_to_end" for run in runs)


def test_decision_benchmark_resolves_each_provider_model_binding_independently(tmp_path: Path, monkeypatch) -> None:
    config, dataset, _ = _decision_calibration_files(tmp_path)
    executed: list[tuple[str, str | None]] = []

    async def evaluate(decision, evaluation_dataset, profile, **kwargs):
        model = kwargs["model"]
        executed.append((profile.name, model))
        return _decision_benchmark_report(
            profile.name,
            cli.dataset_hash(evaluation_dataset),
            requested_model=model,
        )

    monkeypatch.setattr(cli, "_evaluate_dataset_async", evaluate)
    result = runner.invoke(
        app,
        [
            "decision",
            "benchmark",
            "route",
            "--dataset",
            str(dataset),
            "--config",
            str(config),
            "--binding",
            "typesafe:jev-latest",
            "--binding",
            "liquid:d1.2",
            "--json",
        ],
    )

    assert result.exit_code == cli.EXIT_OK
    assert executed == [("typesafe", "jev-latest"), ("liquid", "d1.2")]
    runs = json.loads(result.stdout)["runs"]
    assert [run["provider"] for run in runs] == ["typesafe", "liquid"]
    assert [run["requested_model"] for run in runs] == ["jev-latest", "d1.2"]
    assert [run["model"] for run in runs] == ["typesafe-model", "liquid-model"]


def test_decision_benchmark_requires_explicit_provider_without_default_fallback(tmp_path: Path, monkeypatch) -> None:
    config, dataset, _ = _decision_calibration_files(tmp_path)
    executed: list[str] = []

    async def evaluate(decision, evaluation_dataset, profile, **kwargs):
        executed.append(profile.name)
        return _decision_benchmark_report(profile.name, cli.dataset_hash(evaluation_dataset))

    monkeypatch.setattr(cli, "_evaluate_dataset_async", evaluate)
    result = runner.invoke(
        app,
        ["decision", "benchmark", "route", "--dataset", str(dataset), "--config", str(config)],
    )

    assert result.exit_code == 2
    assert "Specify at least one provider explicitly" in result.output
    assert executed == []


def test_decision_benchmark_does_not_fallback_after_explicit_provider_failure(tmp_path: Path, monkeypatch) -> None:
    config, dataset, _ = _decision_calibration_files(tmp_path)
    executed: list[str] = []

    async def evaluate(decision, evaluation_dataset, profile, **kwargs):
        executed.append(profile.name)
        raise CredentialError("provider credential unavailable")

    monkeypatch.setattr(cli, "_evaluate_dataset_async", evaluate)
    result = runner.invoke(
        app,
        [
            "decision",
            "benchmark",
            "route",
            "--dataset",
            str(dataset),
            "--config",
            str(config),
            "--provider",
            "liquid",
        ],
    )

    assert result.exit_code == cli.EXIT_RUNTIME_ERROR
    assert executed == ["liquid"]


def test_provider_list_and_show_report_capabilities_as_json() -> None:
    listed = runner.invoke(app, ["provider", "list", "--json"])
    assert listed.exit_code == 0
    profiles = json.loads(listed.stdout)
    assert [profile["name"] for profile in profiles] == ["liquid", "typesafe"]
    liquid = next(profile for profile in profiles if profile["name"] == "liquid")
    assert liquid["primitives"] == ["choice", "noul", "score"]
    assert liquid["model_listing"] is False
    assert "api_key" not in liquid

    shown = runner.invoke(app, ["provider", "show", "liquid", "--json"])
    assert shown.exit_code == 0
    assert json.loads(shown.stdout) == cli.get_provider_profile("liquid").to_dict()

    human = runner.invoke(app, ["provider", "show", "liquid"])
    assert human.exit_code == 0
    assert "capabilities.model_listing: False" in human.stdout


def test_provider_option_selects_the_requested_engine(monkeypatch) -> None:
    construction: dict[str, object] = {}

    class FakeEngine:
        def __init__(self, *, provider, model):
            construction.update(provider=provider, model=model)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return None

        def choice(self, question, *, state, choices):
            del question, state, choices
            return ChoiceResult(
                value="first",
                confidence=0.9,
                probabilities={"first": 0.9, "second": 0.1},
                model="engine-model",
                usage={},
                raw={"choice": "first"},
            )

    monkeypatch.setattr(cli, "DecisionEngine", FakeEngine)
    result = runner.invoke(
        app,
        [
            "choice",
            "Pick one",
            "--option",
            "first",
            "--option",
            "second",
            "--state",
            "sample",
            "--provider",
            "liquid",
            "--model",
            "liquid-model",
            "--json",
        ],
    )

    assert result.exit_code == 0
    assert construction == {"provider": "liquid", "model": "liquid-model"}
    assert json.loads(result.stdout)["choice"] == "first"


def test_models_rejects_profiles_without_verified_model_listing(monkeypatch) -> None:
    def unexpected_engine(**kwargs):
        raise AssertionError(f"provider adapter must not be constructed: {kwargs}")

    monkeypatch.setattr(cli, "DecisionEngine", unexpected_engine)
    result = runner.invoke(app, ["models", "--provider", "liquid"])

    assert result.exit_code == cli.EXIT_USAGE
    assert "does not support model listing" in result.output
