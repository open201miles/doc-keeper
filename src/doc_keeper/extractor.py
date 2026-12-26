"""Generic Repository Claim Extractor & 3-Cause Reality Auditor (`doc-keeper`)."""
from __future__ import annotations

import ast
import fnmatch
import posixpath
import re
import subprocess
import sys
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from .classifier import DocKeeperConfigError, _classify, load_doc_machine_config

if sys.version_info >= (3, 11):
    import tomllib as _STDLIB_TOMLLIB
else:
    try:
        import tomli as _STDLIB_TOMLLIB  # type: ignore[no-redef]
    except ModuleNotFoundError:  # pragma: no cover
        _STDLIB_TOMLLIB = None  # type: ignore[assignment]

PATH_CLAIM_RE = re.compile(
    r"(?:`([A-Za-z0-9_./-]+\.(?:py|json|toml|yaml|yml|sh|ps1|txt|astro|ts|js))`|\[[^\]]+\]\(([A-Za-z0-9_./-]+\.(?:py|json|toml|yaml|yml|sh|ps1|txt|astro|ts|js|md))(?:[?#][^\s)]*)?\))"
)
SYMBOL_CALL_RE = re.compile(r"`([a-zA-Z_][a-zA-Z0-9_]*)\(\)`")
INLINE_CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
LONG_CLI_FLAG_RE = re.compile(r"(?:^|\s|\[)(--[A-Za-z0-9][A-Za-z0-9_-]*)(?=\s|=|\]|$)")
AST_FLAG_TOKEN_RE = re.compile(r"^(?:--[A-Za-z0-9][A-Za-z0-9_-]*|-[A-Za-z0-9])$")
SHELL_PROMPT_RE = re.compile(r"^(?:\$|PS(?:>[ \t]*|[ \t]+[A-Za-z]:[^>]*>))\s*")
SHELL_SPLIT_RE = re.compile(r"\s*(?:&&|\|\||;|\|)\s*")
ENV_ASSIGN_RE = re.compile(r"^(?:\$env:[A-Za-z_][A-Za-z0-9_]*=(?:'[^']*'|\"[^\"]*\"|\S+)|[A-Za-z_][A-Za-z0-9_]*=\S+)\s+")

PLAN_DOC_NAMES = ("TODO.md", "DECISIONS.md", "AKTUELLER-PLAN.md", "ANFORDERUNGEN-DETAIL.md", "ROADMAP.md")
EXCLUDED_CODE_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", "build", "dist"}
SHELL_FENCE_LANGS = {"", "bash", "sh", "shell", "zsh", "console", "powershell", "pwsh", "cmd", "bat", "text"}


def _normalize_rel_path(raw: str) -> str:
    """Normalize backslashes and strip only leading `./` segments while preserving dotfiles and `../`."""
    norm = raw.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _repo_file(root: Path, target: str) -> bool:
    """A claim is for a file inside this repository, never a sibling checkout."""
    relative = PurePosixPath(target)
    if relative.is_absolute() or ".." in relative.parts:
        return False
    try:
        path = (root / target).resolve()
        return path.is_relative_to(root) and path.is_file()
    except (OSError, RuntimeError):
        return False


def _collect_python_symbols(repo_root: Path) -> set[str]:
    """Collect all top-level and class-level function and class names across `.py` files in `repo_root`."""
    symbols: set[str] = set()
    for py_file in repo_root.rglob("*.py"):
        if any(part in EXCLUDED_CODE_DIRS for part in py_file.parts):
            continue
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                symbols.add(node.name)
    return symbols


def _call_func_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _add_split_option_tokens(raw_token: str, flags: set[str]) -> list[str]:
    """Parse single or dual (`--shout / --no-shout`, `-v/--verbose`) option strings into `flags`."""
    added: list[str] = []
    for part in re.split(r"[/;]", raw_token):
        tok = part.strip()
        if AST_FLAG_TOKEN_RE.match(tok):
            flags.add(tok)
            added.append(tok)
    return added


def _is_boolean_optional_action(expr: ast.AST) -> bool:
    return _call_func_name(expr) == "BooleanOptionalAction"


