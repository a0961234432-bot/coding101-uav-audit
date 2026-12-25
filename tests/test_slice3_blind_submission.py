"""Slice 3 Gate tests: T-08 blind submission zip export/unzip verification and real pre-commit trigger."""

from __future__ import annotations

import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO_ROOT: Path = Path(__file__).resolve().parent.parent


def _load_exporter_module():
    script_path = REPO_ROOT / "scripts" / "export_blind_submission.py"
    spec = importlib.util.spec_from_file_location("export_blind_submission", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _active_venv_root() -> Path:
    """Locate the active .venv containing both python and ruff without resolving interpreter symlinks."""
    candidate = Path(sys.executable).parent.parent
    if (candidate / "bin" / "ruff").is_file() and (candidate / "bin" / "python").is_file():
        return candidate
    repo_venv = REPO_ROOT / ".venv"
    if (repo_venv / "bin" / "ruff").is_file() and (repo_venv / "bin" / "python").is_file():
        return repo_venv
    raise RuntimeError("Could not locate virtual environment with bin/ruff and bin/python")


def test_t08_blind_submission_export_unzip_anonymity_and_nested_pytest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-08: Export blind bundle + .zip, unzip independently, verify stripped/required files, anonymity, and pytest."""
    monkeypatch.delenv("VORTRA_DATA_DIR", raising=False)

    out_dir = tmp_path / "exported_bundle"
    zip_path = tmp_path / "blind_submission.zip"
    exporter = REPO_ROOT / "scripts" / "export_blind_submission.py"

    export_proc = subprocess.run(
        [sys.executable, str(exporter), "--out", str(out_dir), "--zip", str(zip_path)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert export_proc.returncode == 0, f"Exporter failed:\nSTDOUT:\n{export_proc.stdout}\nSTDERR:\n{export_proc.stderr}"
    assert out_dir.is_dir()
    assert zip_path.is_file() and zip_path.stat().st_size > 0

    # Unzip into a completely independent directory
    unzipped = tmp_path / "unzipped"
    unzipped.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        assert len(names) > 0
        zf.extractall(unzipped)

    # 1. Forbidden files/directories MUST NOT exist anywhere in unzipped bundle
    forbidden_top = (
        ".gemini",
        "AGENTS.md",
        "AGY_IMPLEMENTATION_PLAN.md",
        ".githooks",
        ".git",
        "logs",
        ".venv",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
    )
    for rel in forbidden_top:
        assert not (unzipped / rel).exists(), f"Forbidden path leaked into blind zip: {rel}"

    for entry in unzipped.rglob("*"):
        name = entry.name
        assert name not in {".git", ".githooks", ".gemini", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache"}, (
            f"Forbidden nested path leaked into blind zip: {entry}"
        )
        assert not name.startswith(".env"), f"Forbidden env file leaked: {entry}"
        assert not name.startswith("submission_bundle"), f"Forbidden submission_bundle leaked: {entry}"
        assert not name.endswith(".egg-info"), f"Forbidden egg-info leaked: {entry}"
        assert not name.endswith((".pyc", ".pyo")), f"Forbidden bytecode leaked: {entry}"

    # 2. Required runtime, static UI, data, test, and packaging files MUST exist and be non-empty
    required_files = (
        "src/uav_audit/static/index.html",
        "src/uav_audit/static/styles.css",
        "src/uav_audit/static/app.js",
        "data/sample_uav_baseline.yaml",
        "data/replay_cards.json",
        "pyproject.toml",
        "uv.lock",
        "README.md",
        "scripts/check_anonymity.py",
        "scripts/export_blind_submission.py",
    )
    for rel in required_files:
        target = unzipped / rel
        assert target.is_file(), f"Required file missing from unzipped blind bundle: {rel}"
        assert target.stat().st_size > 0, f"Required file is empty in unzipped blind bundle: {rel}"

    # 3. Run scripts/check_anonymity.py inside the independent unzipped directory
    anon_proc = subprocess.run(
        [sys.executable, str(unzipped / "scripts" / "check_anonymity.py"), str(unzipped)],
        cwd=unzipped,
        capture_output=True,
        text=True,
        check=False,
    )
    assert anon_proc.returncode == 0, f"Unzipped anonymity scan failed:\n{anon_proc.stdout}\n{anon_proc.stderr}"

    # 4. Run pytest -q on Slice 0-2 tests inside the independent unzipped directory
    nested_env = os.environ.copy()
    nested_env["PYTHONPATH"] = str(unzipped / "src")
    nested_env["VORTRA_DATA_DIR"] = ""

    pytest_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-o",
            "addopts=-q",
            "tests/test_slice0_baseline.py",
            "tests/test_slice1_guard_and_agent.py",
            "tests/test_slice2_hitl_and_ui.py",
        ],
        cwd=unzipped,
        env=nested_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert pytest_proc.returncode == 0, (
        f"Nested pytest inside unzipped blind bundle failed:\nSTDOUT:\n{pytest_proc.stdout}\nSTDERR:\n{pytest_proc.stderr}"
    )
    assert "16 passed" in pytest_proc.stdout


def test_t08_exporter_fails_closed_on_anonymity_violation(tmp_path: Path) -> None:
    """Exporter must return non-zero and NOT emit a .zip when anonymity scan detects a violation."""
    exporter_mod = _load_exporter_module()

    dirty_repo = tmp_path / "dirty_repo"
    (dirty_repo / "scripts").mkdir(parents=True)
    (dirty_repo / "src").mkdir(parents=True)
    shutil.copy2(REPO_ROOT / "scripts" / "check_anonymity.py", dirty_repo / "scripts" / "check_anonymity.py")

    # Dynamically assemble synthetic forbidden term so this test file remains anonymous
    forbidden_term = "".join(["pair", "-uav-", "data"])
    (dirty_repo / "src" / "bad.py").write_text(f'LEAK = "{forbidden_term}"\n', encoding="utf-8")
    (dirty_repo / ".env").write_text("SECRET=123\n", encoding="utf-8")

    out_dir = tmp_path / "dirty_out"
    zip_path = tmp_path / "dirty_out.zip"

    rc = exporter_mod.export_bundle(dirty_repo, out_dir, zip_path=zip_path, create_zip=True)
    assert rc != 0
    assert not (out_dir / ".env").exists(), ".env must be stripped even before anonymity check"
    assert not zip_path.exists(), "No .zip archive may be created when anonymity check fails"


def test_linux_precommit_hook_real_trigger_and_executable_mode(tmp_path: Path) -> None:
    """Verify .githooks/pre-commit has 100755 git mode and blocks .env & forbidden terms while allowing clean commits."""
    hook_src = REPO_ROOT / ".githooks" / "pre-commit"
    if not hook_src.is_file():
        pytest.skip("Skipped inside stripped blind submission bundle where .githooks/ is intentionally absent")

    # 1. Verify executable bit & git index mode 100755 in main repo
    assert os.access(hook_src, os.X_OK), ".githooks/pre-commit must be executable"
    if (REPO_ROOT / ".git").exists():
        ls_proc = subprocess.run(
            ["git", "ls-files", "-s", ".githooks/pre-commit"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        assert ls_proc.stdout.startswith("100755 "), f"Expected 100755 mode, got: {ls_proc.stdout!r}"

    # 2. Spin up an isolated git repo with core.hooksPath=.githooks and test real git commit triggers
    iso_repo = tmp_path / "iso_hook_repo"
    (iso_repo / ".githooks").mkdir(parents=True)
    (iso_repo / "scripts").mkdir(parents=True)
    (iso_repo / "src").mkdir(parents=True)
    (iso_repo / "tests").mkdir(parents=True)

    hook_dst = iso_repo / ".githooks" / "pre-commit"
    shutil.copy2(hook_src, hook_dst)
    hook_dst.chmod(hook_dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    shutil.copy2(REPO_ROOT / "scripts" / "check_anonymity.py", iso_repo / "scripts" / "check_anonymity.py")

    # Symlink active .venv so pre-commit uses .venv/bin/ruff and .venv/bin/python cleanly offline
    (iso_repo / ".venv").symlink_to(_active_venv_root(), target_is_directory=True)
    (iso_repo / ".gitignore").write_text(".venv/\n__pycache__/\n", encoding="utf-8")

    def _git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=iso_repo,
            capture_output=True,
            text=True,
            check=False,
        )

    assert _git("init").returncode == 0
    assert _git("config", "user.name", "Blind Verifier").returncode == 0
    assert _git("config", "user.email", "noreply@github.com").returncode == 0
    assert _git("config", "core.hooksPath", ".githooks").returncode == 0

    # Clean commit must PASS
    (iso_repo / "src" / "clean_mod.py").write_text(
        '"""Clean module."""\n\n\ndef add(a: int, b: int) -> int:\n    return a + b\n',
        encoding="utf-8",
    )
    (iso_repo / "tests" / "test_clean.py").write_text(
        '"""Clean test."""\n\n\ndef test_ok() -> None:\n    assert True\n',
        encoding="utf-8",
    )
    assert _git("add", ".gitignore", ".githooks/pre-commit", "scripts/check_anonymity.py", "src/clean_mod.py", "tests/test_clean.py").returncode == 0
    clean_commit = _git("commit", "-m", "feat: clean initial commit")
    assert clean_commit.returncode == 0, f"Clean commit failed:\n{clean_commit.stdout}\n{clean_commit.stderr}"

    # Case A: Staging .env MUST be BLOCKED by pre-commit
    (iso_repo / ".env").write_text("GEMINI_API_KEY=dummy\n", encoding="utf-8")
    assert _git("add", "-f", ".env").returncode == 0
    env_commit = _git("commit", "-m", "chore: forbidden env")
    assert env_commit.returncode != 0, "Committing .env MUST be blocked by .githooks/pre-commit"
    assert "pre-commit BLOCKED" in env_commit.stderr
    assert _git("reset", "HEAD", ".env").returncode == 0
    (iso_repo / ".env").unlink()

    # Case B: Staging a file containing a forbidden blind-review/IP term MUST be BLOCKED by pre-commit
    synthetic_ip_term = "".join(["pair", "-uav-", "data"])
    (iso_repo / "src" / "leaky_mod.py").write_text(
        f'"""Synthetic leak."""\n\nBAD_REF = "{synthetic_ip_term}"\n',
        encoding="utf-8",
    )
    assert _git("add", "src/leaky_mod.py").returncode == 0
    leak_commit = _git("commit", "-m", "chore: forbidden term")
    assert leak_commit.returncode != 0, "Committing forbidden IP term MUST be blocked by .githooks/pre-commit"
    assert "[FAIL]" in leak_commit.stderr
    assert _git("reset", "HEAD", "src/leaky_mod.py").returncode == 0
    (iso_repo / "src" / "leaky_mod.py").unlink()

    # Case C: Follow-up clean Python file commits cleanly (exit 0)
    (iso_repo / "src" / "clean_mod.py").write_text(
        '"""Clean module updated."""\n\n\ndef add(a: int, b: int) -> int:\n    return a + b\n',
        encoding="utf-8",
    )
    assert _git("add", "src/clean_mod.py").returncode == 0
    followup_commit = _git("commit", "-m", "chore: clean followup")
    assert followup_commit.returncode == 0, f"Clean followup commit failed:\n{followup_commit.stdout}\n{followup_commit.stderr}"
