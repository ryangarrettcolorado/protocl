"""Keep the owner's real data in a private GitHub repo, not the public one.

The public ``protocl`` repo holds code and demo data only. The owner's real
files (bloodwork, wearables, protocol, …) live at the top level of a private
repo. This module is the bridge:

* :func:`hydrate` downloads those files into ``data/owner/`` when the app
  process starts, and again every ``PULL_INTERVAL_S`` so data committed by the
  Daily Sync workflow shows up without a reboot.
* :func:`push_changes` uploads any file the app changed back to the private
  repo, so in-app imports survive Streamlit restarts.

Configuration (Streamlit secrets or env vars)::

    PROTOCL_DATA_REPO   = "owner/protocl-data"
    PROTOCL_DATA_TOKEN  = "github_pat_..."   # fine-grained, Contents: read & write
    PROTOCL_DATA_BRANCH = "main"             # optional

With no configuration the app runs in demo mode: ``data/owner/`` is seeded
from ``data/samples/`` and nothing is ever uploaded.

Safety rules:
* Nothing is pushed unless a pull from the private repo has succeeded in this
  process, so demo data can never overwrite real data.
* A file the app changed locally and has not pushed yet is never overwritten
  by a pull.
"""
from __future__ import annotations

import base64
import hashlib
import io
import logging
import os
import shutil
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

import requests

log = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
OWNER_DIR = DATA_DIR / "owner"
SAMPLES_DIR = DATA_DIR / "samples"

PULL_INTERVAL_S = 15 * 60
DATA_SUFFIXES = (".csv", ".json")
API = "https://api.github.com"
TIMEOUT_S = 30

_lock = threading.Lock()
_state: dict[str, Any] = {
    "pulled_ok": False,     # a pull has succeeded in this process
    "last_pull": 0.0,       # time.time() of the last pull attempt
    "snapshot": {},         # file name -> sha256 of the content in the repo
    "mode": "unknown",      # "private" | "demo" | "error"
    "detail": "",
}


# ── config ──────────────────────────────────────────────────────────────────
def _secret(key: str) -> str | None:
    try:
        import streamlit as st
        if key in st.secrets:
            return str(st.secrets[key])
    except Exception:
        pass
    return os.environ.get(key) or None


def get_config() -> dict[str, str | None]:
    return {
        "repo": _secret("PROTOCL_DATA_REPO"),
        "token": _secret("PROTOCL_DATA_TOKEN"),
        "branch": _secret("PROTOCL_DATA_BRANCH") or "main",
    }


def is_configured() -> bool:
    cfg = get_config()
    return bool(cfg["repo"] and cfg["token"])


def status() -> dict[str, Any]:
    """Current mode for display: private / demo / error, plus a detail line."""
    return {"mode": _state["mode"], "detail": _state["detail"],
            "last_pull": _state["last_pull"]}


# ── helpers ─────────────────────────────────────────────────────────────────
def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _local_files() -> dict[str, Path]:
    if not OWNER_DIR.exists():
        return {}
    return {p.name: p for p in OWNER_DIR.iterdir()
            if p.is_file() and p.suffix.lower() in DATA_SUFFIXES}


def _seed_demo() -> None:
    """Copy sample data into an empty owner dir (public demo deployments)."""
    OWNER_DIR.mkdir(parents=True, exist_ok=True)
    if _local_files():
        return
    if SAMPLES_DIR.exists():
        for src in SAMPLES_DIR.iterdir():
            if src.is_file() and src.suffix.lower() in DATA_SUFFIXES:
                shutil.copy2(src, OWNER_DIR / src.name)