def _is_bool_annotation_or_default(ann: ast.AST | None, default: ast.AST | None) -> bool:
    if isinstance(ann, ast.Name) and ann.id == "bool":
        return True
    if isinstance(default, ast.Constant) and isinstance(default.value, bool):
        return True
    if isinstance(default, ast.Call) and _call_func_name(default.func) == "Option" and default.args:
        first = default.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, bool):
            return True
    return False


def _extract_call_from_default_or_annotated(ann: ast.AST | None, default: ast.AST | None) -> ast.Call | None:
    if isinstance(default, ast.Call) and _call_func_name(default.func) in {"Option", "Argument"}:
        return default
    if isinstance(ann, ast.Subscript) and _call_func_name(ann.value) == "Annotated":
        slice_node = ann.slice
        elts = slice_node.elts if isinstance(slice_node, ast.Tuple) else [slice_node]
        for elt in elts[1:]:
            if isinstance(elt, ast.Call) and _call_func_name(elt.func) in {"Option", "Argument"}:
                return elt
    return None


def _scope_nodes(fn: ast.FunctionDef) -> Iterable[ast.AST]:
    """Visit one local scope without attributing another function's options to it."""
    stack = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
                             ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


def _manual_cli_flags(tree: ast.Module) -> set[str]:
    """Follow simple argv slices and direct module-level dispatch. Do not execute the CLI."""
    funcs = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    if "main" not in funcs or not any(isinstance(node, ast.Import) and any(
            name.name == "sys" and not name.asname for name in node.names) for node in tree.body):
        return set()
    if not any(isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "main"
               for statement in tree.body if isinstance(statement, ast.If)
               and ast.unparse(statement.test) == "__name__ == '__main__'" for call in ast.walk(statement)):
        return set()

    def is_sequence(node: ast.AST, known: set[str]) -> bool:
        if isinstance(node, ast.IfExp):
            return (isinstance(node.orelse, ast.Name) and node.orelse.id == "argv"
                    and ast.unparse(node.test) == "argv is None" and is_sequence(node.body, known))
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
            return is_sequence(node.value, known)
        return (isinstance(node, ast.Name) and node.id in known) or (
            isinstance(node, ast.Attribute) and node.attr == "argv"
            and isinstance(node.value, ast.Name) and node.value.id == "sys"
        )

    def reads_option(fn: ast.FunctionDef) -> bool:
        params = fn.args.args
        if len(params) < 2:
            return False
        sequence, flag = params[0].arg, params[1].arg
        return any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                   and node.func.attr == "index" and isinstance(node.func.value, ast.Name)
                   and node.func.value.id == sequence and node.args
                   and isinstance(node.args[0], ast.Name) and node.args[0].id == flag
                   for node in _scope_nodes(fn))

    flags: set[str] = set()
    queue = [("main", False)]
    visited: set[tuple[str, bool]] = set()
    while queue:
        name, passed = queue.pop()
        if (name, passed) in visited:
            continue
        visited.add((name, passed))
        fn = funcs[name]
        sequences = {fn.args.args[0].arg} if passed and fn.args.args else set()
        nodes = list(_scope_nodes(fn))
        assignments = sorted((n for n in nodes if isinstance(n, ast.Assign)), key=lambda n: n.lineno)
        redefined = set()
        for assign in assignments:
            if len(assign.targets) == 1 and isinstance(assign.targets[0], ast.Name):
                target = assign.targets[0].id
                if target in sequences:
                    redefined.add(target)
                if target not in redefined and is_sequence(assign.value, sequences):
                    sequences.add(target)
        sequences.difference_update(redefined)
        for node in nodes:
            value = None
            if (isinstance(node, ast.Compare) and len(node.ops) == 1
                    and isinstance(node.ops[0], (ast.In, ast.NotIn))
                    and is_sequence(node.comparators[0], sequences)):
                value = node.left
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                  and node.func.id in funcs and node.args and is_sequence(node.args[0], sequences)):
                if len(node.args) > 1 and reads_option(funcs[node.func.id]):
                    value = node.args[1]
                else:
                    queue.append((node.func.id, True))
            if isinstance(value, ast.Constant) and isinstance(value.value, str) and AST_FLAG_TOKEN_RE.fullmatch(value.value):
                flags.add(value.value)
    return flags


