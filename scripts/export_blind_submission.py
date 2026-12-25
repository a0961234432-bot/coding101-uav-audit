"""Export a clean blind-review submission bundle (directory + .zip) stripped of internal dev tooling."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import zipfile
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
        "node_modules",
        "submission_bundle",
        ".env",
    }
)

STRIP_ANY_DEPTH_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".githooks",
        ".gemini",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".DS_Store",
        "node_modules",
    }
)


def _ignore_filter(
    src_root: Path,
    *,
    excluded_top_names: frozenset[str] = frozenset(),
):
    resolved_root = src_root.resolve()

    def _ignore(dirpath: str, names: list[str]) -> set[str]:
        current = Path(dirpath).resolve()
        is_root = current == resolved_root
        ignored: set[str] = set()
        for name in names:
            if (
                name in STRIP_ANY_DEPTH_NAMES
                or name.startswith(".env")
                or name.startswith("submission_bundle")
                or name.endswith(".egg-info")
                or name.endswith(".pyc")
                or name.endswith(".pyo")
                or (is_root and (name in STRIP_TOP_LEVEL or name in excluded_top_names))
            ):
                ignored.add(name)
        return ignored

    return _ignore


def create_submission_zip(bundle_dir: Path, zip_path: Path) -> Path:
    """Pack a verified blind submission directory into a deterministic .zip archive."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()

    files = sorted(
        (p for p in bundle_dir.rglob("*") if p.is_file()),
        key=lambda p: p.relative_to(bundle_dir).as_posix(),
    )
    with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fpath in files:
            arcname = fpath.relative_to(bundle_dir).as_posix()
            zf.write(fpath, arcname=arcname)
    return zip_path


def export_bundle(
    repo_root: Path,
    out_dir: Path,
    *,
    zip_path: Path | None = None,
    create_zip: bool = True,
) -> int:
    """Export clean blind-review bundle directory, verify anonymity, and write .zip archive."""
    resolved_root = repo_root.resolve()
    resolved_out = out_dir.resolve()
    resolved_zip: Path | None = None
    if create_zip:
        resolved_zip = (
            zip_path.resolve() if zip_path is not None else Path(f"{resolved_out}.zip")
        )

    if resolved_out.exists():
        shutil.rmtree(resolved_out)
    if resolved_zip is not None and resolved_zip.exists():
        resolved_zip.unlink()

    excluded_top: set[str] = set()
    if resolved_out.parent == resolved_root:
        excluded_top.add(resolved_out.name)
    if resolved_zip is not None and resolved_zip.parent == resolved_root:
        excluded_top.add(resolved_zip.name)

    shutil.copytree(
        resolved_root,
        resolved_out,
        ignore=_ignore_filter(resolved_root, excluded_top_names=frozenset(excluded_top)),
        symlinks=False,
    )

    checker = resolved_root / "scripts" / "check_anonymity.py"
    proc = subprocess.run(
        [sys.executable, str(checker), str(resolved_out)],
        check=False,
    )
    if proc.returncode != 0:
        print(
            "[FAIL] Exported blind submission bundle failed anonymity check.",
            file=sys.stderr,
        )
        return proc.returncode

    if resolved_zip is not None:
        create_submission_zip(resolved_out, resolved_zip)
        print(f"[OK] Blind submission zip created: {resolved_zip}")

    print(f"[OK] Blind submission bundle exported cleanly to: {resolved_out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Export clean blind-review submission bundle (directory + .zip archive)."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=repo_root / "submission_bundle",
        help="Output directory for the clean submission bundle",
    )
    parser.add_argument(
        "--zip",
        dest="zip_path",
        type=Path,
        default=None,
        help="Output .zip archive path (default: <out>.zip)",
    )
    parser.add_argument(
        "--no-zip",
        action="store_true",
        help="Skip creating the .zip archive and export only the directory",
    )
    args = parser.parse_args(argv)
    return export_bundle(
        repo_root,
        args.out.resolve(),
        zip_path=args.zip_path.resolve() if args.zip_path is not None else None,
        create_zip=not args.no_zip,
    )


if __name__ == "__main__":
    raise SystemExit(main())
