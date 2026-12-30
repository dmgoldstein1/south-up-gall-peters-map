#!/usr/bin/env python3
"""Fast zero-dependency static quality gate and pure-Python unit checks for CI & local dev.

Guards against regressions that otherwise surface late in Codacy/Lizard or Ruff:
  1. Valid Python syntax across all scripts/*.py.
  2. Shebang vs executable-bit hygiene (Ruff EXE001).
  3. Maintainability bounds aligned with Codacy Lizard:
     - File NLOC <= MAX_FILE_NLOC (980; Codacy critical threshold 1000)
     - Function NLOC <= MAX_FUNC_NLOC (150; Codacy critical threshold 150)
     - Function McCabe cyclomatic complexity <= MAX_FUNC_CCN (45; Codacy critical threshold 50)
  4. Fast pure-Python unit assertions on country_names.py and expected_text.py.
"""
from __future__ import annotations

import ast
import os
import pathlib
import stat
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from country_names import compact_name, display_name, get_expected_variants
from expected_text import audit_expected_texts

MAX_FILE_NLOC = 980
MAX_FUNC_NLOC = 150
MAX_FUNC_CCN = 45

_BRANCH_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ExceptHandler,
    ast.With,
    ast.AsyncWith,
    ast.IfExp,
    ast.Assert,
)


def _count_nloc(lines: list[str]) -> int:
    return sum(1 for ln in lines if ln.strip() and not ln.strip().startswith("#"))


def _func_ccn(node: ast.AST) -> int:
    """Compute McCabe cyclomatic complexity for a function AST node."""
    ccn = 1
    for child in ast.walk(node):
        if isinstance(child, _BRANCH_NODES):
            ccn += 1
        elif isinstance(child, ast.BoolOp):
            ccn += max(0, len(child.values) - 1)
        elif isinstance(child, ast.comprehension):
            ccn += 1 + len(child.ifs)
    return ccn


def _check_python_files() -> list[str]:
    errors: list[str] = []
    for path in sorted(SCRIPTS_DIR.glob("*.py")):
        rel = path.relative_to(ROOT)
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()

        has_shebang = bool(lines and lines[0].startswith("#!"))
        is_exec = bool(os.stat(path).st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))
        if has_shebang and not is_exec:
            errors.append(f"{rel}:1 has shebang '#!' but file is not executable (chmod +x or drop shebang)")

        try:
            tree = ast.parse(text, filename=str(rel))
        except SyntaxError as exc:
            errors.append(f"{rel}:{exc.lineno} syntax error: {exc.msg}")
            continue

        file_nloc = _count_nloc(lines)
        if file_nloc > MAX_FILE_NLOC:
            errors.append(f"{rel} NLOC {file_nloc} exceeds cap {MAX_FILE_NLOC}")

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            end_ln = node.end_lineno or node.lineno
            fn_nloc = _count_nloc(lines[node.lineno - 1 : end_ln])
            fn_ccn = _func_ccn(node)
            if fn_nloc > MAX_FUNC_NLOC:
                errors.append(
                    f"{rel}:{node.lineno} {node.name} NLOC {fn_nloc} exceeds cap {MAX_FUNC_NLOC}"
                )
            if fn_ccn > MAX_FUNC_CCN:
                errors.append(
                    f"{rel}:{node.lineno} {node.name} CCN {fn_ccn} exceeds cap {MAX_FUNC_CCN}"
                )
    return errors


def _check_pure_unit_invariants() -> list[str]:
    errors: list[str] = []
    checks = (
        (display_name("Islamic Republic of Iran", "Member State"), "IRAN"),
        (display_name("Russian Federation", "Member State"), "RUSSIA"),
        (display_name("United States of America", "Member State"), "UNITED STATES"),
        (display_name("Antarctica", "Disputed", is_antarctica=True), "Antarctica"),
        (compact_name("NETHERLANDS"), "NETH."),
    )
    for got, want in checks:
        if got != want:
            errors.append(f"country_names mismatch: got {got!r}, expected {want!r}")

    variants = get_expected_variants("Democratic Republic of Congo", "Member State")
    if "DR CONGO" not in variants or "DEMOCRATIC REPUBLIC OF THE CONGO" not in variants:
        errors.append(f"unexpected DRC variants: {variants!r}")

    # Verify longest-first token consumption prevents 'SUDAN' from falsely matching 'SOUTH SUDAN'.
    audit = audit_expected_texts(
        ["SOUTH SUDAN"],
        {"member_states": [["SOUTH SUDAN"], ["SUDAN"]]},
    )
    if audit["missing_by_category"].get("member_states") != ["SUDAN"]:
        errors.append(f"expected_text token-consumption regression: {audit}")

    return errors


def main() -> None:
    errors = _check_python_files() + _check_pure_unit_invariants()
    if errors:
        for err in errors:
            sys.stderr.write(f"QUALITY GATE FAILURE: {err}\n")
        sys.exit(1)
    py_count = len(list(SCRIPTS_DIR.glob("*.py")))
    print(f"CI quality gate passed ({py_count} Python modules checked: syntax, EXE001, NLOC<={MAX_FUNC_NLOC}, CCN<={MAX_FUNC_CCN}, unit checks)")


if __name__ == "__main__":
    main()