def _collect_python_cli_metadata(repo_root: Path) -> tuple[set[str], set[str]]:
    """Statically extract CLI option flags and `ArgumentParser(prog=...)` names from non-test `.py` files."""
    flags: set[str] = set()
    prog_names: set[str] = set()
    test_dirs = {"tests", "test", "__tests__"}

    for py_file in repo_root.rglob("*.py"):
        rel_parts = py_file.relative_to(repo_root).parts
        if any(part in EXCLUDED_CODE_DIRS or part in test_dirs for part in rel_parts):
            continue
        if py_file.name.startswith("test_") or py_file.name.endswith("_test.py"):
            continue
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue

        if py_file.name == "__main__.py":
            flags.update(_manual_cli_flags(tree))
        local_functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
        typer_modules: set[str] = set()
        typer_runners: set[str] = set()
        uses_typer = False
        typer_apps: set[str] = set()
        for top_node in ast.walk(tree):
            if isinstance(top_node, ast.Import):
                typer_modules.update(alias.asname or "typer" for alias in top_node.names if alias.name == "typer")
                if any(alias.name == "typer" or alias.name.startswith("typer.") for alias in top_node.names):
                    uses_typer = True
            elif isinstance(top_node, ast.ImportFrom):
                if top_node.module == "typer" and not top_node.level:
                    typer_runners.update(alias.asname or "run" for alias in top_node.names if alias.name == "run")
                if top_node.module == "typer" or (top_node.module and top_node.module.startswith("typer.")):
                    uses_typer = True
            elif (
                isinstance(top_node, ast.Assign)
                and isinstance(top_node.value, ast.Call)
                and _call_func_name(top_node.value.func) == "Typer"
            ):
                uses_typer = True
                for tgt in top_node.targets:
                    if isinstance(tgt, ast.Name):
                        typer_apps.add(tgt.id)

        # A single-command Typer application need not have an app or a decorator.
        single_commands: set[str] = set()
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or not call.args or not isinstance(call.args[0], ast.Name):
                continue
            func = call.func
            if (isinstance(func, ast.Name) and func.id in typer_runners) or (
                isinstance(func, ast.Attribute) and func.attr == "run"
                and isinstance(func.value, ast.Name) and func.value.id in typer_modules
            ):
                single_commands.add(call.args[0].id)

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                is_typer_cmd = node.name in single_commands and node in tree.body
                if is_typer_cmd:
                    flags.update({"--help", "-h"})
                for dec in node.decorator_list:
                    dec_target = dec.func if isinstance(dec, ast.Call) else dec
                    dec_name = _call_func_name(dec_target)
                    if dec_name in {"command", "group", "callback"}:
                        flags.update({"--help", "-h"})
                        if isinstance(dec, ast.Call):
                            for kw in dec.keywords:
                                if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                                    c_name = kw.value.value.strip()
                                    if c_name and " " not in c_name:
                                        prog_names.add(c_name)
                        if dec_name == "callback" or (
                            isinstance(dec_target, ast.Attribute)
                            and isinstance(dec_target.value, ast.Name)
                            and (
                                dec_target.value.id in typer_apps
                                or (uses_typer and dec_target.value.id != "click")
                            )
                        ):
                            is_typer_cmd = True
                    elif dec_name == "version_option":
                        flags.add("--version")
                    elif dec_name == "help_option":
                        flags.update({"--help", "-h"})

                # Derive Typer parameter flags (e.g. `fail_fast: bool = False` -> `--fail-fast` / `--no-fail-fast`)
                all_args = list(node.args.posonlyargs) + list(node.args.args)
                defaults_pad: list[ast.AST | None] = [None] * (len(all_args) - len(node.args.defaults)) + list(
                    node.args.defaults
                )
                kw_pairs = list(zip(node.args.kwonlyargs, node.args.kw_defaults))
                for arg_node, def_node in list(zip(all_args, defaults_pad)) + kw_pairs:
                    if arg_node.arg in {"self", "cls", "ctx", "context"}:
                        continue
                    if isinstance(arg_node.annotation, (ast.Name, ast.Attribute)) and _call_func_name(
                        arg_node.annotation
                    ) == "Context":
                        continue
                    spec_call = _extract_call_from_default_or_annotated(arg_node.annotation, def_node)
                    if spec_call is not None and _call_func_name(spec_call.func) == "Argument":
                        continue
                    explicit_param_flags: list[str] = []
                    if spec_call is not None:
                        for s_arg in spec_call.args:
                            if isinstance(s_arg, ast.Constant) and isinstance(s_arg.value, str):
                                explicit_param_flags.extend(_add_split_option_tokens(s_arg.value, flags))
                    if not explicit_param_flags and (spec_call is not None or (is_typer_cmd and def_node is not None)):
                        kebab = arg_node.arg.strip("_").replace("_", "-")
                        if kebab:
                            flags.add(f"--{kebab}")
                            if _is_bool_annotation_or_default(arg_node.annotation, def_node):
                                flags.add(f"--no-{kebab}")

            elif isinstance(node, ast.Call):
                fname = _call_func_name(node.func)
                if fname in {"ArgumentParser", "OptionParser", "Typer"}:
                    add_help = True
                    for kw in node.keywords:
                        if kw.arg == "add_help" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                            add_help = False
                        elif kw.arg == "prog" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                            prog_val = kw.value.value.strip()
                            if prog_val and " " not in prog_val:
                                prog_names.add(prog_val)
                    if add_help:
                        flags.update({"--help", "-h"})

                elif fname == "version_option":
                    flags.add("--version")
                    for arg in node.args:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            _add_split_option_tokens(arg.value, flags)

                elif fname == "help_option":
                    flags.update({"--help", "-h"})
                    for arg in node.args:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            _add_split_option_tokens(arg.value, flags)

                elif fname in {"add_argument", "add_option", "option", "Option"}:
                    if isinstance(node.func, ast.Name) and fname in local_functions:
                        continue  # A local helper named option is not a Click decorator.
                    has_bool_opt_action = any(
                        kw.arg == "action" and _is_boolean_optional_action(kw.value) for kw in node.keywords
                    )
                    call_added: list[str] = []
                    for arg in node.args:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            call_added.extend(_add_split_option_tokens(arg.value, flags))
                    if has_bool_opt_action:
                        for f_tok in call_added:
                            if f_tok.startswith("--") and not f_tok.startswith("--no-"):
                                flags.add(f"--no-{f_tok[2:]}")

    return flags, prog_names


