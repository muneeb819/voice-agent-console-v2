"""Clone worker (clone_service/app.py) in FAKE mode: auth, missing voice, too-long text."""
import importlib
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(scope="module")
def clone_client(tmp_path_factory):
    data = tmp_path_factory.mktemp("clone-data")
    vid = "a" * 32
    voice_dir = data / "voices" / vid
    voice_dir.mkdir(parents=True)
    (voice_dir / "reference.wav").write_bytes(b"RIFFfake")
    os.environ["CLONE_TOKEN"] = "test-clone-token"
    os.environ["CLONE_FAKE"] = "1"
    os.environ["CLONE_DATA_DIR"] = str(data)
    import clone_service.app as clone_app

    importlib.reload(clone_app)
    with TestClient(clone_app.app) as c:
        yield c, vid


def test_clone_requires_token(clone_client):
    c, vid = clone_client
    assert c.post("/synthesize", json={"voice_id": vid, "text": "hello"}).status_code == 401
    assert c.post("/synthesize", json={"voice_id": vid, "text": "hello"},
                  headers={"X-Clone-Token": "wrong"}).status_code == 401


def test_clone_fake_synthesis_and_guards(clone_client):
    c, vid = clone_client
    h = {"X-Clone-Token": "test-clone-token"}
    r = c.post("/synthesize", json={"voice_id": vid, "text": "hello there"}, headers=h)
    assert r.status_code == 200 and r.content[:4] == b"RIFF"
    # Unknown voice (deleted / never consented) is 404, not a synthesis attempt.
    assert c.post("/synthesize", json={"voice_id": "b" * 32, "text": "hi"}, headers=h).status_code == 404
    # Over-long text and malformed voice ids are rejected by validation/limits.
    assert c.post("/synthesize", json={"voice_id": vid, "text": "x" * 2001}, headers=h).status_code == 413
    assert c.post("/synthesize", json={"voice_id": "../etc", "text": "hi"}, headers=h).status_code == 422
