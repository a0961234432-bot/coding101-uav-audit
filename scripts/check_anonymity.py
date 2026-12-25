"""Blind-review anonymity, IP isolation, and compliance scanner."""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        "node_modules",
        "logs",
        "dist",
        "build",
        "submission_bundle",
        ".gemini",
    }
)

SKIP_SUFFIXES: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".ico",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".whl",
        ".pyc",
        ".pyo",
        ".lock",
    }
)


def _join(*parts: str) -> str:
    return "".join(parts)


def _build_rules() -> list[tuple[str, re.Pattern[str]]]:
    ip_terms = [
        _join("pair", "-uav-", "data"),
        _join("P", "-", "Air"),
    ]
    ip_word_terms = [
        _join("a", "4"),
        _join("a", "1", "b"),
    ]
    prc_tools = [
        _join("Deep", "Seek"),
        _join("Qw", "en"),
        _join("Ern", "ie"),
        _join("Ki", "mi"),
        _join("Dou", "bao"),
        _join("Cap", "Cut"),
        _join("Jian", "Ying"),
        _join("\u526a", "\u6620"),
        _join("\u8c46", "\u5305"),
        _join("\u901a", "\u7fa9"),
        _join("\u6587", "\u5fc3"),
        _join("\u8a0a", "\u98db"),
    ]

    rules: list[tuple[str, re.Pattern[str]]] = [
        ("ip_term", re.compile("|".join(re.escape(t) for t in ip_terms), re.IGNORECASE)),
        (
            "ip_codename",
            re.compile(r"\b(?:" + "|".join(re.escape(t) for t in ip_word_terms) + r")\b", re.IGNORECASE),
        ),
        ("prc_tool", re.compile("|".join(re.escape(t) for t in prc_tools), re.IGNORECASE)),
        (
            "blind_school_or_advisor",
            re.compile(
                r"(?:\u570b\u7acb[\u4e00-\u9fff]{1,8}\u5927\u5b78|\u79c1\u7acb[\u4e00-\u9fff]{1,8}\u5927\u5b78|\u79d1\u6280\u5927\u5b78|\u6307\u5c0e\u6559\u6388|\u5b78\u865f)"
            ),
        ),
        ("hardcoded_home_path", re.compile(r"(?:/home/[A-Za-z0-9_.-]+/|/Users/[A-Za-z0-9_.-]+/|C:\\\\Users\\\\)")),
        ("api_key_literal", re.compile(r"AIzaSy[0-9A-Za-z_-]{10,}")),
        ("tw_mobile_phone", re.compile(r"\b09\d{2}-?\d{3}-?\d{3}\b")),
        (
            "email_address",
            re.compile(r"\b(?!noreply@github\.com\b)[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        ),
    ]

    extra_raw = os.environ.get("ANONYMITY_EXTRA_TERMS", "").strip()
    if extra_raw:
        extras = [t.strip() for t in re.split(r"[,;\n]+", extra_raw) if t.strip()]
        if extras:
            rules.append(
                ("extra_term", re.compile("|".join(re.escape(t) for t in extras), re.IGNORECASE))
            )

    return rules


def scan_directory(root: Path) -> list[str]:
    rules = _build_rules()
    findings: list[str] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            if fpath.suffix.lower() in SKIP_SUFFIXES:
                continue
            try:
                content = fpath.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue

            rel = fpath.relative_to(root).as_posix()
            for lineno, line in enumerate(content.splitlines(), start=1):
                for rule_name, pattern in rules:
                    match = pattern.search(line)
                    if match:
                        findings.append(f"{rel}:{lineno}: [{rule_name}] matched '{match.group(0)}'")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan repository or export bundle for blind-review violations.")
    parser.add_argument(
        "target",
        nargs="?",
        default=str(Path(__file__).resolve().parent.parent),
        help="Target directory to scan (default: repository root)",
    )
    args = parser.parse_args(argv)
    target = Path(args.target).resolve()
    if not target.is_dir():
        print(f"[ERROR] Target directory does not exist: {target}", file=sys.stderr)
        return 2

    findings = scan_directory(target)
    if findings:
        print(f"[FAIL] Found {len(findings)} anonymity/compliance violation(s):", file=sys.stderr)
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        return 1

    print(f"[OK] Anonymity & compliance scan passed: {target.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