def _read_pyproject_scripts(repo_root: Path) -> tuple[set[str], set[str]]:
    """Read `[project.scripts]` CLI entrypoints and target modules from `pyproject.toml`."""
    scripts: set[str] = set()
    modules: set[str] = set()
    pyproject_path = repo_root / "pyproject.toml"
    if not pyproject_path.is_file():
        return scripts, modules
    try:
        raw_text = pyproject_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return scripts, modules

    if _STDLIB_TOMLLIB is not None:
        try:
            data = _STDLIB_TOMLLIB.loads(raw_text)
        except ValueError:
            data = {}
        proj_scripts = (data.get("project") or {}).get("scripts") if isinstance(data, dict) else None
        if isinstance(proj_scripts, dict):
            for s_name, target in proj_scripts.items():
                if isinstance(s_name, str) and s_name.strip():
                    scripts.add(s_name.strip())
                if isinstance(target, str) and target.strip():
                    mod_path = target.split(":", 1)[0].strip()
                    if mod_path:
                        modules.add(mod_path)
                        modules.add(mod_path.split(".", 1)[0])
        return scripts, modules

    # Minimal line fallback when running on bare Python 3.10 without `tomli`
    in_scripts = False
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            in_scripts = stripped[1:-1].strip() == "project.scripts"
            continue
        if in_scripts and "=" in stripped:
            k, v = stripped.split("=", 1)
            s_name = k.strip().strip("\"'")
            target = v.split("#", 1)[0].strip().strip("\"'")
            if s_name:
                scripts.add(s_name)
            if target:
                mod_path = target.split(":", 1)[0].strip()
                if mod_path:
                    modules.add(mod_path)
                    modules.add(mod_path.split(".", 1)[0])
    return scripts, modules


