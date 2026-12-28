from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from doc_keeper import (
    AVAILABLE_DECISION_BRANCHES,
    DocKeeperConfigError,
    audit_repository,
    classify_doc_reality_diff,
    extract_repo_claims,
    load_doc_machine_config,
    resolve_doc_machine_dispatch,
)
from doc_keeper.classifier import _parse_minimal_toml_doc_keeper
from doc_keeper.cli import main as cli_main


def test_three_cause_classifier_and_combinable_decision_rules():
    assert "local_taskplan" in AVAILABLE_DECISION_BRANCHES
    assert "local_doc_update" in AVAILABLE_DECISION_BRANCHES

    # Cause 1: Unintended Erosion
    c1 = classify_doc_reality_diff(
        claim_statement="Function `parse_invoice()` exists",
        doc_source="README.md",
        reality_matches_doc=False,
        previously_worked_in_reality=True,
    )
    assert c1["cause"] == "unintended_erosion"
    assert c1["dispatch"]["selected_branches"] == ["local_taskplan", "user_notification"]
    assert c1["dispatch"]["priority"] == "P1"

    # Cause 2: Planned Terraforming Pending
    c2 = classify_doc_reality_diff(
        claim_statement="Function `future_quantum_router()` exists",
        doc_source="README.md",
        reality_matches_doc=False,
        planned_in_roadmap_or_decisions=True,
        linked_task_id="T-900",
    )
    assert c2["cause"] == "planned_terraforming_pending"
    assert c2["dispatch"]["selected_branches"] == ["local_taskplan"]
    assert c2["dispatch"]["priority"] == "P2"

    # Cause 3: Completed Terraforming Doc Lag
    c3 = classify_doc_reality_diff(
        claim_statement="Old signature `run_v1()`",
        doc_source="README.md",
        reality_matches_doc=False,
        code_has_newer_intentional_change=True,
        task_status="done",
    )
    assert c3["cause"] == "completed_terraforming_doc_lag"
    assert c3["dispatch"]["selected_branches"] == ["local_doc_update"]

    # Developer wishes_redirect override
    disp = resolve_doc_machine_dispatch(
        cause="unintended_erosion",
        task_action="create_bugfix_terraforming_task",
        config_override={"wishes_redirect": {"enabled": True, "target_mode": "local_genie_pipeline"}},
        active_tier="ocean-dev",
    )
    assert disp["dispatch_mode"] == "wishes_redirect"
    assert disp["developer_redirect_active"] is True


def test_generic_repo_extractor_and_three_cause_audit(tmp_path: Path):
    # Initialize a real temporary git repo to test all 3 causes end-to-end on a clean committed working tree!
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True)

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "engine.py").write_text(
        "def active_feature():\n    return True\n\ndef eroded_helper():\n    return 1\n",
        encoding="utf-8",
    )
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text("name: CI\n", encoding="utf-8")
    (tmp_path / ".ruff.toml").write_text("line-length = 100\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-m", "initial"], check=True, capture_output=True)

    # Remove eroded_helper() unintentionally (exists in Python git history -> Cause 1 unintended_erosion)
    (src_dir / "engine.py").write_text("def active_feature():\n    return True\n", encoding="utf-8")
    # Commit TODO.md and README.md so `git log` runs against a realistic committed repository
    (tmp_path / "TODO.md").write_text("- [ ] Implement `planned_feature` in next milestone\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "# Demo\n"
        "See `src/engine.py`, `.github/workflows/ci.yml`, `.ruff.toml`, and `active_feature()`.\n"
        "Also calls `eroded_helper()`, `planned_feature()`, and `legacy_renamed_func()`.\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-m", "refactor and docs"], check=True, capture_output=True)

    claims = extract_repo_claims(tmp_path)
    assert len(claims) == 7

    report = audit_repository(tmp_path)
    assert report["schema"] == "ellmos.doc-keeper-audit-report.v1"
    assert report["summary"]["total_claims_probed"] == 7
    assert report["summary"]["aligned_claims"] == 4
    assert report["summary"]["ignored_claims"] == 0
    assert report["summary"]["unintended_erosion"] == 1
    assert report["summary"]["planned_terraforming_pending"] == 1
    assert report["summary"]["completed_terraforming_doc_lag"] == 1

    # Verify CLI execution (report-only default returns 0; --fail-on-findings returns 1)
    out_file = tmp_path / "report.json"
    rc = cli_main(["audit", str(tmp_path), "--output", str(out_file)])
    assert rc == 0
    saved = json.loads(out_file.read_text(encoding="utf-8"))
    assert saved["summary"]["aligned_claims"] == 4
    assert cli_main(["audit", str(tmp_path), "--json", "--fail-on-findings"]) == 1


