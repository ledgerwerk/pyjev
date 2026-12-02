from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_documentation_tree_and_build_script_are_present() -> None:
    expected = {
        "index.md",
        "structured-content.md",
        "providers.md",
        "evaluation.md",
        "recording.md",
        "why-pyjev.md",
        "getting-started.md",
        "concepts.md",
        "python-api.md",
        "images.md",
        "cli.md",
        "named-decisions.md",
        "patterns.md",
        "confidence.md",
        "authentication.md",
        "agent-skill.md",
        "debugging.md",
        "examples.md",
        "recipes.md",
        "comparisons.md",
        "development.md",
        "changelog.md",
    }
    assert expected <= {path.name for path in (ROOT / "docs").iterdir()}
    script = (ROOT / "docs" / "make.py").read_text(encoding="utf-8")
    assert "Path(__file__).resolve().parents[1]" in script
    assert '"-m",\n        "sphinx"' in script
    assert '"-W"' in script


def test_v020_pages_are_in_navigation_and_cross_linked() -> None:
    index = (ROOT / "docs" / "index.md").read_text(encoding="utf-8")
    providers = (ROOT / "docs" / "providers.md").read_text(encoding="utf-8")
    evaluation = (ROOT / "docs" / "evaluation.md").read_text(encoding="utf-8")
    recording = (ROOT / "docs" / "recording.md").read_text(encoding="utf-8")
    toctree = index.split("```{toctree}", 1)[1].split("```", 1)[0]

    for page in ("providers", "evaluation", "recording"):
        assert page in toctree.split()
        assert f"]({page}.md)" in index
    assert "[Authentication](authentication.md)" in providers
    assert "[CLI and exit codes](cli.md)" in providers
    assert "[CLI and exit codes](cli.md)" in evaluation.replace("\n", " ")
    assert "[provider capabilities](providers.md)" in evaluation
    assert "[Evaluation workflows](evaluation.md)" in recording
    assert "[Authentication](authentication.md)" in recording


def test_v020_migration_guidance_and_examples_cover_compatibility_and_policy() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    providers = (ROOT / "docs" / "providers.md").read_text(encoding="utf-8")
    examples = (ROOT / "docs" / "examples.md").read_text(encoding="utf-8")
    examples_readme = (ROOT / "examples" / "README.md").read_text(encoding="utf-8")

    assert "schema 1 projects continue to resolve to TypeSafe" in readme
    assert "preserving documented v0.1 defaults" in readme
    assert "Schema 1 remains TypeSafe-default" in providers
    assert "Schema 2 may select a project default provider" in providers
    assert "No provider is selected implicitly based on credentials" in providers
    assert "does not silently switch providers" in readme
    assert "support_triage.py" in examples
    assert "Low-confidence intent or severity leads to human review" in examples
    assert "the example does not call a handler" in examples
    assert "grounded_extraction.py" in examples
    assert "four-candidate limit fails locally instead of truncating" in examples
    assert "Only `--send` makes a provider request" in examples
    assert "grounded_extraction.py --show-candidates" in examples_readme


def test_documentation_emphasizes_decision_contracts_and_boundaries() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    comparison = (ROOT / "docs" / "comparisons.md").read_text(encoding="utf-8")
    skill = (ROOT / "skills" / "pyjev" / "SKILL.md").read_text(encoding="utf-8")
    patterns = (ROOT / "docs" / "patterns.md").read_text(encoding="utf-8")
    recipes = (ROOT / "docs" / "recipes.md").read_text(encoding="utf-8")
    examples = (ROOT / "examples" / "README.md").read_text(encoding="utf-8")
    assert readme.index("decision contracts") < readme.index("When a named contract is not the right abstraction")
    assert "`typesafe-sdk`" in readme
    assert "official" in readme
    assert "version **0.6.2**" in comparison
    assert "not interchangeable" in comparison
    assert "pyjev decision compile" in skill
    assert "confidence" in skill.lower()
    assert "docs/recipes.md" in readme
    assert "Intent routing" in patterns
    assert "Composite scoring" in patterns
    assert "Confidence-gated routing" in patterns
    assert "Speculative fan-out" in patterns
    assert "## Classify" in recipes
    assert "## Match" in recipes
    assert "## Route" in recipes and "never calls `application_dispatch`" in recipes
    assert "## Rerank" in recipes
    assert "## Screen" in recipes and "security boundary" in recipes
    assert "support_triage.py" in examples