def _discover_repo_cli_targets(
    repo_root: Path,
    *,
    prog_names: Iterable[str] = (),
    configured_commands: Iterable[str] = (),
) -> tuple[set[str], set[str]]:
    """Discover standalone CLI script names (`doc-keeper`) and `python -m <module>` targets (`doc_keeper`)."""
    scripts, modules = _read_pyproject_scripts(repo_root)
    for p in prog_names:
        if p and not p.endswith(".py"):
            scripts.add(p)
    for cmd in configured_commands:
        c = cmd.strip()
        if c:
            scripts.add(c)

    non_pkg_dirs = EXCLUDED_CODE_DIRS | {
        "tests",
        "test",
        "__tests__",
        "docs",
        "config",
        "assets",
        "prompts",
        "examples",
        "scripts",
    }
    for base in (repo_root / "src", repo_root):
        if not base.is_dir():
            continue
        for child in base.iterdir():
            if not child.is_dir() or child.name.startswith(".") or child.name in non_pkg_dirs:
                continue
            if (child / "__init__.py").is_file() or (child / "__main__.py").is_file():
                modules.add(child.name)

    return scripts, modules


def _extract_flags_from_cli_segment(
    raw_segment: str,
    *,
    script_commands: set[str],
    module_commands: set[str],
) -> list[str]:
    """Return long CLI flags if `raw_segment` invokes one of this repository's CLI commands."""
    seg = SHELL_PROMPT_RE.sub("", raw_segment.strip())
    if not seg or seg.startswith("#"):
        return []
    seg = re.sub(r"\s+#.*$", "", seg).strip()
    if not seg:
        return []

    found_flags: list[str] = []
    for part in SHELL_SPLIT_RE.split(seg):
        cmd_str = part.strip()
        while True:
            nxt = ENV_ASSIGN_RE.sub("", cmd_str, count=1).strip()
            if nxt == cmd_str:
                break
            cmd_str = nxt
        if not cmd_str:
            continue

        tokens = cmd_str.split()
        if not tokens:
            continue

        idx = 0
        first_base = PurePosixPath(tokens[0].replace("\\", "/")).name
        if first_base.lower().endswith(".exe"):
            first_base = first_base[:-4]

        if first_base == "uv" and len(tokens) >= 3 and tokens[1] == "run":
            idx = 2
            first_base = PurePosixPath(tokens[idx].replace("\\", "/")).name
            if first_base.lower().endswith(".exe"):
                first_base = first_base[:-4]

        matched_invocation = False
        arg_tail_tokens: list[str] = []

        if first_base in script_commands:
            matched_invocation = True
            arg_tail_tokens = tokens[idx + 1 :]
        elif first_base in {"python", "python3", "py"}:
            pos = idx + 1
            while pos < len(tokens):
                tok = tokens[pos]
                if tok in {"-B", "-u", "-O", "-OO", "-E", "-s", "-S", "-I", "-q"}:
                    pos += 1
                elif tok in {"-X", "-W"} and pos + 1 < len(tokens):
                    pos += 2
                elif tok == "-m" and pos + 1 < len(tokens):
                    mod_tok = tokens[pos + 1]
                    if mod_tok in module_commands or mod_tok.split(".", 1)[0] in module_commands:
                        matched_invocation = True
                        arg_tail_tokens = tokens[pos + 2 :]
                    break
                else:
                    break

        if not matched_invocation or not arg_tail_tokens:
            continue

        if "--" in arg_tail_tokens:
            arg_tail_tokens = arg_tail_tokens[: arg_tail_tokens.index("--")]
        tail_text = " ".join(arg_tail_tokens)
        for m in LONG_CLI_FLAG_RE.finditer(tail_text):
            found_flags.append(m.group(1))

    return found_flags