def test_fail_closed_config_validation_and_deep_merge(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    # 1. Deep-merge preserves sibling cause_routing rules instead of clobbering them
    cfg = load_doc_machine_config(
        config_override={
            "decision_processing_rules": {
                "cause_routing": {
                    "unintended_erosion": {
                        "branches": ["local_taskplan"],
                        "reason": "Nur Task ohne Benachrichtigung.",
                    }
                }
            }
        }
    )
    cr = cfg["decision_processing_rules"]["cause_routing"]
    assert cr["unintended_erosion"]["branches"] == ["local_taskplan"]
    assert cr["planned_terraforming_pending"]["branches"] == ["local_taskplan"]
    assert cr["completed_terraforming_doc_lag"]["branches"] == ["local_doc_update"]

    # 2. Corrupt JSON in config/doc_machine.config.json fails closed in load, extract_repo_claims, and CLI
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "doc_machine.config.json").write_text("{broken json", encoding="utf-8")
    with pytest.raises(DocKeeperConfigError, match="invalid JSON"):
        load_doc_machine_config(tmp_path)
    with pytest.raises(DocKeeperConfigError, match="invalid JSON"):
        extract_repo_claims(tmp_path)
    assert cli_main(["rules", str(tmp_path)]) == 2
    assert "ERROR:" in capsys.readouterr().err
    assert cli_main(["audit", str(tmp_path), "--json"]) == 2
    assert "ERROR:" in capsys.readouterr().err

    # 3. Corrupt `.doc-keeper.json` also fails closed
    (cfg_dir / "doc_machine.config.json").unlink()
    (tmp_path / ".doc-keeper.json").write_text('["not-an-object"]', encoding="utf-8")
    with pytest.raises(DocKeeperConfigError, match="must be a JSON/TOML object"):
        load_doc_machine_config(tmp_path)
    (tmp_path / ".doc-keeper.json").unlink()

    # 4. Unknown keys (top-level and nested), unknown causes, unknown branches, and invalid types fail closed
    with pytest.raises(DocKeeperConfigError, match="Unknown configuration key"):
        load_doc_machine_config(config_override={"unknown_typo_key": True})

    with pytest.raises(DocKeeperConfigError, match="Unknown key\\(s\\) in `claim_exceptions`"):
        load_doc_machine_config(config_override={"claim_exceptions": {"ignore_path": ["foo.toml"]}})

    with pytest.raises(DocKeeperConfigError, match="Unknown key\\(s\\) in `decision_processing_rules`"):
        load_doc_machine_config(config_override={"decision_processing_rules": {"cause_routings": {}}})

    with pytest.raises(DocKeeperConfigError, match="Unknown key\\(s\\) in `cause_routing.unintended_erosion`"):
        load_doc_machine_config(
            config_override={
                "decision_processing_rules": {
                    "cause_routing": {"unintended_erosion": {"branch": ["local_taskplan"]}}
                }
            }
        )

    with pytest.raises(DocKeeperConfigError, match="Unknown cause\\(s\\)"):
        load_doc_machine_config(config_override={"user_notification": {"notify_on_causes": ["bogus_cause"]}})

    with pytest.raises(DocKeeperConfigError, match="Unknown decision branch"):
        load_doc_machine_config(
            config_override={
                "decision_processing_rules": {
                    "cause_routing": {
                        "unintended_erosion": {"branches": ["non_existent_branch"]}
                    }
                }
            }
        )

    with pytest.raises(DocKeeperConfigError, match="Unknown decision branch"):
        resolve_doc_machine_dispatch(
            cause="unintended_erosion",
            task_action="create_bugfix_terraforming_task",
            branches_override=["invalid_branch"],
        )

    with pytest.raises(DocKeeperConfigError, match="sequence of decision branch strings"):
        resolve_doc_machine_dispatch(
            cause="unintended_erosion",
            task_action="create_bugfix_terraforming_task",
            branches_override="local_taskplan",  # type: ignore[arg-type]
        )


