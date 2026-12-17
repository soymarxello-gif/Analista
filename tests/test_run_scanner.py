from __future__ import annotations

from run_scanner import _ensure_parent_dir


def test_ensure_parent_dir_creates_missing_parent(tmp_path):
    target = tmp_path / "nested" / "institutional.db"

    _ensure_parent_dir(target)

    assert target.parent.is_dir()