def _download_repo_files(cfg: dict) -> dict[str, bytes]:
    """Top-level data files of the private repo, as {name: bytes}."""
    url = f"{API}/repos/{cfg['repo']}/zipball/{cfg['branch']}"
    resp = requests.get(url, headers=_headers(cfg["token"]), timeout=TIMEOUT_S)
    resp.raise_for_status()
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            parts = info.filename.split("/", 1)  # "<owner>-<repo>-<sha>/<path>"
            if len(parts) != 2 or "/" in parts[1]:
                continue  # only top-level files; skips _scripts/ etc.
            name = parts[1]
            if Path(name).suffix.lower() in DATA_SUFFIXES:
                files[name] = zf.read(info)
    return files


# ── public API ──────────────────────────────────────────────────────────────
def hydrate(force: bool = False) -> dict[str, Any]:
    """Make sure ``data/owner/`` holds the owner's data. Cheap to call per run.

    Returns :func:`status`. Never raises.
    """
    with _lock:
        if not is_configured():
            _seed_demo()
            _state.update(mode="demo",
                          detail="No private data repo configured; showing demo data.")
            return status()

        now = time.time()
        if not force and _state["last_pull"] and now - _state["last_pull"] < PULL_INTERVAL_S:
            return status()
        _state["last_pull"] = now

        cfg = get_config()
        try:
            remote = _download_repo_files(cfg)
        except Exception as e:  # noqa: BLE001
            log.warning("private data pull failed: %s", e)
            if not _state["pulled_ok"]:
                _state.update(mode="error",
                              detail=f"Could not load data from {cfg['repo']}: {e}")
            return status()

        OWNER_DIR.mkdir(parents=True, exist_ok=True)
        local = _local_files()
        changed = False
        for name, data in remote.items():
            remote_sha = _sha(data)
            path = OWNER_DIR / name
            if path.exists():
                local_sha = _sha(path.read_bytes())
                if local_sha == remote_sha:
                    _state["snapshot"][name] = remote_sha
                    continue
                pending = (_state["pulled_ok"]
                           and _state["snapshot"].get(name) != local_sha)
                if pending:
                    continue  # app edited it and hasn't pushed yet; keep local
            path.write_bytes(data)
            _state["snapshot"][name] = remote_sha
            changed = True

        if not _state["pulled_ok"]:
            # First pull: drop anything left over from demo seeding or a
            # previous checkout that the private repo doesn't have.
            for name, path in local.items():
                if name not in remote:
                    path.unlink(missing_ok=True)
                    changed = True

        _state.update(pulled_ok=True, mode="private",
                      detail=f"Loaded {len(remote)} files from {cfg['repo']}.")

    if changed:
        try:
            import streamlit as st
            st.cache_data.clear()
        except Exception:
            pass
    return status()


def _put_file(cfg: dict, name: str, data: bytes) -> None:
    url = f"{API}/repos/{cfg['repo']}/contents/{name}"
    headers = _headers(cfg["token"])
    sha = None
    r = requests.get(url, headers=headers, params={"ref": cfg["branch"]},
                     timeout=TIMEOUT_S)
    if r.status_code == 200:
        sha = r.json().get("sha")
    elif r.status_code != 404:
        r.raise_for_status()
    body = {
        "message": f"chore(data): update {name} from app",
        "content": base64.b64encode(data).decode("ascii"),
        "branch": cfg["branch"],
    }
    if sha:
        body["sha"] = sha
    requests.put(url, headers=headers, json=body,
                 timeout=TIMEOUT_S).raise_for_status()


def push_changes() -> list[str]:
    """Upload owner files the app changed since the last pull/push.

    Returns the names pushed. Never raises.
    """
    if not is_configured() or not _state["pulled_ok"]:
        return []
    pushed: list[str] = []
    with _lock:
        cfg = get_config()
        for name, path in _local_files().items():
            try:
                data = path.read_bytes()
            except OSError:
                continue
            digest = _sha(data)
            if _state["snapshot"].get(name) == digest:
                continue
            try:
                _put_file(cfg, name, data)
            except Exception as e:  # noqa: BLE001
                log.warning("push of %s failed: %s", name, e)
                continue
            _state["snapshot"][name] = digest
            pushed.append(name)
    return pushed
