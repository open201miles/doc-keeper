"""Deterministic 3-Cause Classifier & Transparent Decision Processing Rule Engine."""
from __future__ import annotations

import json
import re
import sys
from collections.abc import Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib as _STDLIB_TOMLLIB
else:
    try:
        import tomli as _STDLIB_TOMLLIB  # type: ignore[no-redef]
    except ModuleNotFoundError:  # pragma: no cover - bare Python 3.10 without tomli
        _STDLIB_TOMLLIB = None  # type: ignore[assignment]


class DocKeeperConfigError(ValueError):
    """Raised when a `doc-keeper` configuration file or override is unreadable or invalid."""


AVAILABLE_DECISION_BRANCHES: tuple[str, ...] = (
    "local_taskplan",           # Simple repair/implementation task in local Ocean/BACH taskplan
    "local_genie_marblerun",    # Local MarbleRun wishes-come-true relay chain
    "gitlab_wishes_come_true",  # Developer redirect to local-genie / wishes-come-true repo
    "user_notification",        # Operator notification (GUI inbox / Telegram)
    "local_doc_update",         # Direct documentation & translation update
)

VALID_CAUSES: frozenset[str] = frozenset(
    {
        "aligned",
        "unintended_erosion",
        "planned_terraforming_pending",
        "completed_terraforming_doc_lag",
    }
)

VALID_REPAIR_DISPATCHES: frozenset[str] = frozenset(
    {
        "local_taskplan",
        "local_marblerun_wishes",
        "local_genie_marblerun",
        "gitlab_wishes_come_true",
        "user_notification",
        "wishes_redirect",
        "local_doc_update",
    }
)

ALLOWED_CLAIM_EXCEPTION_KEYS: frozenset[str] = frozenset(
    {"ignore_paths", "ignore_symbols", "ignore_cli_flags"}
)

ALLOWED_CLI_EXTRACTION_KEYS: frozenset[str] = frozenset({"enabled", "commands"})

ALLOWED_DECISION_RULE_KEYS: frozenset[str] = frozenset(
    {
        "transparent",
        "user_configurable",
        "combinable_branches",
        "configurable_per_trigger_and_cause",
        "allow_branch_combinations",
        "available_branches",
        "cause_routing",
        "trigger_overrides",
    }
)

ALLOWED_RULE_ENTRY_KEYS: frozenset[str] = frozenset({"branches", "reason"})

ALLOWED_SECTION_KEYS: dict[str, frozenset[str]] = {
    "local_taskplan": frozenset(
        {
            "enabled",
            "db_target",
            "assigned_worker",
            "priority_unintended_erosion",
            "priority_planned_terraforming",
        }
    ),
    "local_marblerun_wishes": frozenset({"enabled", "chain_name", "max_rounds"}),
    "user_notification": frozenset({"enabled", "channels", "notify_on_causes"}),
    "wishes_redirect": frozenset(
        {
            "enabled",
            "feature_tier",
            "required_tier",
            "owner",
            "target_mode",
            "target_chain",
            "local_genie_repo_path",
            "wishes_come_true_repo_path",
            "redirect_on_causes",
            "allow_auto_fix_branch",
        }
    ),
}

ALLOWED_DOC_MACHINE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "enabled",
        "execution_locality",
        "default_repair_dispatch",
        "available_repair_dispatches",
        "available_decision_branches",
        "decision_processing_rules",
        "local_taskplan",
        "local_marblerun_wishes",
        "user_notification",
        "wishes_redirect",
        "claim_exceptions",
        "cli_claim_extraction",
    }
)

