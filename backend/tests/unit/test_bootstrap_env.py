"""scripts/bootstrap_env.py writes secrets only the owner can read."""

from __future__ import annotations

import importlib.util
import os
import stat
import sys
from pathlib import Path
from types import ModuleType

import pytest

from app.config import REPO_ROOT

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")


def _script(env_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "bootstrap_env", REPO_ROOT / "scripts" / "bootstrap_env.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ENV_PATH", env_path)
    return module


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_a_new_env_file_is_owner_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / ".env"
    previous = os.umask(0)  # even a permissive umask must not expose the secrets
    try:
        assert _script(env, monkeypatch).main() == 0
    finally:
        os.umask(previous)
    assert _mode(env) == 0o600
    assert "MIRA_SESSION_SECRET=" in env.read_text(encoding="utf-8")


def test_an_existing_env_file_is_tightened_and_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = tmp_path / ".env"
    env.write_text("OPENROUTER_API_KEY=mine\nMIRA_SESSION_SECRET=keep-me", encoding="utf-8")
    env.chmod(0o644)
    assert _script(env, monkeypatch).main() == 0
    text = env.read_text(encoding="utf-8")
    assert _mode(env) == 0o600
    assert "OPENROUTER_API_KEY=mine\n" in text
    assert text.count("MIRA_SESSION_SECRET=") == 1  # never overwritten
    assert "MIRA_INTERNAL_TOKEN=" in text