def test_per_project_claim_exceptions_and_dot_prefix_safety(tmp_path: Path):
    pkg = tmp_path / "src" / "sample_mod"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("def real_api():\n    return 42\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "# Sample\n"
        "- Local code: `src/sample_mod/__init__.py` and `real_api()`.\n"
        "- Missing local file that must NOT be swallowed by `../*`: `src/missing_local.py`.\n"
        "- Sibling repo reference: `../sibling-repo/tool.py`.\n"
        "- Runtime user files: `taskplan.toml` and `configs/user.local.toml`.\n"
        "- Neighbor project file: `system/hub/web_scrape.py` and `external_bridge()`.\n",
        encoding="utf-8",
    )

    # Guard against `../*` collapsing to `*`: `src/missing_local.py` must still be probed and flagged!
    rel_parent_rep = audit_repository(
        tmp_path,
        config_override={"claim_exceptions": {"ignore_paths": ["../*"]}},
    )
    flagged_targets = {f["target"] for f in rel_parent_rep["findings"]}
    assert "../sibling-repo/tool.py" not in flagged_targets
    assert "src/missing_local.py" in flagged_targets

    # Configure exceptions via `[tool.doc-keeper.claim_exceptions]` in pyproject.toml (including single quotes & `#` inside string)
    toml_text = (
        "[project]\n"
        'name = "sample-mod"\n'
        'version = "0.1.0"\n\n'
        "[tool.doc-keeper.claim_exceptions]\n"
        "ignore_paths = [\n"
        "  'taskplan.toml', # user config\n"
        '  "*.local.toml",\n'
        '  "system/hub/*",\n'
        '  "../*",\n'
        '  "src/missing_local.py",\n'
        "]\n"
        'ignore_symbols = ["external_bridge()"]\n\n'
        "[tool.doc-keeper.decision_processing_rules.cause_routing.unintended_erosion]\n"
        'branches = ["local_taskplan"]\n'
        'reason = "Track via Task #501 without truncation"\n'
    )
    (tmp_path / "pyproject.toml").write_text(toml_text, encoding="utf-8")

    # Verify bare-Python-3.10 minimal TOML fallback parser handles single quotes and `#` inside strings
    fallback_parsed = _parse_minimal_toml_doc_keeper(toml_text, tmp_path / "pyproject.toml")
    assert fallback_parsed["claim_exceptions"]["ignore_paths"][0] == "taskplan.toml"
    assert (
        fallback_parsed["decision_processing_rules"]["cause_routing"]["unintended_erosion"]["reason"]
        == "Track via Task #501 without truncation"
    )

    filtered = audit_repository(tmp_path)
    assert filtered["summary"]["total_claims_probed"] == 2
    assert filtered["summary"]["aligned_claims"] == 2
    assert filtered["summary"]["ignored_claims"] == 6
    assert filtered["findings"] == []
    assert len(extract_repo_claims(tmp_path, apply_exceptions=True)) == 2
    assert cli_main(["audit", str(tmp_path), "--json", "--fail-on-findings"]) == 0