DEFAULT_DOC_MACHINE_CONFIG: dict[str, Any] = {
    "schema": "ellmos.doc-machine.config.v1",
    "execution_locality": "local_ocean_bach_only",
    "default_repair_dispatch": "local_taskplan",
    "available_decision_branches": list(AVAILABLE_DECISION_BRANCHES),
    "claim_exceptions": {
        "ignore_paths": [],
        "ignore_symbols": [],
        "ignore_cli_flags": [],
    },
    "cli_claim_extraction": {
        "enabled": True,
        "commands": [],
    },
    "decision_processing_rules": {
        "transparent": True,
        "user_configurable": True,
        "combinable_branches": True,
        "cause_routing": {
            "unintended_erosion": {
                "branches": ["local_taskplan", "user_notification"],
                "reason": "Ungewollte Erosion/Drift: Reparatur-Task für Hintergrund-Worker einstellen + Nutzer informieren.",
            },
            "planned_terraforming_pending": {
                "branches": ["local_taskplan"],
                "reason": "Fehlendes/geplantes Terraforming: Taskstatus prüfen/anpassen und SOLL vs. IST markieren.",
            },
            "completed_terraforming_doc_lag": {
                "branches": ["local_doc_update"],
                "reason": "Erfolgtes Terraforming mit lückenhafter Doku: Doku und Übersetzungen direkt lokal nachziehen.",
            },
            "aligned": {
                "branches": [],
                "reason": "Doku und Code-Realität stimmen überein.",
            },
        },
        "trigger_overrides": {
            "critical_security_or_lock_drift": {
                "branches": ["local_taskplan", "user_notification"],
                "reason": "Sicherheits- oder Lock-Abweichung erfordert sofortige Task + Nutzerbenachrichtigung.",
            },
            "complex_multi_file_doc_repair": {
                "branches": ["local_genie_marblerun", "user_notification"],
                "reason": "Mehrstufige Reparatur über lokale MarbleRun-Staffette (wishes-come-true-local).",
            },
            "developer_wishes_experiment": {
                "branches": ["gitlab_wishes_come_true", "user_notification"],
                "reason": "Entwickler-Feature: Umleitung auf lokale Genie-/Wishes-Come-True-Kette.",
            },
        },
    },
    "local_taskplan": {
        "enabled": True,
        "db_target": "bach_or_ocean_taskplan",
        "assigned_worker": "background_worker",
        "priority_unintended_erosion": "P1",
        "priority_planned_terraforming": "P2",
    },
    "local_marblerun_wishes": {
        "enabled": False,
        "chain_name": "wishes-come-true-local",
        "max_rounds": 3,
    },
    "user_notification": {
        "enabled": True,
        "channels": ["gui_user_inbox", "telegram_optional"],
        "notify_on_causes": ["unintended_erosion"],
    },
    "wishes_redirect": {
        "enabled": False,
        "feature_tier": "developer_only",
        "required_tier": "ocean-dev",
        "owner": "",
        "target_mode": "local_marblerun_chain",
        "target_chain": "wishes-come-true-local",
        "local_genie_repo_path": "",
        "wishes_come_true_repo_path": "",
        "redirect_on_causes": [
            "unintended_erosion",
            "planned_terraforming_pending",
        ],
        "allow_auto_fix_branch": True,
    },
}