def _iter_doc_cli_candidates(markdown_text: str) -> list[str]:
    """Yield candidate shell lines from fenced shell blocks (joining `\\` continuations) and inline code spans."""
    candidates: list[str] = []
    in_fence = False
    fence_marker = ""
    is_shell_fence = False
    continuation_buf: list[str] = []

    for raw_line in markdown_text.splitlines():
        stripped = raw_line.strip()
        if not in_fence:
            m_open = re.match(r"^(`{3,}|~{3,})([^\s`~]*)", stripped)
            if m_open:
                in_fence = True
                fence_marker = m_open.group(1)
                lang = (m_open.group(2) or "").strip().lower()
                is_shell_fence = lang in SHELL_FENCE_LANGS
                continuation_buf = []
                continue
            for span_match in INLINE_CODE_SPAN_RE.finditer(raw_line):
                candidates.append(span_match.group(1))
        else:
            if stripped.startswith(fence_marker) and stripped.strip(fence_marker[0]).strip() == "":
                if is_shell_fence and continuation_buf:
                    candidates.append(" ".join(continuation_buf))
                in_fence = False
                fence_marker = ""
                is_shell_fence = False
                continuation_buf = []
                continue
            if is_shell_fence:
                if not stripped or stripped.startswith("#"):
                    if continuation_buf:
                        candidates.append(" ".join(continuation_buf))
                        continuation_buf = []
                    continue
                if stripped.endswith("\\"):
                    continuation_buf.append(stripped[:-1].strip())
                else:
                    continuation_buf.append(stripped)
                    candidates.append(" ".join(continuation_buf))
                    continuation_buf = []

    if is_shell_fence and continuation_buf:
        candidates.append(" ".join(continuation_buf))
    return candidates


def _match_claim_exception(
    claim: dict[str, Any],
    claim_exceptions: dict[str, Any],
) -> str | None:
    """Return the matched exception pattern if `claim` is covered by `claim_exceptions`, else `None`."""
    ctype = claim["claim_type"]
    target = str(claim["target"])

    if ctype == "file_path":
        target_norm = _normalize_rel_path(target)
        target_name = PurePosixPath(target_norm).name
        for raw_pat in claim_exceptions.get("ignore_paths") or []:
            pat = _normalize_rel_path(str(raw_pat))
            if not pat:
                continue
            if pat.endswith("/") and target_norm.startswith(pat):
                return raw_pat
            if target_norm == pat or fnmatch.fnmatchcase(target_norm, pat):
                return raw_pat
            if "/" not in pat and fnmatch.fnmatchcase(target_name, pat):
                return raw_pat

    elif ctype == "python_symbol":
        sym_clean = target.removesuffix("()")
        for raw_pat in claim_exceptions.get("ignore_symbols") or []:
            pat = str(raw_pat).strip()
            pat_clean = pat.removesuffix("()")
            if pat_clean and (sym_clean == pat_clean or fnmatch.fnmatchcase(sym_clean, pat_clean)):
                return raw_pat

    elif ctype == "cli_flag":
        for raw_pat in claim_exceptions.get("ignore_cli_flags") or []:
            pat = str(raw_pat).strip()
            if pat and (target == pat or fnmatch.fnmatchcase(target, pat)):
                return raw_pat

    return None