def test_why_pyjev_page_and_cross_links_explain_the_product_boundary() -> None:
    why = (ROOT / "docs" / "why-pyjev.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    index = (ROOT / "docs" / "index.md").read_text(encoding="utf-8")
    getting_started = (ROOT / "docs" / "getting-started.md").read_text(encoding="utf-8")
    comparison = (ROOT / "docs" / "comparisons.md").read_text(encoding="utf-8")
    agent_guidance = (ROOT / "docs" / "agent-skill.md").read_text(encoding="utf-8")
    skill = (ROOT / "skills" / "pyjev" / "SKILL.md").read_text(encoding="utf-8")
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")

    assert "decision contract" in why.lower()
    assert "offline" in why.lower() and "fingerprint" in why.lower()
    assert "shell" in why.lower() and "python" in why.lower()
    assert "caller" in why.lower() and "policy" in why.lower()
    assert "recipes" in why.lower()
    assert "box" in why.lower()
    assert "typesafe-sdk" in why
    assert "Use `typesafe-sdk` directly" in why
    assert "[Why pyjev?](docs/why-pyjev.md)" in readme
    assert "why-pyjev" in index
    assert "[Why pyjev?](why-pyjev.md)" in getting_started
    assert "[Why pyjev?](why-pyjev.md)" in comparison
    assert "[Why pyjev?](why-pyjev.md)" in agent_guidance
    assert "Use `typesafe-sdk` directly" in skill
    assert "Do not reimplement SDK transport" in skill
    assert "calling `typesafe-sdk` directly may be simpler" in readme
    assert "Intentionally delegated to the SDK" in comparison
    assert 'readme = "README.md"' in project


def test_decision_lifecycle_recording_metadata_and_release_gates_are_documented() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    cli = (ROOT / "docs" / "cli.md").read_text(encoding="utf-8")
    recording = (ROOT / "docs" / "recording.md").read_text(encoding="utf-8")
    evaluation = (ROOT / "docs" / "evaluation.md").read_text(encoding="utf-8")
    skill = (ROOT / "skills" / "pyjev" / "SKILL.md").read_text(encoding="utf-8")
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")

    assert readme.index("Run decisions through a lifecycle") < readme.index(
        "Run the same contract with another provider"
    )
    assert "pyjev decision baseline" in readme
    assert "decision replay" in cli and "decision reevaluate" in cli
    assert "makes no provider calls" in cli
    assert "append_record" in recording and "--record-state" in recording and "--record-raw" in recording
    assert "append-only output log" in recording
    assert "--binding typesafe:jev-latest" in evaluation
    assert "Replay reconstructs" in skill and "caller code still owns" in skill
    assert 'description = "Decisions as Code for System One models in Python."' in project
    assert "ruff format --check ." in workflow
    assert "python docs/make.py" in workflow
    assert "python -m build" in workflow and "twine check dist/*" in workflow


def test_readme_fenced_code_blocks_are_balanced() -> None:
    opening: tuple[str, int, int] | None = None
    for line_number, line in enumerate((ROOT / "README.md").read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.lstrip()
        if not stripped or stripped[0] not in "`~":
            continue
        marker = stripped[0]
        marker_length = len(stripped) - len(stripped.lstrip(marker))
        if marker_length < 3:
            continue
        if opening is None:
            opening = (marker, marker_length, line_number)
        elif marker == opening[0] and marker_length >= opening[1]:
            opening = None

    assert opening is None, f"Unclosed Markdown fence opened at README.md:{opening[2] if opening else '?'}"


def test_image_documentation_covers_opt_in_and_experimental_status() -> None:
    images = (ROOT / "docs" / "images.md").read_text(encoding="utf-8")
    index = (ROOT / "docs" / "index.md").read_text(encoding="utf-8")
    assert "TypeSafe-Danger-Zone-Images" in images
    assert "dreamer-ready" in images.lower()
    assert "assets=" in images
    assert "images" in index


def test_box_and_structured_content_documentation_boundaries() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8").lower()
    structured = ROOT / "docs" / "structured-content.md"
    images = (ROOT / "docs" / "images.md").read_text(encoding="utf-8").lower()
    confidence = (ROOT / "docs" / "confidence.md").read_text(encoding="utf-8").lower()
    named = (ROOT / "docs" / "named-decisions.md").read_text(encoding="utf-8").lower()
    why = (ROOT / "docs" / "why-pyjev.md").read_text(encoding="utf-8").lower()
    docs_guidance = (ROOT / "docs" / "agent-skill.md").read_text(encoding="utf-8").lower()
    skill = (ROOT / "skills" / "pyjev" / "SKILL.md").read_text(encoding="utf-8").lower()

    assert "box" in readme and "structured question content" in readme
    assert structured.exists()
    assert "https://docs.typesafe.ai/primitives/advanced" in structured.read_text(encoding="utf-8")
    assert "box" in images and "not found" in images and "noul" in images
    assert "box" in confidence
    assert "structured" in named
    assert "bundles of those primitives, not typesafe's `box` primitive" not in why
    assert "box" in docs_guidance and "structured" in docs_guidance
    assert "box" in skill and "structured" in skill
