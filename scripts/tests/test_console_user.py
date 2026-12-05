import importlib.util
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "create_console_user", Path(__file__).resolve().parents[1] / "create_console_user.py"
)
cu = importlib.util.module_from_spec(spec)
sys.modules["create_console_user"] = cu
spec.loader.exec_module(cu)


def test_scrypt_hash_matches_v1_and_console_format():
    h = cu.hash_password("a-very-long-passphrase")
    assert h.startswith("scrypt$")
    _, salt, digest = h.split("$")
    assert len(salt) == 32 and len(digest) == 128
    assert cu.verify_password("a-very-long-passphrase", h)
    assert not cu.verify_password("another-long-passphrase", h)
    assert not cu.verify_password("a-very-long-passphrase", "bogus")


def test_password_length_enforced():
    with pytest.raises(ValueError):
        cu.hash_password("too-short")


def test_parse_modes():
    assert cu.parse_modes("v2") == ["v2"]
    assert cu.parse_modes("v2,v1,v2") == ["v1", "v2"]
    with pytest.raises(ValueError):
        cu.parse_modes("v3")
    with pytest.raises(ValueError):
        cu.parse_modes(" ")