def _collect_plan_text(repo_root: Path) -> str:
    """Concatenate roadmap/plan/decision files in `repo_root` to detect planned Terraforming."""
    chunks: list[str] = []
    for name in PLAN_DOC_NAMES:
        p = repo_root / name
        if p.is_file():
            try:
                chunks.append(p.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                pass
    return "\n".join(chunks)


def _existed_in_git_history(repo_root: Path, token: str, *, claim_type: str = "") -> bool:
    """Check via `git log` whether `token` previously existed in repository code/files (Erosion detection).

    Uses attached `-S<token>` so flag tokens like `--help` cannot be parsed as `git log` options,
    and scopes symbol/CLI-flag searches to `*.py` files so committed documentation does not self-match.
    """
    if not (repo_root / ".git").exists():
        return False
    if claim_type == "file_path":
        ref = PurePosixPath(token)
        if ref.is_absolute() or ".." in ref.parts:
            return False
        cmd = ["git", "-C", str(repo_root), "log", "-n", "1", "--oneline", "--", token]
    elif claim_type in {"python_symbol", "cli_flag"}:
        cmd = ["git", "-C", str(repo_root), "log", "-n", "1", "--oneline", f"-S{token}", "--", "*.py"]
    else:
        cmd = ["git", "-C", str(repo_root), "log", "-n", "1", "--oneline", f"-S{token}"]
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return res.returncode == 0 and bool(res.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        return False


def _repository_root(path: str | Path) -> Path:
    try:
        root = Path(path).resolve()
        if root.is_dir():
            return root
    except (OSError, RuntimeError) as exc:
        raise DocKeeperConfigError(f"Cannot resolve repository directory: {path}") from exc
    raise DocKeeperConfigError(f"Not a repository directory: {path}")


def extract_repo_claims(
    repo_root: str | Path,
    doc_globs: tuple[str, ...] = ("README*.md", "SKILL*.md", "docs/**/*.md"),
    *,
    include_cli_flags: bool = True,
    cli_commands: Iterable[str] = (),
    apply_exceptions: bool = False,
    config_override: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Extract verifiable file-path, Python-symbol, and CLI-flag claims from documentation files."""
    root = _repository_root(repo_root)
    cfg = load_doc_machine_config(workspace_root=root, config_override=config_override)

    return _extract_claims(root, doc_globs, cfg, include_cli_flags, cli_commands, apply_exceptions)


def _extract_claims(
    root: Path,
    doc_globs: tuple[str, ...],
    cfg: dict[str, Any],
    include_cli_flags: bool = True,
    cli_commands: Iterable[str] = (),
    apply_exceptions: bool = False,
) -> list[dict[str, Any]]:
    cli_cfg = cfg.get("cli_claim_extraction") or {}
    cli_enabled = include_cli_flags and bool(cli_cfg.get("enabled", True))
    extra_cmds: list[str] = list(cli_commands) + list(cli_cfg.get("commands") or [])

    script_commands: set[str] = set()
    module_commands: set[str] = set()
    if cli_enabled:
        _defined_flags, prog_names = _collect_python_cli_metadata(root)
        script_commands, module_commands = _discover_repo_cli_targets(
            root,
            prog_names=prog_names,
            configured_commands=extra_cmds,
        )

    doc_files: list[Path] = []
    for pattern in doc_globs:
        for p in root.glob(pattern):
            if p not in doc_files and p.name not in PLAN_DOC_NAMES and _repo_file(root, p.relative_to(root).as_posix()):
                doc_files.append(p)

    claims: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for doc_path in sorted(doc_files):
        rel_doc = doc_path.relative_to(root).as_posix()
        try:
            text = doc_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        # 1. File path claims
        for match in PATH_CLAIM_RE.finditer(text):
            link = match.group(2)
            raw_path = _normalize_rel_path(match.group(1) or link or "")
            if link:
                # A Markdown link is relative to its page, not the repository root.
                # Preserve excess '..' so external references stay visible to exception rules.
                raw_path = posixpath.normpath(posixpath.join(posixpath.dirname(rel_doc), raw_path))
            if (
                not raw_path
                or raw_path.startswith(("http://", "https://", "file://", "<"))
                or "*" in raw_path
                or (
                    not link
                    and "/" not in raw_path
                    and not _repo_file(root, raw_path)
                    and raw_path.endswith((".txt", ".json", ".py", ".sh", ".ps1"))
                )
            ):
                continue
            key = (rel_doc, "file_path", raw_path)
            if key in seen:
                continue
            seen.add(key)
            claims.append(
                {
                    "doc_source": rel_doc,
                    "claim_type": "file_path",
                    "target": raw_path,
                    "claim_statement": f"Referenced path `{raw_path}` exists in repository",
                }
            )

        # 2. Function/Method symbol claims `func_name()`
        for match in SYMBOL_CALL_RE.finditer(text):
            sym = match.group(1)
            if len(sym) < 4 or sym in {"print", "open", "dict", "list", "set", "str", "int", "bool", "main", "init"}:
                continue
            key = (rel_doc, "python_symbol", sym)
            if key in seen:
                continue
            seen.add(key)
            claims.append(
                {
                    "doc_source": rel_doc,
                    "claim_type": "python_symbol",
                    "target": sym,
                    "claim_statement": f"Python symbol `{sym}()` is defined in codebase",
                }
            )

        # 3. Repository CLI option flag claims `--flag`
        if cli_enabled and (script_commands or module_commands):
            for candidate in _iter_doc_cli_candidates(text):
                for flag in _extract_flags_from_cli_segment(
                    candidate,
                    script_commands=script_commands,
                    module_commands=module_commands,
                ):
                    key = (rel_doc, "cli_flag", flag)
                    if key in seen:
                        continue
                    seen.add(key)
                    claims.append(
                        {
                            "doc_source": rel_doc,
                            "claim_type": "cli_flag",
                            "target": flag,
                            "claim_statement": f"CLI option `{flag}` is defined by repository CLI parser",
                        }
                    )

    if apply_exceptions:
        exc_cfg = cfg.get("claim_exceptions") or {}
        claims = [c for c in claims if _match_claim_exception(c, exc_cfg) is None]

    return claims


def audit_repository(
    repo_root: str | Path,
    *,
    doc_globs: tuple[str, ...] = ("README*.md", "SKILL*.md", "docs/**/*.md"),
    config_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run a complete 3-Cause Documentation Audit on `repo_root` (`ellmos.doc-keeper-audit-report.v1`)."""
    root = _repository_root(repo_root)
    cfg = load_doc_machine_config(workspace_root=root, config_override=config_override)
    cli_cfg = cfg.get("cli_claim_extraction") or {}
    cli_enabled = bool(cli_cfg.get("enabled", True))

    raw_claims = _extract_claims(root, doc_globs, cfg)

    exc_cfg = cfg.get("claim_exceptions") or {}
    probed_claims: list[dict[str, Any]] = []
    ignored: list[dict[str, Any]] = []
    for item in raw_claims:
        matched_pat = _match_claim_exception(item, exc_cfg)
        if matched_pat is not None:
            ignored.append(
                {
                    "doc_source": item["doc_source"],
                    "claim_type": item["claim_type"],
                    "target": item["target"],
                    "matched_exception": matched_pat,
                }
            )
        else:
            probed_claims.append(item)

    py_symbols = _collect_python_symbols(root)
    cli_flags, _prog_names = _collect_python_cli_metadata(root) if cli_enabled else (set(), set())
    plan_text = _collect_plan_text(root)

    findings: list[dict[str, Any]] = []
    counts = {
        "total_claims_probed": len(probed_claims),
        "aligned_claims": 0,
        "ignored_claims": len(ignored),
        "unintended_erosion": 0,
        "planned_terraforming_pending": 0,
        "completed_terraforming_doc_lag": 0,
    }

    for item in probed_claims:
        target = item["target"]
        ctype = item["claim_type"]
        if ctype == "file_path":
            matches = _repo_file(root, target)
        elif ctype == "cli_flag":
            matches = target in cli_flags
        else:
            matches = target in py_symbols

        if matches:
            counts["aligned_claims"] += 1
            continue

        in_plan = target in plan_text
        existed_before = _existed_in_git_history(root, target, claim_type=ctype)
        code_advanced = not in_plan and not existed_before

        diff = _classify(
            cfg,
            claim_statement=item["claim_statement"],
            doc_source=item["doc_source"],
            reality_matches_doc=False,
            code_has_newer_intentional_change=code_advanced,
            planned_in_roadmap_or_decisions=in_plan,
            previously_worked_in_reality=existed_before and not in_plan,
        )
        diff["claim_type"] = ctype
        diff["target"] = target
        cause = diff["cause"]
        counts[cause] = counts.get(cause, 0) + 1
        findings.append(diff)

    return {
        "schema": "ellmos.doc-keeper-audit-report.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "repository": root.name,
        "repository_path": str(root),
        "summary": counts,
        "ignored": ignored,
        "findings": findings,
    }
