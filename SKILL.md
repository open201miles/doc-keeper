---
name: doc-keeper
version: 0.1.0
description: >
  Standalone 3-Cause Documentation Auditor, Terminology Congruence Checker & Decision Rule
  Router for open201miles / mile201, mile200 (Legacy), and arbitrary Git repositories.
  Extracts verifiable file-path, Python-AST symbol, and static CLI-flag claims from markdown
  documentation with per-project exception lists and fail-closed configuration validation.
license: MIT
homepage: https://github.com/open201miles/doc-keeper
---

# doc-keeper — Product Skill (P-022)

> **Product Skill for AI Agents & Operators** | Version: `0.1.0` | Runtime: Python `>=3.10` (stdlib only)

## 1. Purpose & Scope

Use `doc-keeper` (`ellmos-doc-keeper`) whenever you need to audit whether repository documentation (`README*.md`, `SKILL*.md`, `docs/**/*.md`) matches actual codebase reality without blindly overwriting intended target architecture (**SOLL**).

### What `doc-keeper` Statically Verifies Today (IST)
- Extracts verifiable claims from documentation via `extract_repo_claims()`:
  - **`file_path`**: Backticked or Markdown-linked repository-relative file paths.
  - **`python_symbol`**: Backticked Python function/class call symbols (e.g., `audit_repository()`, `extract_repo_claims()`).
  - **`cli_flag`**: Long CLI option flags (`--flag`) in documented shell/backtick invocations of the repository's own CLI (`[project.scripts]`, `ArgumentParser(prog=...)`, `python -m <package>`), verified statically via `ast.parse()` against `argparse`, `optparse`, and `click`/`typer` option definitions.
- Supports transparent per-project **`claim_exceptions`** (`ignore_paths` with exact/basename/`fnmatch` globs, `ignore_symbols`, `ignore_cli_flags`) via `.doc-keeper.json`, `pyproject.toml` (`[tool.doc-keeper]`), `config/doc_machine.config.json`, or `config_override`, reporting skipped items in `summary.ignored_claims` and `ignored`.
- Validates all configuration files and overrides **fail-closed** via `load_doc_machine_config()`, raising `DocKeeperConfigError` (CLI exit code `2`) on malformed JSON/TOML, unknown keys, or invalid decision branches.
- Classifies every mismatch deterministically via `classify_doc_reality_diff()` into one of **3 Causes**:
  1. **`unintended_erosion`**: Claimed artifact existed in `git log -S` history and broke/drifted unintentionally -> preserves SOLL in documentation and dispatches `["local_taskplan", "user_notification"]` (P1 repair task).
  2. **`planned_terraforming_pending`**: Claimed artifact is documented in roadmap/plan files (`TODO.md`, `DECISIONS.md`, etc.) and has not been implemented yet -> dispatches `["local_taskplan"]` (P2 task) and distinguishes **SOLL vs. IST**.
  3. **`completed_terraforming_doc_lag`**: Code was intentionally advanced without matching roadmap lag -> dispatches `["local_doc_update"]`.
- Audits single-repo or cross-repo terminology congruence via `audit_terminology_cross_repo()` (`doc-keeper terminology --spec ...`).

### Explicit Boundaries & Planned Scope (What `doc-keeper` Does NOT Do)
- Does **not** execute untrusted repository code (uses static `ast.parse()` only) and makes **zero** network calls (`boundaries.network = "none"`).
- Does **not** automatically mutate files or create tasks during `audit` or `rules` (strictly read-only unless `--output` is passed to write a JSON report file; direct SQLite task dispatch is planned under `TASK-DK-02`).
- Does **not** extract FastAPI/Flask HTTP routes or Python type signatures yet (planned under `TASK-DK-01`), and ignores third-party tool flags (`pip`, `pytest`, `git`) as well as dynamically computed runtime flags.
- Does **not** verify prose numbers, translation fluency, marketing statements, or semantic promises.

---

