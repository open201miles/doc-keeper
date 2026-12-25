"""CLI entry point for `doc-keeper` (`python -m doc_keeper`)."""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from .classifier import DocKeeperConfigError, load_doc_machine_config
from .extractor import audit_repository
from .terminology import TerminologySpecError, audit_terminology_cross_repo


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="doc-keeper",
        description="3-Cause Documentation Auditor & Decision Processing Rule Router (open201miles / mile201 & mile200 Legacy).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("audit", help="Audit a repository's documentation against code reality.")
    p_audit.add_argument("repo", nargs="?", default=".", help="Target repository path (default: current directory)")
    p_audit.add_argument("--json", action="store_true", help="Print full JSON report to stdout")
    p_audit.add_argument("--output", type=Path, help="Write JSON report to file")
    p_audit.add_argument(
        "--fail-on-findings",
        action="store_true",
        help="Return exit code 1 if any documentation discrepancies are found",
    )

    p_rules = sub.add_parser("rules", help="Show active Decision Processing Rules for a repository.")
    p_rules.add_argument("repo", nargs="?", default=".", help="Target repository path")

    p_term = sub.add_parser(
        "terminology",
        help="Check single-repo or cross-repo terminology congruence against a canonical JSON spec.",
    )
    p_term.add_argument("repos", nargs="+", help="One or more target repository paths")
    p_term.add_argument(
        "--spec",
        type=Path,
        required=True,
        help="Path to canonical terminology spec (e.g. terminology-congruence.v1.json)",
    )
    p_term.add_argument("--include-tests", action="store_true", help="Also scan test files")
    p_term.add_argument("--json", action="store_true", help="Print full JSON report to stdout")
    p_term.add_argument("--output", type=Path, help="Write JSON report to file")
    p_term.add_argument(
        "--fail-on-violations",
        action="store_true",
        help="Return exit code 1 if any terminology violations are found",
    )

    args = parser.parse_args(argv)
    if args.command == "rules":
        try:
            cfg = load_doc_machine_config(Path(args.repo).resolve())
        except DocKeeperConfigError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(cfg, indent=2, ensure_ascii=False))
        return 0

    if args.command == "terminology":
        try:
            report = audit_terminology_cross_repo(
                [Path(r).resolve() for r in args.repos],
                args.spec,
                include_tests=args.include_tests,
            )
        except TerminologySpecError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if args.json or not args.output:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        if args.fail_on_violations and not report["ok"]:
            return 1
        return 0

    try:
        report = audit_repository(Path(args.repo).resolve())
    except DocKeeperConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.json or not args.output:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    if args.fail_on_findings and report["findings"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
