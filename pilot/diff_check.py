#!/usr/bin/env python3
"""CHG-0821: the Train's whitespace check, in CI, before the Train.

The Train merges main into the PR and runs `git diff --cached --check main`
(pilot/sandbox_train_merge.py): any whitespace error the PR introduces,
including CRLF line endings (a CR at the end of a line is trailing
whitespace for git), stops the merge. CI did not run that check, so #1120
was green in CI and rejected by the Train. This runs the same check over the
changes the branch introduces against main, and names CRLF explicitly.

Exit 0 and DIFF_CHECK_PASS when clean; exit 1 with one line per finding.
"""
from __future__ import annotations

import argparse
import subprocess
import sys


def git(root: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", root, *args], capture_output=True)


def crlf_files(root: str, base: str, head: str) -> dict[str, int]:
    """Text files whose added lines end in CR, with how many such lines."""
    diff = git(root, "diff", "--no-color", "--no-ext-diff", "-U0", base, head)
    if diff.returncode:
        raise RuntimeError("DIFF_CHECK_GIT_FAILED " + diff.stderr.decode(errors="replace")[-300:])
    found: dict[str, int] = {}
    current = None
    for line in diff.stdout.split(b"\n"):
        if line.startswith(b"+++ "):
            name = line[4:].decode("utf-8", errors="replace")
            current = name[2:] if name.startswith("b/") else None
        elif current and line.startswith(b"+") and line.endswith(b"\r"):
            found[current] = found.get(current, 0) + 1
    return found


def check(root: str, base_ref: str, head: str = "HEAD") -> list[str]:
    merge_base = git(root, "merge-base", base_ref, head)
    if merge_base.returncode:
        return ["DIFF_CHECK_BASE_UNAVAILABLE:" + base_ref]
    base = merge_base.stdout.decode().strip()
    findings = [f"CI_FIN_DE_LINEA_CRLF:{name}:{count}"
                for name, count in sorted(crlf_files(root, base, head).items())]
    result = git(root, "diff", "--check", base, head)
    if result.returncode:
        # git diff --check writes its diagnostics to stdout.
        output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
        findings += ["CI_ESPACIOS_GIT_DIFF_CHECK:" + line.strip()
                     for line in output.splitlines()
                     if line.strip() and not line.startswith(("+", "-"))]
        if not any(f.startswith("CI_ESPACIOS_GIT_DIFF_CHECK:") for f in findings):
            findings.append("CI_ESPACIOS_GIT_DIFF_CHECK:exit=" + str(result.returncode))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="origin/main",
                        help="main as the Train sees it (default: origin/main)")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    findings = check(args.root, args.base, args.head)
    for item in findings:
        print(item)
    if findings:
        print("DIFF_CHECK_FAIL: el Train rechazaría este cambio. Normalizar a LF "
              "y quitar espacios finales (git diff --check).", file=sys.stderr)
        return 1
    print("DIFF_CHECK_PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
