"""Unit tests for db/migrate.py discovery rules (DB integration is covered in CI)."""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("mmavie_migrate", ROOT / "db" / "migrate.py")
migrate = importlib.util.module_from_spec(spec)
sys.modules["mmavie_migrate"] = migrate
spec.loader.exec_module(migrate)


def _write(tmp_path: Path, *names: str) -> None:
    for name in names:
        (tmp_path / name).write_text("-- test migration\nSELECT 1;\n")


def test_discover_returns_contiguous_migrations_in_order(tmp_path, monkeypatch):
    _write(tmp_path, "0001_init.sql", "0002_users.sql", "README.md", "notes.txt")
    monkeypatch.setattr(migrate, "MIGRATIONS", tmp_path)
    found = migrate.discover()
    assert [v for v, _ in found] == [1, 2]
    assert [p.name for _, p in found] == ["0001_init.sql", "0002_users.sql"]


@pytest.mark.parametrize("names", [
    ("0002_users.sql",),                     # must start at 0001
    ("0001_init.sql", "0003_third.sql"),     # gap
    ("0001_init.sql", "0001_dup.sql"),       # duplicate version
])
def test_discover_rejects_non_contiguous(tmp_path, monkeypatch, names):
    _write(tmp_path, *names)
    monkeypatch.setattr(migrate, "MIGRATIONS", tmp_path)
    with pytest.raises(SystemExit, match="contiguous"):
        migrate.discover()