def _deep_merge_dict(target: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge `patch` into `target` in place without clobbering sibling keys."""
    for key, val in patch.items():
        if isinstance(val, dict) and isinstance(target.get(key), dict):
            _deep_merge_dict(target[key], val)
        else:
            target[key] = deepcopy(val)
    return target


def _require_non_empty_str_list(value: Any, *, field_name: str, source: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise DocKeeperConfigError(
            f"Invalid `{field_name}` in {source}: expected a list of non-empty strings"
        )
    return [item.strip() for item in value]


def _validate_branches_list(value: Any, *, field_name: str, source: str) -> list[str]:
    items = _require_non_empty_str_list(value, field_name=field_name, source=source)
    unknown = [b for b in items if b not in AVAILABLE_DECISION_BRANCHES]
    if unknown:
        raise DocKeeperConfigError(
            f"Unknown decision branch(es) {unknown!r} in `{field_name}` ({source}); "
            f"allowed: {list(AVAILABLE_DECISION_BRANCHES)}"
        )
    return items


def _validate_rule_entry(rule_obj: Any, *, field_prefix: str, source: str) -> None:
    if not isinstance(rule_obj, dict):
        raise DocKeeperConfigError(f"`{field_prefix}` in {source} must be an object (dict)")
    bad_rule_keys = set(rule_obj.keys()) - ALLOWED_RULE_ENTRY_KEYS
    if bad_rule_keys:
        raise DocKeeperConfigError(
            f"Unknown key(s) in `{field_prefix}` ({source}): {sorted(bad_rule_keys)}; "
            f"allowed: {sorted(ALLOWED_RULE_ENTRY_KEYS)}"
        )
    if "branches" in rule_obj:
        _validate_branches_list(
            rule_obj["branches"],
            field_name=f"{field_prefix}.branches",
            source=source,
        )
    if "reason" in rule_obj and not isinstance(rule_obj["reason"], str):
        raise DocKeeperConfigError(f"`{field_prefix}.reason` in {source} must be a string")


def _normalize_and_validate_doc_block(raw_container: Any, *, source: str) -> dict[str, Any]:
    """Unwrap optional `doc_machine` envelope, normalize exception shorthands, and validate schema."""
    if not isinstance(raw_container, dict):
        raise DocKeeperConfigError(f"Configuration root in {source} must be a JSON/TOML object (dict)")

    if "doc_machine" in raw_container:
        extra_outer = set(raw_container.keys()) - {"schema", "doc_machine"}
        if extra_outer:
            raise DocKeeperConfigError(
                f"Unknown top-level key(s) alongside `doc_machine` in {source}: {sorted(extra_outer)}"
            )
        doc_block_raw = raw_container["doc_machine"]
        if not isinstance(doc_block_raw, dict):
            raise DocKeeperConfigError(f"`doc_machine` in {source} must be an object (dict)")
        block: dict[str, Any] = deepcopy(doc_block_raw)
        if "schema" in raw_container and "schema" not in block:
            block["schema"] = raw_container["schema"]
    else:
        block = deepcopy(raw_container)

    # Support shorthand top-level `ignore_paths` / `ignore_symbols` / `ignore_cli_flags`
    shorthand_keys = ALLOWED_CLAIM_EXCEPTION_KEYS & set(block.keys())
    if shorthand_keys:
        existing_exc = block.get("claim_exceptions")
        if existing_exc is None:
            merged_exc: dict[str, Any] = {}
        elif isinstance(existing_exc, dict):
            merged_exc = deepcopy(existing_exc)
        else:
            raise DocKeeperConfigError(f"`claim_exceptions` in {source} must be an object (dict)")
        for sk in sorted(shorthand_keys):
            merged_exc.setdefault(sk, block.pop(sk))
        block["claim_exceptions"] = merged_exc

    unknown_keys = set(block.keys()) - ALLOWED_DOC_MACHINE_KEYS
    if unknown_keys:
        raise DocKeeperConfigError(
            f"Unknown configuration key(s) in {source}: {sorted(unknown_keys)}"
        )

    if "schema" in block and (not isinstance(block["schema"], str) or not block["schema"].strip()):
        raise DocKeeperConfigError(f"`schema` in {source} must be a non-empty string")
    if "enabled" in block and not isinstance(block["enabled"], bool):
        raise DocKeeperConfigError(f"`enabled` in {source} must be a boolean")
    if "execution_locality" in block and (
        not isinstance(block["execution_locality"], str) or not block["execution_locality"].strip()
    ):
        raise DocKeeperConfigError(f"`execution_locality` in {source} must be a non-empty string")

    if "default_repair_dispatch" in block:
        drd = block["default_repair_dispatch"]
        if not isinstance(drd, str) or drd not in VALID_REPAIR_DISPATCHES:
            raise DocKeeperConfigError(
                f"Invalid `default_repair_dispatch` {drd!r} in {source}; "
                f"allowed: {sorted(VALID_REPAIR_DISPATCHES)}"
            )

    if "available_repair_dispatches" in block:
        ard = _require_non_empty_str_list(
            block["available_repair_dispatches"],
            field_name="available_repair_dispatches",
            source=source,
        )
        bad_ard = [d for d in ard if d not in VALID_REPAIR_DISPATCHES]
        if bad_ard:
            raise DocKeeperConfigError(
                f"Unknown `available_repair_dispatches` {bad_ard!r} in {source}; "
                f"allowed: {sorted(VALID_REPAIR_DISPATCHES)}"
            )

    if "available_decision_branches" in block:
        _validate_branches_list(
            block["available_decision_branches"],
            field_name="available_decision_branches",
            source=source,
        )

    if "claim_exceptions" in block:
        exc_cfg = block["claim_exceptions"]
        if not isinstance(exc_cfg, dict):
            raise DocKeeperConfigError(f"`claim_exceptions` in {source} must be an object (dict)")
        bad_exc_keys = set(exc_cfg.keys()) - ALLOWED_CLAIM_EXCEPTION_KEYS
        if bad_exc_keys:
            raise DocKeeperConfigError(
                f"Unknown key(s) in `claim_exceptions` ({source}): {sorted(bad_exc_keys)}; "
                f"allowed: {sorted(ALLOWED_CLAIM_EXCEPTION_KEYS)}"
            )
        for ek in ALLOWED_CLAIM_EXCEPTION_KEYS:
            if ek in exc_cfg:
                block["claim_exceptions"][ek] = _require_non_empty_str_list(
                    exc_cfg[ek], field_name=f"claim_exceptions.{ek}", source=source
                )

    if "cli_claim_extraction" in block:
        cli_cfg = block["cli_claim_extraction"]
        if not isinstance(cli_cfg, dict):
            raise DocKeeperConfigError(f"`cli_claim_extraction` in {source} must be an object (dict)")
        bad_cli_keys = set(cli_cfg.keys()) - ALLOWED_CLI_EXTRACTION_KEYS
        if bad_cli_keys:
            raise DocKeeperConfigError(
                f"Unknown key(s) in `cli_claim_extraction` ({source}): {sorted(bad_cli_keys)}; "
                f"allowed: {sorted(ALLOWED_CLI_EXTRACTION_KEYS)}"
            )
        if "enabled" in cli_cfg and not isinstance(cli_cfg["enabled"], bool):
            raise DocKeeperConfigError(f"`cli_claim_extraction.enabled` in {source} must be a boolean")
        if "commands" in cli_cfg:
            block["cli_claim_extraction"]["commands"] = _require_non_empty_str_list(
                cli_cfg["commands"], field_name="cli_claim_extraction.commands", source=source
            )

    if "decision_processing_rules" in block:
        dpr = block["decision_processing_rules"]
        if not isinstance(dpr, dict):
            raise DocKeeperConfigError(f"`decision_processing_rules` in {source} must be an object (dict)")
        bad_dpr_keys = set(dpr.keys()) - ALLOWED_DECISION_RULE_KEYS
        if bad_dpr_keys:
            raise DocKeeperConfigError(
                f"Unknown key(s) in `decision_processing_rules` ({source}): {sorted(bad_dpr_keys)}; "
                f"allowed: {sorted(ALLOWED_DECISION_RULE_KEYS)}"
            )
        for bool_flag in (
            "transparent",
            "user_configurable",
            "combinable_branches",
            "configurable_per_trigger_and_cause",
            "allow_branch_combinations",
        ):
            if bool_flag in dpr and not isinstance(dpr[bool_flag], bool):
                raise DocKeeperConfigError(
                    f"`decision_processing_rules.{bool_flag}` in {source} must be a boolean"
                )
        if "available_branches" in dpr:
            _validate_branches_list(
                dpr["available_branches"],
                field_name="decision_processing_rules.available_branches",
                source=source,
            )
        if "cause_routing" in dpr:
            cr = dpr["cause_routing"]
            if not isinstance(cr, dict):
                raise DocKeeperConfigError(
                    f"`decision_processing_rules.cause_routing` in {source} must be an object (dict)"
                )
            for cause_key, rule_obj in cr.items():
                if cause_key not in VALID_CAUSES:
                    raise DocKeeperConfigError(
                        f"Unknown cause {cause_key!r} in `cause_routing` ({source}); "
                        f"allowed: {sorted(VALID_CAUSES)}"
                    )
                _validate_rule_entry(
                    rule_obj,
                    field_prefix=f"cause_routing.{cause_key}",
                    source=source,
                )
        if "trigger_overrides" in dpr:
            to = dpr["trigger_overrides"]
            if not isinstance(to, dict):
                raise DocKeeperConfigError(
                    f"`decision_processing_rules.trigger_overrides` in {source} must be an object (dict)"
                )
            for trig_key, rule_obj in to.items():
                if not isinstance(trig_key, str) or not trig_key.strip():
                    raise DocKeeperConfigError(
                        f"Trigger key {trig_key!r} in `trigger_overrides` ({source}) must be a non-empty string"
                    )
                _validate_rule_entry(
                    rule_obj,
                    field_prefix=f"trigger_overrides.{trig_key}",
                    source=source,
                )

    for section_key, allowed_subkeys in ALLOWED_SECTION_KEYS.items():
        if section_key in block:
            sec = block[section_key]
            if not isinstance(sec, dict):
                raise DocKeeperConfigError(f"`{section_key}` in {source} must be an object (dict)")
            bad_subkeys = set(sec.keys()) - allowed_subkeys
            if bad_subkeys:
                raise DocKeeperConfigError(
                    f"Unknown key(s) in `{section_key}` ({source}): {sorted(bad_subkeys)}; "
                    f"allowed: {sorted(allowed_subkeys)}"
                )
            if "enabled" in sec and not isinstance(sec["enabled"], bool):
                raise DocKeeperConfigError(f"`{section_key}.enabled` in {source} must be a boolean")

    if "user_notification" in block and "notify_on_causes" in block["user_notification"]:
        nc_list = _require_non_empty_str_list(
            block["user_notification"]["notify_on_causes"],
            field_name="user_notification.notify_on_causes",
            source=source,
        )
        bad_nc = [c for c in nc_list if c not in VALID_CAUSES]
        if bad_nc:
            raise DocKeeperConfigError(
                f"Unknown cause(s) {bad_nc!r} in `user_notification.notify_on_causes` ({source})"
            )

    if "wishes_redirect" in block and "redirect_on_causes" in block["wishes_redirect"]:
        rc_list = _require_non_empty_str_list(
            block["wishes_redirect"]["redirect_on_causes"],
            field_name="wishes_redirect.redirect_on_causes",
            source=source,
        )
        bad_rc = [c for c in rc_list if c not in VALID_CAUSES]
        if bad_rc:
            raise DocKeeperConfigError(
                f"Unknown cause(s) {bad_rc!r} in `wishes_redirect.redirect_on_causes` ({source})"
            )

    return block


def _load_json_config_file(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DocKeeperConfigError(f"Configuration file unreadable or invalid JSON: {path} ({exc})") from exc
    return _normalize_and_validate_doc_block(raw, source=str(path))


def _strip_toml_comment_outside_quotes(line: str) -> str:
    """Strip a trailing `# ...` TOML comment without truncating `#` inside `'...'` or `\"...\"`."""
    quote_char: str | None = None
    escaped = False
    for i, ch in enumerate(line):
        if quote_char == '"':
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quote_char = None
        elif quote_char == "'":
            if ch == "'":
                quote_char = None
        else:
            if ch in ('"', "'"):
                quote_char = ch
            elif ch == "#":
                return line[:i].rstrip()
    if quote_char is not None:
        raise ValueError("Unterminated string literal")
    return line.rstrip()


def _parse_minimal_toml_value(raw_val: str, *, key: str, path: Path) -> Any:
    """Parse a basic TOML scalar or array (double/single-quoted strings, booleans, ints, arrays)."""
    s = raw_val.strip()
    if not s:
        raise DocKeeperConfigError(f"Empty TOML value for `{key}` in {path}")
    if s in ("true", "false"):
        return s == "true"
    if s.startswith("'") and s.endswith("'") and len(s) >= 2 and "'" not in s[1:-1]:
        return s[1:-1]
    if s.startswith("["):
        if not s.endswith("]"):
            raise DocKeeperConfigError(f"Unterminated TOML array for `{key}` in {path}")
        inner = s[1:-1].strip()
        if not inner:
            return []
        items: list[Any] = []
        buf: list[str] = []
        quote: str | None = None
        escaped = False
        depth = 0
        for ch in inner:
            if quote == '"':
                buf.append(ch)
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    quote = None
            elif quote == "'":
                buf.append(ch)
                if ch == "'":
                    quote = None
            else:
                if ch in ('"', "'"):
                    quote = ch
                    buf.append(ch)
                elif ch == "[":
                    depth += 1
                    buf.append(ch)
                elif ch == "]":
                    depth -= 1
                    buf.append(ch)
                elif ch == "," and depth == 0:
                    token = "".join(buf).strip()
                    if token:
                        items.append(_parse_minimal_toml_value(token, key=key, path=path))
                    buf = []
                else:
                    buf.append(ch)
        if quote is not None or depth != 0:
            raise DocKeeperConfigError(f"Invalid TOML array for `{key}` in {path}")
        tail = "".join(buf).strip()
        if tail:
            items.append(_parse_minimal_toml_value(tail, key=key, path=path))
        return items

    try:
        return json.loads(s)
    except json.JSONDecodeError as exc:
        raise DocKeeperConfigError(f"Invalid TOML value for `{key}` in {path} ({exc})") from exc


def _bracket_balance_outside_quotes(fragment: str) -> int:
    quote: str | None = None
    escaped = False
    balance = 0
    for ch in fragment:
        if quote == '"':
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quote = None
        elif quote == "'":
            if ch == "'":
                quote = None
        else:
            if ch in ('"', "'"):
                quote = ch
            elif ch == "[":
                balance += 1
            elif ch == "]":
                balance -= 1
    return balance


def _parse_minimal_toml_doc_keeper(text: str, path: Path) -> dict[str, Any]:
    """Stdlib fallback parser for `[tool.doc-keeper]` when neither `tomllib` nor `tomli` is installed."""
    result: dict[str, Any] = {}
    lines = text.splitlines()
    idx = 0
    current_subpath: list[str] | None = None
    spelling: str | None = None
    table: list[str] = []
    sections: set[tuple[str, ...]] = set()
    names = {"doc-keeper", "doc_keeper"}

    while idx < len(lines):
        raw_line = lines[idx]
        idx += 1
        try:
            clean_line = _strip_toml_comment_outside_quotes(raw_line).strip()
        except ValueError as exc:
            if current_subpath is not None:
                raise DocKeeperConfigError(f"Invalid TOML syntax in {path}: {exc}") from exc
            continue
        if not clean_line:
            continue
        if clean_line.startswith("["):
            if not clean_line.endswith("]"):
                raise DocKeeperConfigError(f"Malformed TOML section header in {path}: {clean_line!r}")
            array_table = clean_line.startswith("[[")
            header = clean_line[2:-2] if array_table else clean_line[1:-1]
            table = [key.strip().strip("\"'") for key in header.split(".")]
            current_subpath = None
            if len(table) >= 2 and table[0] == "tool" and table[1] in names:
                if array_table:
                    raise DocKeeperConfigError(f"Expected a doc-keeper table in {path}, not an array")
                if spelling is not None and spelling != table[1]:
                    raise DocKeeperConfigError(f"Ambiguous doc-keeper table names in {path}")
                spelling = table[1]
                current_subpath = table[2:]
                if tuple(table) in sections or not all(table):
                    raise DocKeeperConfigError(f"Invalid or duplicate doc-keeper table in {path}")
                sections.add(tuple(table))
            continue

        if current_subpath is None:
            # This small fallback cannot interpret inline tables. Never silently skip one.
            key_parts = table + [part.strip().strip("\"'") for part in clean_line.partition("=")[0].split(".")]
            inline_tool = key_parts == ["tool"] and re.search(
                r"[{,]\s*['\"]?doc[-_]keeper['\"]?\s*[=.]", clean_line.partition("=")[2]
            )
            if inline_tool or (len(key_parts) >= 2 and key_parts[0] == "tool" and key_parts[1] in names):
                raise DocKeeperConfigError(f"Use [tool.doc-keeper] tables or install tomli to read {path}")
            continue
        if "=" not in clean_line:
            raise DocKeeperConfigError(f"Malformed TOML assignment in {path}: {clean_line!r}")
        key, rhs = clean_line.split("=", 1)
        key = key.strip().strip("\"'")
        rhs = rhs.strip()
        if rhs.startswith("["):
            buf = [rhs]
            balance = _bracket_balance_outside_quotes(rhs)
            while balance > 0 and idx < len(lines):
                try:
                    nxt = _strip_toml_comment_outside_quotes(lines[idx]).strip()
                except ValueError as exc:
                    raise DocKeeperConfigError(f"Invalid TOML array for `{key}` in {path}: {exc}") from exc
                idx += 1
                if nxt:
                    buf.append(nxt)
                    balance += _bracket_balance_outside_quotes(nxt)
            if balance != 0:
                raise DocKeeperConfigError(f"Unterminated TOML array for `{key}` in {path}")
            val = _parse_minimal_toml_value(" ".join(buf), key=key, path=path)
        else:
            val = _parse_minimal_toml_value(rhs, key=key, path=path)

        cursor: Any = result
        for part in current_subpath:
            if not isinstance(cursor, dict):
                raise DocKeeperConfigError(
                    f"TOML table conflict at `{part}` in {path}: parent is not a table"
                )
            nxt_cursor = cursor.setdefault(part, {})
            if not isinstance(nxt_cursor, dict):
                raise DocKeeperConfigError(
                    f"TOML table conflict at `{part}` in {path}: existing value is not a table"
                )
            cursor = nxt_cursor
        if not isinstance(cursor, dict) or key in cursor:
            raise DocKeeperConfigError(f"TOML key conflict at `{key}` in {path}")
        cursor[key] = val

    return result


def _load_pyproject_doc_keeper(pyproject_path: Path) -> dict[str, Any] | None:
    try:
        raw_text = pyproject_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise DocKeeperConfigError(f"Cannot read {pyproject_path}: {exc}") from exc

    if _STDLIB_TOMLLIB is not None:
        try:
            parsed = _STDLIB_TOMLLIB.loads(raw_text)
        except ValueError as exc:
            raise DocKeeperConfigError(f"Invalid TOML in {pyproject_path}: {exc}") from exc
        tool_tbl = parsed.get("tool") if isinstance(parsed, dict) else None
        if not isinstance(tool_tbl, dict):
            return None
        dk_hyphen = tool_tbl.get("doc-keeper")
        dk_under = tool_tbl.get("doc_keeper")
        if dk_hyphen is not None and dk_under is not None:
            raise DocKeeperConfigError(
                f"Ambiguous `[tool.doc-keeper]` and `[tool.doc_keeper]` both defined in {pyproject_path}"
            )
        dk_cfg = dk_hyphen if dk_hyphen is not None else dk_under
        if dk_cfg is None:
            return None
        return _normalize_and_validate_doc_block(dk_cfg, source=f"{pyproject_path} [tool.doc-keeper]")

    dk_fallback = _parse_minimal_toml_doc_keeper(raw_text, pyproject_path)
    return _normalize_and_validate_doc_block(dk_fallback, source=f"{pyproject_path} [tool.doc-keeper]")


def _repository_root(path: str | Path) -> Path:
    try:
        root = Path(path).resolve()
        if root.is_dir():
            return root
    except (OSError, RuntimeError) as exc:
        raise DocKeeperConfigError(f"Cannot resolve repository directory: {path}") from exc
    raise DocKeeperConfigError(f"Not a repository directory: {path}")


def load_doc_machine_config(
    workspace_root: str | Path | None = None,
    config_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Load and validate the Documentation Machine configuration fail-closed.

    Precedence (lowest to highest):
    1. `DEFAULT_DOC_MACHINE_CONFIG`
    2. `<workspace_root>/config/doc_machine.config.json` (if present)
    3. `<workspace_root>/pyproject.toml` `[tool.doc-keeper]` (if present)
    4. `<workspace_root>/.doc-keeper.json` (if present)
    5. `config_override` (if provided)

    Raises `DocKeeperConfigError` for a non-directory workspace or unreadable or invalid configuration.
    """
    cfg = deepcopy(DEFAULT_DOC_MACHINE_CONFIG)
    if workspace_root is not None:
        root = _repository_root(workspace_root)
        cfg_path = root / "config" / "doc_machine.config.json"
        if cfg_path.is_file():
            _deep_merge_dict(cfg, _load_json_config_file(cfg_path))

        pyproject_path = root / "pyproject.toml"
        if pyproject_path.is_file():
            pyproject_block = _load_pyproject_doc_keeper(pyproject_path)
            if pyproject_block is not None:
                _deep_merge_dict(cfg, pyproject_block)

        dot_cfg_path = root / ".doc-keeper.json"
        if dot_cfg_path.is_file():
            _deep_merge_dict(cfg, _load_json_config_file(dot_cfg_path))

    if config_override is not None:
        validated_override = _normalize_and_validate_doc_block(config_override, source="config_override")
        _deep_merge_dict(cfg, validated_override)

    return cfg


def resolve_doc_machine_dispatch(
    *,
    cause: str,
    task_action: str,
    trigger: str = "deterministic_doc_scan",
    branches_override: Sequence[str] | None = None,
    config_override: dict[str, Any] | None = None,
    workspace_root: str | Path | None = None,
    active_tier: str = "ocean-dev",
) -> dict[str, Any]:
    """Transparent & Configurable Decision Processing Rule Engine (`ellmos-doc-keeper`)."""
    if cause not in VALID_CAUSES:
        raise DocKeeperConfigError(f"Unknown cause {cause!r}; allowed: {sorted(VALID_CAUSES)}")

    cfg = load_doc_machine_config(workspace_root=workspace_root, config_override=config_override)
    return _dispatch(
        cfg, cause=cause, task_action=task_action, trigger=trigger,
        branches_override=branches_override, active_tier=active_tier,
    )


def _dispatch(
    cfg: dict[str, Any],
    *,
    cause: str,
    task_action: str,
    trigger: str = "deterministic_doc_scan",
    branches_override: Sequence[str] | None = None,
    active_tier: str = "ocean-dev",
) -> dict[str, Any]:
    locality = str(cfg.get("execution_locality") or "local_ocean_bach_only")
    rules = cfg.get("decision_processing_rules") or {}
    cause_routing = rules.get("cause_routing") or {}
    trigger_overrides = rules.get("trigger_overrides") or {}

    if branches_override is not None:
        if isinstance(branches_override, (str, bytes)) or not isinstance(branches_override, Sequence):
            raise DocKeeperConfigError("`branches_override` must be a sequence of decision branch strings")
        selected_branches = _validate_branches_list(
            list(branches_override),
            field_name="branches_override",
            source="resolve_doc_machine_dispatch",
        )
        rule_source = "explicit_branches_override"
        rule_reason = "Vom Aufrufer/Operator explizit gesetzte Aktionszweige."
    elif trigger in trigger_overrides and isinstance(trigger_overrides[trigger], dict):
        t_rule = trigger_overrides[trigger]
        selected_branches = list(t_rule.get("branches") or [])
        rule_source = f"trigger_override:{trigger}"
        rule_reason = str(t_rule.get("reason") or f"Trigger-Regel für {trigger}")
    else:
        c_rule = cause_routing.get(cause) or {}
        selected_branches = list(c_rule.get("branches") or [])
        rule_source = f"cause_routing:{cause}"
        rule_reason = str(c_rule.get("reason") or f"Deterministische Regel für Ursache {cause}")

    if cause == "aligned":
        return {
            "dispatch_mode": "none",
            "selected_branches": [],
            "execution_locality": locality,
            "target": "none",
            "developer_redirect_active": False,
            "decision_rule_trace": {
                "transparent": True,
                "trigger": trigger,
                "cause": cause,
                "rule_source": rule_source,
                "reason": rule_reason,
            },
        }

    if cause == "completed_terraforming_doc_lag" or task_action == "none":
        if not selected_branches:
            selected_branches = ["local_doc_update"]
        return {
            "dispatch_mode": "local_doc_update",
            "selected_branches": selected_branches,
            "execution_locality": locality,
            "target": "local_doc_keeper",
            "developer_redirect_active": False,
            "decision_rule_trace": {
                "transparent": True,
                "trigger": trigger,
                "cause": cause,
                "rule_source": rule_source,
                "reason": rule_reason,
            },
        }

    redirect_cfg = cfg.get("wishes_redirect") or {}
    redirect_enabled = bool(redirect_cfg.get("enabled", False))
    required_tier = str(redirect_cfg.get("required_tier") or "ocean-dev")
    allowed_causes = set(redirect_cfg.get("redirect_on_causes") or [])
    if (
        (redirect_enabled and active_tier in (required_tier, "ocean-admin") and cause in allowed_causes)
        or "gitlab_wishes_come_true" in selected_branches
    ):
        if "gitlab_wishes_come_true" not in selected_branches:
            selected_branches = ["gitlab_wishes_come_true"] + selected_branches
        return {
            "dispatch_mode": "wishes_redirect",
            "selected_branches": selected_branches,
            "execution_locality": locality,
            "target": str(redirect_cfg.get("target_mode") or "local_marblerun_chain"),
            "target_chain": str(redirect_cfg.get("target_chain") or "wishes-come-true-local"),
            "local_genie_repo_path": str(redirect_cfg.get("local_genie_repo_path") or ""),
            "wishes_come_true_repo_path": str(redirect_cfg.get("wishes_come_true_repo_path") or ""),
            "developer_redirect_active": True,
            "task_action": task_action,
            "decision_rule_trace": {
                "transparent": True,
                "trigger": trigger,
                "cause": cause,
                "rule_source": "wishes_redirect_developer_feature" if redirect_enabled else rule_source,
                "reason": rule_reason,
            },
        }

    default_dispatch = str(cfg.get("default_repair_dispatch") or "local_taskplan")
    marblerun_cfg = cfg.get("local_marblerun_wishes") or {}
    if (
        default_dispatch in ("local_marblerun_wishes", "local_genie_marblerun")
        or bool(marblerun_cfg.get("enabled", False))
        or "local_genie_marblerun" in selected_branches
    ):
        if "local_genie_marblerun" not in selected_branches:
            selected_branches = ["local_genie_marblerun"] + [b for b in selected_branches if b != "local_taskplan"]
        return {
            "dispatch_mode": "local_marblerun_wishes",
            "selected_branches": selected_branches,
            "execution_locality": locality,
            "target": str(marblerun_cfg.get("chain_name") or "wishes-come-true-local"),
            "developer_redirect_active": False,
            "task_action": task_action,
            "decision_rule_trace": {
                "transparent": True,
                "trigger": trigger,
                "cause": cause,
                "rule_source": rule_source,
                "reason": rule_reason,
            },
        }

    tp_cfg = cfg.get("local_taskplan") or {}
    priority = (
        str(tp_cfg.get("priority_unintended_erosion") or "P1")
        if cause == "unintended_erosion"
        else str(tp_cfg.get("priority_planned_terraforming") or "P2")
    )
    if not selected_branches:
        selected_branches = ["local_taskplan"]
    return {
        "dispatch_mode": "local_taskplan",
        "selected_branches": selected_branches,
        "execution_locality": locality,
        "target": str(tp_cfg.get("db_target") or "bach_or_ocean_taskplan"),
        "assigned_worker": str(tp_cfg.get("assigned_worker") or "background_worker"),
        "priority": priority,
        "developer_redirect_active": False,
        "task_action": task_action,
        "decision_rule_trace": {
            "transparent": True,
            "trigger": trigger,
            "cause": cause,
            "rule_source": rule_source,
            "reason": rule_reason,
        },
    }


def classify_doc_reality_diff(
    *,
    claim_statement: str,
    doc_source: str,
    reality_matches_doc: bool,
    code_has_newer_intentional_change: bool = False,
    planned_in_roadmap_or_decisions: bool = False,
    previously_worked_in_reality: bool = False,
    linked_task_id: str | None = None,
    task_status: str | None = None,
    config_override: dict[str, Any] | None = None,
    workspace_root: str | Path | None = None,
    active_tier: str = "ocean-dev",
) -> dict[str, Any]:
    """Deterministic 3-Cause Classifier & Action Router for Documentation <-> Reality Diffs."""
    cfg = load_doc_machine_config(workspace_root=workspace_root, config_override=config_override)
    return _classify(
        cfg, claim_statement=claim_statement, doc_source=doc_source, reality_matches_doc=reality_matches_doc,
        code_has_newer_intentional_change=code_has_newer_intentional_change,
        planned_in_roadmap_or_decisions=planned_in_roadmap_or_decisions,
        previously_worked_in_reality=previously_worked_in_reality, linked_task_id=linked_task_id,
        task_status=task_status, active_tier=active_tier,
    )


def _classify(
    cfg: dict[str, Any],
    *,
    claim_statement: str,
    doc_source: str,
    reality_matches_doc: bool,
    code_has_newer_intentional_change: bool = False,
    planned_in_roadmap_or_decisions: bool = False,
    previously_worked_in_reality: bool = False,
    linked_task_id: str | None = None,
    task_status: str | None = None,
    active_tier: str = "ocean-dev",
) -> dict[str, Any]:
    if reality_matches_doc:
        dispatch = _dispatch(
            cfg,
            cause="aligned",
            task_action="none",
            active_tier=active_tier,
        )
        return {
            "schema": "ellmos.doc-keeper.diff-classification.v1",
            "claim_statement": claim_statement,
            "doc_source": doc_source,
            "cause": "aligned",
            "deterministic_action": "keep_verified",
            "preserve_soll_in_doc": True,
            "update_ist_in_doc": False,
            "task_action": "none",
            "linked_task_id": linked_task_id,
            "dispatch": dispatch,
        }

    # Cause 3: Completed Terraforming in code with lagging docs
    if code_has_newer_intentional_change and (task_status == "done" or not planned_in_roadmap_or_decisions):
        dispatch = _dispatch(
            cfg,
            cause="completed_terraforming_doc_lag",
            task_action="none",
            active_tier=active_tier,
        )
        return {
            "schema": "ellmos.doc-keeper.diff-classification.v1",
            "claim_statement": claim_statement,
            "doc_source": doc_source,
            "cause": "completed_terraforming_doc_lag",
            "deterministic_action": "update_documentation_to_match_reality",
            "preserve_soll_in_doc": True,
            "update_ist_in_doc": True,
            "task_action": "none",
            "linked_task_id": linked_task_id,
            "dispatch": dispatch,
        }

    # Cause 2: Planned Terraforming pending (doc is ahead of code)
    if planned_in_roadmap_or_decisions and not previously_worked_in_reality:
        task_act = "check_or_adjust_existing_task" if linked_task_id else "create_terraforming_task"
        dispatch = _dispatch(
            cfg,
            cause="planned_terraforming_pending",
            task_action=task_act,
            active_tier=active_tier,
        )
        return {
            "schema": "ellmos.doc-keeper.diff-classification.v1",
            "claim_statement": claim_statement,
            "doc_source": doc_source,
            "cause": "planned_terraforming_pending",
            "deterministic_action": "mark_soll_vs_ist_and_sync_task",
            "preserve_soll_in_doc": True,
            "update_ist_in_doc": True,
            "task_action": task_act,
            "linked_task_id": linked_task_id,
            "task_status": task_status or "missing_task",
            "dispatch": dispatch,
        }

    # Cause 1: Unintended Erosion / Drift (code broke unintentionally)
    dispatch = _dispatch(
        cfg,
        cause="unintended_erosion",
        task_action="create_bugfix_terraforming_task",
        active_tier=active_tier,
    )
    return {
        "schema": "ellmos.doc-keeper.diff-classification.v1",
        "claim_statement": claim_statement,
        "doc_source": doc_source,
        "cause": "unintended_erosion",
        "deterministic_action": "create_repair_task_and_keep_soll_doc",
        "preserve_soll_in_doc": True,
        "update_ist_in_doc": True,
        "task_action": "create_bugfix_terraforming_task",
        "linked_task_id": linked_task_id,
        "dispatch": dispatch,
    }
