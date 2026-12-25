"""Export a clean blind-review submission bundle stripped of internal dev tooling."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

STRIP_TOP_LEVEL: frozenset[str] = frozenset(
    {
        ".git",
        ".githooks",
        ".gemini",
        ".venv",
        ".pytest_cache",
        ".ruff_cache",
        "__pycache__",
        "AGENTS.md",
        "AGY_IMPLEMENTATION_PLAN.md",
        "logs",
        "dist",
        "build",
        "submission_bundle",
        ".env",
    }
)


def _ignore_filter(src_root: Path):
    def _ignore(dirpath: str, names: list[str]) -> set[str]:
        current = Path(dirpath)
        ignored: set[str] = set()
        for name in names:
            if (
                name in {"__pycache__", ".pytest_cache", ".ruff_cache", ".DS_Store"}
                or name.startswith(".env")
                or (current == src_root and name in STRIP_TOP_LEVEL)
            ):
                ignored.add(name)
        return ignored

    return _ignore


def export_bundle(repo_root: Path, out_dir: Path) -> int:
    if out_dir.exists():
        shutil.rmtree(out_dir)

    shutil.copytree(repo_root, out_dir, ignore=_ignore_filter(repo_root))

    checker = repo_root / "scripts" / "check_anonymity.py"
    proc = subprocess.run(
        [sys.executable, str(checker), str(out_dir)],
        check=False,
    )
    if proc.returncode != 0:
        print("[FAIL] Exported blind submission bundle failed anonymity check.", file=sys.stderr)
        return proc.returncode

    print(f"[OK] Blind submission bundle exported cleanly to: {out_dir}")
    return 0


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Export clean blind-review submission bundle.")
    parser.add_argument(
        "--out",
        type=Path,
        default=repo_root / "submission_bundle",
        help="Output directory for the clean submission bundle",
    )
    args = parser.parse_args(argv)
    return export_bundle(repo_root, args.out.resolve())


if __name__ == "__main__":
    raise SystemExit(main())