## 2. Installation & Prerequisites

- **Prerequisites:** Python `>=3.10`; optional `git` on `PATH` for `git log -S` erosion detection.
- **Zero third-party runtime dependencies:** Uses Python standard library only.

```bash
# Recommended: isolated virtual environment
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows:     .venv\Scripts\activate
pip install -e .
```

---

## 3. Machine Interfaces (CLI & Python API)

### CLI Entry Points (`src/doc_keeper/cli.py`)

| Command | Purpose | Output |
|---|---|---|
| `python -m doc_keeper audit [repo] --json` | Audit repository docs vs. code reality (default `.`) | `ellmos.doc-keeper-audit-report.v1` JSON on stdout |
| `python -m doc_keeper audit [repo] --output report.json` | Write structured JSON audit report to file | JSON file at `--output` path |
| `python -m doc_keeper audit [repo] --fail-on-findings` | Return exit code `1` when discrepancies exist | JSON report + CI gate exit status |
| `python -m doc_keeper rules [repo]` | Print effective fail-closed merged configuration | Merged `ellmos.doc-machine.config.v1` JSON on stdout |
| `python -m doc_keeper terminology <repos...> --spec spec.json` | Audit single/cross-repo terminology congruence | `ellmos.doc-keeper-terminology-report.v1` JSON |
| `doc-keeper audit [repo] --json` | Console script installed via `pyproject.toml` | Same as `python -m doc_keeper audit` |

- **Exit codes:** `0` on clean execution (or `audit` without `--fail-on-findings`); `1` when `--fail-on-findings` or `--fail-on-violations` detects findings; `2` on invalid CLI arguments, `DocKeeperConfigError`, or `TerminologySpecError`.

### Per-Project Exceptions (`.doc-keeper.json` or `pyproject.toml`)

```json
{
  "claim_exceptions": {
    "ignore_paths": ["taskplan.toml", "config.toml", "system/hub/*"],
    "ignore_symbols": ["external_hook"],
    "ignore_cli_flags": ["--experimental-flag"]
  }
}
```

### Python API (`src/doc_keeper/__init__.py`)

```python
from pathlib import Path
from doc_keeper import (
    DocKeeperConfigError,
    TerminologySpecError,
    audit_repository,
    audit_terminology_cross_repo,
    classify_doc_reality_diff,
    extract_repo_claims,
    load_doc_machine_config,
    resolve_doc_machine_dispatch,
)

claims = extract_repo_claims(Path("."))
report = audit_repository(Path("."))
cfg = load_doc_machine_config(workspace_root=Path("."))
```

---

## 4. Verification & Readback

```bash
# 1. Verify CLI help and rules output
python -m doc_keeper --help
python -m doc_keeper rules .

# 2. Run self-audit and inspect summary counts
python -m doc_keeper audit . --json

# 3. Run unit & contract test suite
python -m pytest -ra -v
```

Confirm in the JSON output:
- `"schema": "ellmos.doc-keeper-audit-report.v1"`
- `"summary.total_claims_probed"` matches total probed claims and `"summary.ignored_claims"` reports excepted claims
- Any non-zero `unintended_erosion`, `planned_terraforming_pending`, or `completed_terraforming_doc_lag` entries include a `"dispatch"` object with `"decision_rule_trace"`.

---

## 5. Related Repository Files

- [README.md](README.md) / [README_de.md](README_de.md) — Bilingual documentation
- [llms.txt](llms.txt) / [llm.txt](llm.txt) — Machine-readable LLM entry index
- [config/doc_machine.config.json](config/doc_machine.config.json) — Default Decision Processing Rules
- [prompts/DOC-KEEPER.en.md](prompts/DOC-KEEPER.en.md) / [prompts/DOC-KEEPER.de.md](prompts/DOC-KEEPER.de.md) — Agent role prompts
- [ellmos-module.v2.json](ellmos-module.v2.json) — Module manifest (`ellmos.module.v2`)
