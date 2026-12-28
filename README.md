<p align="center">
  <img src="assets/banner.svg" alt="doc-keeper banner" width="100%">
</p>

# doc-keeper — 3-Cause Documentation Machine & Decision Rule Router (`ellmos.module.v2`)

**English** | [Deutsch](README_de.md)

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776ab?logo=python&logoColor=white)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-10b981.svg)](LICENSE)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib)-0284c7.svg)](THIRD_PARTY_LICENSES.md)
[![Typed: py.typed](https://img.shields.io/badge/Typing-PEP%20561%20(py.typed)-6366f1.svg)](src/doc_keeper/py.typed)
[![Platform: Windows | macOS | Linux](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-475569.svg)](ellmos-module.v2.json)

`doc-keeper` (`ellmos-doc-keeper`) is a standalone, zero-dependency Python module and CLI tool for **`open201miles` / `mile201`**, **`mile200 (Legacy)`**, and **arbitrary Git repositories**. It extracts statically verifiable documentation claims (file paths, Python AST symbols, and repository CLI option flags) from Markdown files, honors transparent per-project exception lists, validates rules fail-closed, and classifies every discrepancy between documentation and measured code reality into one of **3 deterministic causes** governed by combinable **Decision Processing Rules** ([`config/doc_machine.config.json`](config/doc_machine.config.json)).

---

## Navigation

1. [Terminal Workflow Preview](#sec-01-preview)
2. [Architecture: The 3-Cause Documentation Model](#sec-02-architecture)
3. [Deterministic Audit & Dispatch Lifecycle (Sequence)](#sec-03-sequence)
4. [Coverage, Per-Project Exceptions & Boundaries (IST vs. SOLL)](#sec-04-coverage)
5. [Quickstart (CLI & Python API)](#sec-05-quickstart)
6. [Install with your LLM (P-022)](#sec-06-llm-install)
7. [Decision Processing Rules & Fail-Closed Validation](#sec-07-rules)
8. [Agent Role Prompts & Module Manifest](#sec-08-roles)
9. [Repository Structure](#sec-09-structure)
10. [Community, Governance & License](#sec-10-community)

---

<a id="sec-01-preview"></a>
## 1. Terminal Workflow Preview

![doc-keeper CLI workflow](assets/terminal-workflow.svg)

---

<a id="sec-02-architecture"></a>
## 2. Architecture: The 3-Cause Documentation Model

When documentation (`README*.md`, `SKILL*.md`, `docs/**/*.md`) diverges from measured code reality, `doc-keeper` never blindly overwrites intended target architecture (**SOLL**):

| Cause (`classify_doc_reality_diff()`) | Meaning | Transparent Action Branches (`selected_branches`) |
|---|---|---|
| **1. `unintended_erosion`** | Documentation states intended SOLL, code broke or drifted unintentionally (`git log -S` proof). | **`["local_taskplan", "user_notification"]`** — keep SOLL in doc, create P1 repair task, notify operator. |
| **2. `planned_terraforming_pending`** | Documentation describes planned target architecture from `TODO.md` / `DECISIONS.md` not yet finished in code. | **`["local_taskplan"]`** — create/sync P2 task and separate **SOLL vs. IST** in documentation. |
| **3. `completed_terraforming_doc_lag`** | Code was intentionally advanced, documentation lags behind. | **`["local_doc_update"]`** — update documentation and translations locally. |

```mermaid
flowchart TD
    classDef probe fill:#fef3c7,stroke:#d97706,stroke-width:2px,color:#92400e
    classDef c1 fill:#fee2e2,stroke:#dc2626,stroke-width:2px,color:#991b1b
    classDef c2 fill:#e0f2fe,stroke:#0284c7,stroke-width:2px,color:#0369a1
    classDef c3 fill:#ecfdf5,stroke:#059669,stroke-width:2px,color:#065f46

    subgraph S1["1. Static Claim Extraction, Exceptions & 3-Cause Classification"]
        EXT["extract_repo_claims(repo_root)
Paths + Python AST Symbols + CLI Flags"]:::probe
        EXC["claim_exceptions Filter
(.doc-keeper.json / pyproject.toml)"]:::probe
        CLS{"classify_doc_reality_diff()
Checks AST, Filesystem, Plan Docs & Git History"}:::probe
        U1["Cause 1: unintended_erosion
(Existed in git history, broke unintentionally)"]:::c1
        U2["Cause 2: planned_terraforming_pending
(Listed in TODO.md / DECISIONS.md)"]:::c2
        U3["Cause 3: completed_terraforming_doc_lag
(Code intentionally updated, doc lags)"]:::c3
        EXT --> EXC --> CLS
        CLS --> U1
        CLS --> U2
        CLS --> U3
    end

    subgraph S2["2. Fail-Closed Decision Processing Rules (doc_machine.config.json)"]
        RULE{"resolve_doc_machine_dispatch()
Combinable Action Branches"}:::probe
        B1["local_taskplan (P1/P2 Task)"]:::c3
        B2["local_genie_marblerun (wishes-come-true-local)"]:::c2
        B3["gitlab_wishes_come_true (wishes_redirect)"]:::probe
        B4["user_notification (GUI Inbox / Telegram)"]:::c1
        B5["local_doc_update (Auto-Update Docs)"]:::c3
        U1 --> RULE
        U2 --> RULE
        U3 --> B5
        RULE --> B1
        RULE --> B2
        RULE --> B3
        RULE --> B4
    end
```

---

<a id="sec-03-sequence"></a>
## 3. Deterministic Audit & Dispatch Lifecycle

`audit_repository()` orchestrates fail-closed config loading, claim extraction, per-project exception filtering, static verification, 3-Cause classification, and rule routing without executing any audited code or making network requests:

```mermaid
sequenceDiagram
    autonumber
    participant Op as Operator / CLI
    participant Cfg as Config Loader (classifier.py)
    participant Ext as Extractor (extractor.py)
    participant FS as Filesystem & Python AST
    participant Git as Plan Docs & Git History
    participant Cls as 3-Cause Classifier

    Op->>Cfg: load_doc_machine_config(repo_root)
    Cfg-->>Op: Validated config or DocKeeperConfigError (exit 2)
    Op->>Ext: audit_repository(repo_root)
    Ext->>Ext: extract_repo_claims(repo_root) & filter claim_exceptions
    Ext->>FS: Scan .py files with ast.parse() (symbols & CLI flags)
    FS-->>Ext: Defined Python symbols, CLI flags & existing paths
    Ext->>Git: Read TODO.md / DECISIONS.md / ROADMAP.md
    loop For each non-ignored documentation claim
        alt Path, AST symbol, or CLI flag matches reality
            Ext->>Ext: Increment aligned_claims
        else Claim diverges from measured reality
            Ext->>Git: Check git log -S token history
            Ext->>Cls: classify_doc_reality_diff(claim, evidence)
            Cls-->>Ext: Structured finding + decision_rule_trace
        end
    end
    Ext-->>Op: ellmos.doc-keeper-audit-report.v1 JSON
```

---

<a id="sec-04-coverage"></a>
## 4. Coverage, Per-Project Exceptions & Boundaries (IST vs. SOLL)

`doc-keeper` separates what is statically verified today (**IST**) from planned extensions (**SOLL**) and intentional out-of-scope domains:

| Dimension | Status | Behaviour & Scope |
|---|---|---|
| **`file_path` claims** | **IST (Verified)** | Resolve Markdown links relative to the page and inline code paths relative to the repository. Check the target file within the repository, without testing URL fragments. Report missing paths against plans and file history. |
| **`python_symbol` claims** | **IST (Verified)** | Backticked call symbols (e.g. `audit_repository()`) checked against `ast.parse()` function and class definitions. |
| **`cli_flag` claims** | **IST (Verified)** | Long CLI flags (`--flag`) in documented invocations of the repository's own CLI (`[project.scripts]`, `ArgumentParser(prog=...)`, `python -m <pkg>`) checked statically against `argparse`, `optparse`, and `click`/`typer` AST calls. For package entry points, the audit also follows simple slices of the argument list from `sys.argv` to direct calls, membership checks and option readers using `list.index`. This is a static check across the repository. It does not prove which subcommand accepts an option. Third-party commands (`pip`, `pytest`, `git`) are ignored. |
| **Per-project `claim_exceptions`** | **IST (Verified)** | Allowlists (`ignore_paths`, `ignore_symbols`, `ignore_cli_flags` with exact/basename/`fnmatch` globs) for user-created runtime files and cross-repository references; reported transparently in `summary.ignored_claims` and `ignored`. |
| **Fail-closed configuration** | **IST (Verified)** | Malformed JSON/TOML, unknown keys, or unknown decision branches raise `DocKeeperConfigError` (CLI exit code `2`). |
| **Terminology congruence** | **IST (Verified)** | `doc-keeper terminology --spec <json>` audits single- or cross-repo UI/doc terms while preserving `legacy_wire_compat`. |
| **HTTP routes & type signatures** | **SOLL (`TASK-DK-01`)** | FastAPI/Flask route extraction and Python signature parity are planned, not yet extracted. |
| **Direct SQLite task dispatch** | **SOLL (`TASK-DK-02`)** | `audit` is strictly read-only and emits `dispatch` metadata without mutating `taskplan.db`. |
| **Prose numbers, translations & marketing claims** | **Out of Scope** | Numeric claims, translation fluency, and semantic promises require dedicated text/fact review tools. |

An audit needs an existing directory. Invalid roots and configuration errors exit with code 2 and a message on standard error. Each audit reads the configuration once. Python 3.10 without tomli supports explicit TOML tables for doc-keeper. Use those tables instead of inline settings, or install tomli for full TOML support. The static CLI check also recognizes a named function passed to `typer.run(main)`.

### Configuring Per-Project Exceptions

Create `.doc-keeper.json` in the target repository root (or add `[tool.doc-keeper.claim_exceptions]` in `pyproject.toml`) to exclude runtime user config files or intentional cross-repository path references without hiding them silently:

```json
{
  "claim_exceptions": {
    "ignore_paths": [
      "taskplan.toml",
      "policy-registry.toml",
      "config.toml",
      "system/hub/*"
    ],
    "ignore_symbols": [],
    "ignore_cli_flags": []
  }
}
```

---

<a id="sec-05-quickstart"></a>
## 5. Quickstart (CLI & Python API)

### Prerequisites & Installation

- **Python:** `>=3.10` (zero third-party runtime dependencies; Python standard library only)
- **Optional:** `git` on `PATH` for `git log -S` erosion checks

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows:     .venv\Scripts\activate
pip install -e .
```

### CLI Usage

```bash
# Audit any repository and output structured JSON report (read-only)
python -m doc_keeper audit /path/to/repo --json

# Write the audit report to a JSON file and exit 1 if discrepancies exist
python -m doc_keeper audit /path/to/repo --output audit_report.json --fail-on-findings

# Inspect active fail-closed Decision Processing Rules for a repository
python -m doc_keeper rules /path/to/repo

# Audit single-repo or cross-repo terminology congruence
python -m doc_keeper terminology /path/to/repo --spec terminology-congruence.v1.json --fail-on-violations
```

### Python API

```python
from doc_keeper import (
    DocKeeperConfigError,
    audit_repository,
    classify_doc_reality_diff,
    extract_repo_claims,
    load_doc_machine_config,
    resolve_doc_machine_dispatch,
)

claims = extract_repo_claims(".")
report = audit_repository(".")
cfg = load_doc_machine_config(".")
print(report["summary"])
```

---

<a id="sec-06-llm-install"></a>
## 6. Install with your LLM

Copy the prompt below into your coding assistant to install and verify `doc-keeper` safely in an isolated virtual environment (for machine-readable details see [`llms.txt`](llms.txt), [`llm.txt`](llm.txt), and [`SKILL.md`](SKILL.md)):

```text
Install and verify https://github.com/open201miles/doc-keeper (prefer a pinned commit or release tag; never run unverified curl|sh pipes):
1. Read llms.txt and SKILL.md in the repository root first.
2. Create an isolated Python virtual environment (.venv) and run `pip install -e .`.
3. Verify the installation with `python -m doc_keeper --help`, `python -m doc_keeper audit . --json`, and `python -m pytest -ra -v`, then report the results.
```

---

<a id="sec-07-rules"></a>
## 7. Decision Processing Rules & Fail-Closed Validation

Rules are loaded and deep-merged fail-closed via `load_doc_machine_config()` across `config/doc_machine.config.json`, optional `[tool.doc-keeper]` in `pyproject.toml`, optional `.doc-keeper.json`, and `config_override` dicts, supporting 5 combinable branches (`AVAILABLE_DECISION_BRANCHES`):

| Branch | Purpose |
|---|---|
| `local_taskplan` | Create or sync P1 (`unintended_erosion`) / P2 (`planned_terraforming_pending`) tasks in local taskplan |
| `local_doc_update` | Update local documentation and translations when code leads (`completed_terraforming_doc_lag`) |
| `user_notification` | Notify operator via GUI inbox or optional Telegram channel |
| `local_genie_marblerun` | Multi-step local MarbleRun relay (`wishes-come-true-local`) |
| `gitlab_wishes_come_true` | Developer-tier redirect (`wishes_redirect`) for authorized `ocean-dev` / `ocean-admin` tiers |

---

<a id="sec-08-roles"></a>
## 8. Agent Role Prompts & Module Manifest

`doc-keeper` ships as an `ellmos.module.v2` module ([`ellmos-module.v2.json`](ellmos-module.v2.json)) declaring `languages`, `docs`, `ui`, and ready-to-use bilingual role prompts for multi-agent workflows:

- English role prompt: [`prompts/DOC-KEEPER.en.md`](prompts/DOC-KEEPER.en.md)
- German role prompt: [`prompts/DOC-KEEPER.de.md`](prompts/DOC-KEEPER.de.md)
- Product skill (P-022): [`SKILL.md`](SKILL.md)
- LLM entry index: [`llms.txt`](llms.txt) · [`llm.txt`](llm.txt)

---

<a id="sec-09-structure"></a>
## 9. Repository Structure

```text
doc-keeper/
├── assets/terminal-workflow.svg     # Dark-mode CLI workflow visual
├── config/doc_machine.config.json   # Default 3-Cause & Decision Processing Rules
├── prompts/                         # Bilingual DOC-KEEPER agent prompts (EN/DE)
├── src/doc_keeper/
│   ├── __init__.py                  # Public API exports
│   ├── __main__.py                  # `python -m doc_keeper` entrypoint
│   ├── classifier.py                # 3-Cause classifier & fail-closed rule router
│   ├── cli.py                       # CLI (`audit`, `rules`, `terminology`)
│   ├── extractor.py                 # Path, Python AST & CLI flag claim extractor
│   ├── terminology.py               # Single- & cross-repo terminology congruence
│   └── py.typed                     # PEP 561 type marker
├── tests/                           # Unit & contract test suite
├── SKILL.md                         # Product skill for LLMs (P-022)
├── llms.txt / llm.txt               # Machine-readable LLM entrypoint
└── ellmos-module.v2.json            # Module manifest (`ellmos.module.v2`)
```

---

<a id="sec-10-community"></a>
## 10. Community, Governance & License

- **License:** [MIT License](LICENSE) · [Third-Party Licenses](THIRD_PARTY_LICENSES.md)
- **Contributing:** [Contributing Guide (DE/EN)](CONTRIBUTING.md) · [Code of Conduct (DE/EN)](CODE_OF_CONDUCT.md)
- **Security:** [Security Policy](SECURITY.md) (Private Vulnerability Reporting)
- **Changelog:** [CHANGELOG.md](CHANGELOG.md) · [Project Status & Tasks](TODO.md)