def test_static_cli_flag_claims_argparse_click_typer_and_git_history(tmp_path: Path):
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True)

    (tmp_path / "pyproject.toml").write_text(
        "[project]\n"
        'name = "demo-tool"\n'
        'version = "0.1.0"\n'
        "[project.scripts]\n"
        'demo-tool = "demo_tool.cli:main"\n'
        'click-tool = "demo_tool.click_cli:cli"\n'
        'typer-tool = "demo_tool.typer_cli:app"\n',
        encoding="utf-8",
    )
    pkg = tmp_path / "src" / "demo_tool"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "cli.py").write_text(
        "import argparse\n"
        "def build_parser():\n"
        '    p = argparse.ArgumentParser(prog="demo-tool", add_help=False)\n'
        '    p.add_argument("--json", action="store_true")\n'
        '    p.add_argument("--color", action=argparse.BooleanOptionalAction)\n'
        '    p.add_argument("--eroded-flag", action="store_true")\n'
        "    return p\n",
        encoding="utf-8",
    )
    (pkg / "click_cli.py").write_text(
        "from click import command, option, version_option\n"
        "@command\n"
        "@version_option()\n"
        '@option("--shout / --no-shout")\n'
        '@option("-v/--verbose")\n'
        "def cli(shout: bool, verbose: bool) -> None:\n"
        "    pass\n",
        encoding="utf-8",
    )
    (pkg / "typer_cli.py").write_text(
        "import typer\n"
        "app = typer.Typer()\n"
        "@app.command()\n"
        "def run(fail_fast: bool = False, max_items: int = typer.Option(10, help='limit')) -> None:\n"
        "    pass\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-m", "initial cli"], check=True, capture_output=True)

    # Remove `--eroded-flag` from Python code so it exists in `.py` git history -> Cause 1 (`unintended_erosion`)
    (pkg / "cli.py").write_text(
        "import argparse\n"
        "def build_parser():\n"
        '    p = argparse.ArgumentParser(prog="demo-tool", add_help=False)\n'
        '    p.add_argument("--json", action="store_true")\n'
        '    p.add_argument("--color", action=argparse.BooleanOptionalAction)\n'
        "    return p\n",
        encoding="utf-8",
    )
    (tmp_path / "TODO.md").write_text("- [ ] Add `--planned-flag` to CLI\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "# Demo Tool\n\n"
        "```bash\n"
        "pip install -e .\n"
        "python -m pytest --maxfail=1 -ra\n"
        "git log --oneline -n 5\n"
        "demo-tool \\\n"
        "  --json \\\n"
        "  --no-color \\\n"
        "  --eroded-flag\n"
        "click-tool --help --version --no-shout --verbose\n"
        "typer-tool --fail-fast --no-fail-fast --max-items 5\n"
        "demo-tool --planned-flag\n"
        "```\n"
        "Inline usage: `demo-tool --stale-doc-flag`.\n",
        encoding="utf-8",
    )
    # Commit docs as well so `--stale-doc-flag` is in git history of README.md, proving `*.py` history scoping!
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-m", "update cli and docs"], check=True, capture_output=True)

    report = audit_repository(tmp_path)
    assert report["summary"]["aligned_claims"] == 9
    assert report["summary"]["unintended_erosion"] == 1
    assert report["summary"]["planned_terraforming_pending"] == 1
    assert report["summary"]["completed_terraforming_doc_lag"] == 1

    causes_by_target = {f["target"]: f["cause"] for f in report["findings"]}
    assert causes_by_target == {
        "--eroded-flag": "unintended_erosion",
        "--planned-flag": "planned_terraforming_pending",
        "--stale-doc-flag": "completed_terraforming_doc_lag",
    }

    # Verify `--help` does NOT trigger `git log --help` option injection when no CLI defines `--help`
    isolated = tmp_path / "no_help_repo"
    isolated.mkdir()
    subprocess.run(["git", "init", str(isolated)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(isolated), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(isolated), "config", "user.name", "Test"], check=True)
    (isolated / "cli.py").write_text(
        "import argparse\n"
        'p = argparse.ArgumentParser(prog="minimal-cli", add_help=False)\n'
        'p.add_argument("--only-flag", action="store_true")\n',
        encoding="utf-8",
    )
    (isolated / "README.md").write_text("Run `minimal-cli --help`.\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(isolated), "add", "."], check=True)
    subprocess.run(["git", "-C", str(isolated), "commit", "-m", "init"], check=True, capture_output=True)
    iso_rep = audit_repository(isolated)
    assert iso_rep["findings"][0]["target"] == "--help"
    assert iso_rep["findings"][0]["cause"] == "completed_terraforming_doc_lag"


def test_doc_links_belong_to_their_page_and_do_not_escape(tmp_path: Path):
    root = tmp_path / "repo"
    docs = root / "docs" / "guide"
    docs.mkdir(parents=True)
    (root / "overview.md").write_text("Overview", encoding="utf-8")
    (docs / "local.md").write_text("Details", encoding="utf-8")
    (root / "widget.py").write_text("", encoding="utf-8")
    (tmp_path / "outside.md").write_text("Outside", encoding="utf-8")
    (docs / "index.md").write_text(
        "[Details](./local.md#one) [Home](../../overview.md) "
        "[Wrong](overview.md) [Missing](absent.json) "
        "[Outside](../../../outside.md) [Wrong tool](widget.py) "
        "Repository file: `widget.py`.",
        encoding="utf-8",
    )
    report = audit_repository(root)
    assert report["summary"]["aligned_claims"] == 3
    assert {item["target"] for item in report["findings"]} == {
        "docs/guide/overview.md",
        "docs/guide/absent.json",
        "../outside.md",
        "docs/guide/widget.py",
    }
    ignored = audit_repository(root, config_override={"claim_exceptions": {"ignore_paths": ["../*"]}})
    assert [entry["target"] for entry in ignored["ignored"]] == ["../outside.md"]
    assert len(ignored["findings"]) == 3


def test_root_links_resolve_from_the_repository_root(tmp_path: Path):
    guide = tmp_path / "docs" / "guide"
    guide.mkdir(parents=True)
    (tmp_path / "docs" / "setup.md").write_text("Setup", encoding="utf-8")
    (guide / "index.md").write_text("[Ok](/docs/setup.md) [Gone](/docs/gone.md) [Out](/../out.md)", encoding="utf-8")
    report = audit_repository(tmp_path)
    assert report["summary"]["aligned_claims"] == 1
    assert {item["target"] for item in report["findings"]} == {"docs/gone.md", "../out.md"}


def test_config_files_with_a_byte_order_mark_are_read(tmp_path: Path):
    (tmp_path / "README.md").write_text("[A](a.md) [B](b.md)", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[tool.doc-keeper.claim_exceptions]\nignore_paths = ["a.md"]\n', encoding="utf-8-sig"
    )
    report = audit_repository(tmp_path)
    assert [item["target"] for item in report["findings"]] == ["b.md"]
    assert [item["target"] for item in report["ignored"]] == ["a.md"]
    (tmp_path / ".doc-keeper.json").write_text('{"claim_exceptions": {"ignore_paths": ["b.md"]}}', encoding="utf-8-sig")
    assert "b.md" not in {item["target"] for item in audit_repository(tmp_path)["findings"]}


def test_doc_path_probe_requires_a_repo_file(tmp_path: Path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "directory.md").mkdir()
    (tmp_path / "neighbor.md").write_text("", encoding="utf-8")
    (root / "README.md").write_text("[Folder](directory.md) [External](../neighbor.md)", encoding="utf-8")
    assert {x["target"] for x in audit_repository(root)["findings"]} == {"directory.md", "../neighbor.md"}


def test_doc_symlink_does_not_count_an_external_file(tmp_path: Path):
    root = tmp_path / "project"
    root.mkdir()
    other = tmp_path / "shared.md"
    other.write_text("", encoding="utf-8")
    try:
        (root / "link.md").symlink_to(other)
    except OSError:
        pytest.skip("Creating symlinks requires an additional OS permission")
    (root / "README.md").write_text("[External](link.md)", encoding="utf-8")
    assert [x["target"] for x in audit_repository(root)["findings"]] == ["link.md"]


def test_manual_cli_reads_are_grounded_in_sys_argv_and_an_actual_reader(tmp_path):
    from doc_keeper.extractor import _collect_python_cli_metadata

    pkg = tmp_path / "demo"
    pkg.mkdir()
    (pkg / "__main__.py").write_text("""
import sys

def option(tokens, name, default=""):
    if name not in tokens:
        return default
    place = tokens.index(name)
    return tokens[place + 1]

def never(args):
    return "--unreachable" in args

def not_reader(tokens, name):
    return name

def process(args):
    print("sample --in-prose")
    if "--rebuild" in args:
        return option(args, "--input", "")
    return "--ignored" in ["--ignored"] or not_reader(args, "--misleading")

def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    rest = args[1:]
    unrelated = ["--other"]
    def nested(rest):
        return "--shadowed" in rest
    if "--other" in unrelated or option(unrelated, "--another"):
        return
    if "--without-report" not in rest:
        option(rest, "--platform")
    return process(rest)

if __name__ == "__main__":
    main()
""", encoding="utf-8")
    (pkg / "helpers.py").write_text("import sys\nflag = '--module' in sys.argv\n", encoding="utf-8")
    flags, _ = _collect_python_cli_metadata(tmp_path)
    assert flags == {"--input", "--rebuild", "--platform", "--without-report"}


def test_manual_cli_does_not_infer_failed_options_from_names_alone(tmp_path):
    from doc_keeper.extractor import _collect_python_cli_metadata

    (tmp_path / "__main__.py").write_text("""
def main(argv):
    args = ["--from-fixture"]
    return "--from-fixture" in args or _option(argv, "--missing-reader")
""", encoding="utf-8")
    flags, _ = _collect_python_cli_metadata(tmp_path)
    assert flags == set()


@pytest.mark.parametrize("as_file", [False, True])
def test_bad_root_is_a_configuration_error(tmp_path, capsys, as_file):
    root = tmp_path / "not-a-directory"
    if as_file:
        root.touch()
    for entry in (audit_repository, extract_repo_claims):
        with pytest.raises(DocKeeperConfigError):
            entry(root)
    for command in (["audit", str(root), "--json", "--fail-on-findings"], ["rules", str(root)]):
        assert cli_main(command) == 2
        streams = capsys.readouterr()
        assert not streams.out and "ERROR:" in streams.err
    with pytest.raises(DocKeeperConfigError):
        load_doc_machine_config(root)


def test_file_claims_do_not_depend_on_neighbor_files(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    readme = root / "README.md"
    readme.write_text("`../other/file.json` `/outside/server.py`", encoding="utf-8")
    (tmp_path / "other").mkdir()
    (tmp_path / "other/file.json").touch()
    assert {f["target"] for f in audit_repository(root)["findings"]} == {"../other/file.json", "/outside/server.py"}


@pytest.mark.parametrize("minimal", [False, True])
@pytest.mark.parametrize("source", [
    '[tool."doc-keeper"]\ntypo = 1',
    '[ tool.doc-keeper ]\ntypo = 1',
    '[tool]\ndoc-keeper = { typo = 1 }',
    '[[tool.doc-keeper]]\ntypo = 1',
    'tool = { doc-keeper = { typo = 1 } }',
    '[tool.doc-keeper]\n[tool.doc_keeper]',
    '[tool.doc-keeper]\n[tool."doc_keeper".claim_exceptions]',
    '[tool.doc-keeper]\nschema = "bad"\nschema = "ellmos.doc-machine.config.v1"',
])
def test_toml_variants_never_hide_invalid_config(tmp_path, monkeypatch, source, minimal):
    from doc_keeper import classifier

    if minimal:
        monkeypatch.setattr(classifier, "_STDLIB_TOMLLIB", None)
    (tmp_path / "pyproject.toml").write_text(source, encoding="utf-8")
    with pytest.raises(DocKeeperConfigError):
        load_doc_machine_config(tmp_path)


def test_toml_valid_quoted_and_inline_config(tmp_path, monkeypatch):
    from doc_keeper import classifier

    project = tmp_path / "pyproject.toml"
    if classifier._STDLIB_TOMLLIB:
        project.write_text('[tool]\ndoc-keeper = { cli_claim_extraction = { enabled = false } }', encoding="utf-8")
        assert not load_doc_machine_config(tmp_path)["cli_claim_extraction"]["enabled"]
    project.write_text('[ tool."doc-keeper".cli_claim_extraction ]\nenabled = false', encoding="utf-8")
    assert not load_doc_machine_config(tmp_path)["cli_claim_extraction"]["enabled"]
    monkeypatch.setattr(classifier, "_STDLIB_TOMLLIB", None)
    assert not load_doc_machine_config(tmp_path)["cli_claim_extraction"]["enabled"]


@pytest.mark.parametrize("prefix, runner", [
    ("import typer", "typer.run"),
    ("import typer as ty", "ty.run"),
    ("from typer import run as start", "start"),
])
def test_typer_run_only_uses_the_selected_function(tmp_path, prefix, runner):
    from doc_keeper.extractor import _collect_python_cli_metadata

    (tmp_path / "single.py").write_text(
        f"{prefix}\n"
        "def main(name: str, save_copy: bool = False): pass\n"
        "def other(ignored: bool = False): pass\n"
        f"if __name__ == '__main__': {runner}(main)\n"
        "other_tool.run(other)\n", encoding="utf-8",
    )
    flags, _ = _collect_python_cli_metadata(tmp_path)
    assert {"--save-copy", "--no-save-copy", "--help", "-h"} <= flags
    assert "--ignored" not in flags and "--name" not in flags
    (tmp_path / "pyproject.toml").write_text('[project.scripts]\nsingle = "single:main"', encoding="utf-8")
    (tmp_path / "README.md").write_text("`single --help --save-copy --ignored`", encoding="utf-8")
    result = audit_repository(tmp_path)
    assert result["summary"]["aligned_claims"] == 2
    assert [f["target"] for f in result["findings"]] == ["--ignored"]


def test_audit_uses_one_config_snapshot(tmp_path, monkeypatch):
    from doc_keeper import classifier

    (tmp_path / "README.md").write_text("`pkg/one.py` `pkg/two.py`", encoding="utf-8")
    (tmp_path / ".doc-keeper.json").write_text("{}", encoding="utf-8")
    original = classifier._load_json_config_file
    reads = []

    def track(path):
        reads.append(path)
        return original(path)

    monkeypatch.setattr(classifier, "_load_json_config_file", track)
    assert len(audit_repository(str(tmp_path))["findings"]) == 2
    assert len(reads) == 1
