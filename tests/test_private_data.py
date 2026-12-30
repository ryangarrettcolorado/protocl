"""Tests for modules/private_data.py — loading owner data from a private repo."""
from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "protocl"))

from modules import private_data as pd_mod  # noqa: E402


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(f"owner-protocl-data-abc123/{name}", data)
    return buf.getvalue()


class _Resp:
    def __init__(self, content=b"", status=200, payload=None):
        self.content = content
        self.status_code = status
        self._payload = payload or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


@pytest.fixture
def env(tmp_path, monkeypatch):
    owner = tmp_path / "owner"
    samples = tmp_path / "samples"
    samples.mkdir()
    (samples / "bloodwork.csv").write_text("demo\n")
    monkeypatch.setattr(pd_mod, "OWNER_DIR", owner)
    monkeypatch.setattr(pd_mod, "SAMPLES_DIR", samples)
    monkeypatch.setattr(pd_mod, "_state", {
        "pulled_ok": False, "last_pull": 0.0, "snapshot": {},
        "mode": "unknown", "detail": "",
    })
    for k in ("PROTOCL_DATA_REPO", "PROTOCL_DATA_TOKEN", "PROTOCL_DATA_BRANCH"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(pd_mod, "_secret", lambda k: __import__("os").environ.get(k))
    return owner


def _configure(monkeypatch):
    monkeypatch.setenv("PROTOCL_DATA_REPO", "owner/protocl-data")
    monkeypatch.setenv("PROTOCL_DATA_TOKEN", "test-token")


def test_demo_mode_seeds_samples_and_never_pushes(env, monkeypatch):
    calls = []
    monkeypatch.setattr(pd_mod.requests, "put", lambda *a, **k: calls.append(a))
    st = pd_mod.hydrate()
    assert st["mode"] == "demo"
    assert (env / "bloodwork.csv").read_text() == "demo\n"
    (env / "bloodwork.csv").write_text("changed\n")
    assert pd_mod.push_changes() == []
    assert calls == []


def test_pull_replaces_demo_files_and_skips_subfolders(env, monkeypatch):
    env.mkdir()
    (env / "bloodwork.csv").write_text("demo\n")
    (env / "stale.csv").write_text("old\n")
    _configure(monkeypatch)
    z = _zip({"bloodwork.csv": b"real\n", "wearables.csv": b"w\n",
              "_scripts/migrate.py": b"secret", "README.md": b"x"})
    monkeypatch.setattr(pd_mod.requests, "get", lambda *a, **k: _Resp(z))
    st = pd_mod.hydrate()
    assert st["mode"] == "private"
    assert (env / "bloodwork.csv").read_text() == "real\n"
    assert (env / "wearables.csv").read_text() == "w\n"
    assert not (env / "stale.csv").exists()
    assert not (env / "_scripts").exists()
    assert not (env / "README.md").exists()


def test_failed_pull_blocks_push(env, monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(pd_mod.requests, "get", lambda *a, **k: _Resp(status=401))
    puts = []
    monkeypatch.setattr(pd_mod.requests, "put", lambda *a, **k: puts.append(a))
    st = pd_mod.hydrate()
    assert st["mode"] == "error"
    env.mkdir(exist_ok=True)
    (env / "bloodwork.csv").write_text("demo\n")
    assert pd_mod.push_changes() == []
    assert puts == []


def test_push_uploads_only_changed_files(env, monkeypatch):
    _configure(monkeypatch)
    z = _zip({"bloodwork.csv": b"real\n", "wearables.csv": b"w\n"})
    gets = {"n": 0}

    def fake_get(url, **k):
        if "zipball" in url:
            return _Resp(z)
        gets["n"] += 1
        return _Resp(status=200, payload={"sha": "abc"})

    puts = []
    monkeypatch.setattr(pd_mod.requests, "get", fake_get)
    monkeypatch.setattr(pd_mod.requests, "put",
                        lambda url, **k: puts.append((url, k["json"])) or _Resp())
    pd_mod.hydrate()
    assert pd_mod.push_changes() == []

    (env / "bloodwork.csv").write_text("real\nnew row\n")
    assert pd_mod.push_changes() == ["bloodwork.csv"]
    assert puts[0][0].endswith("/contents/bloodwork.csv")
    assert puts[0][1]["sha"] == "abc"
    assert pd_mod.push_changes() == []  # nothing new


def test_repull_keeps_unpushed_local_edit(env, monkeypatch):
    _configure(monkeypatch)
    z1 = _zip({"bloodwork.csv": b"v1\n"})
    z2 = _zip({"bloodwork.csv": b"v2-from-sync\n"})
    seq = iter([z1, z2])
    monkeypatch.setattr(pd_mod.requests, "get", lambda *a, **k: _Resp(next(seq)))
    pd_mod.hydrate()
    (env / "bloodwork.csv").write_text("local edit\n")
    pd_mod.hydrate(force=True)
    assert (env / "bloodwork.csv").read_text() == "local edit\n"
