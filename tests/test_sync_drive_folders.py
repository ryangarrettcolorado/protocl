"""sync_drive._list_pending — finds Health Auto Export files in a subfolder.

Health Auto Export writes into a subfolder ("Health Auto Export/Protocol"),
so the configured folder is often the parent. Before, the sync listed only
direct children and reported 0 files every run.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "protocl"))

from modules import sync_drive  # noqa: E402

FOLDER = "application/vnd.google-apps.folder"


class _Req:
    def __init__(self, fn):
        self._fn = fn

    def execute(self):
        return self._fn()


class FakeDrive:
    """Tiny in-memory Drive: {id: {name, mimeType, parent, modifiedTime}}."""

    def __init__(self, items):
        self.items = items

    def files(self):
        return self

    def get(self, fileId, fields=None):
        def run():
            if fileId not in self.items:
                raise RuntimeError("<HttpError 404 ... File not found>")
            return {"id": fileId, **self.items[fileId]}
        return _Req(run)

    def list(self, q, fields=None, pageSize=None, pageToken=None):
        parent = re.search(r"'([^']+)' in parents", q).group(1)
        want_folder = FOLDER in q

        def run():
            out = []
            for i, it in self.items.items():
                if it.get("parent") != parent:
                    continue
                is_folder = it["mimeType"] == FOLDER
                if want_folder == is_folder:
                    out.append({"id": i, **it})
            return {"files": out}
        return _Req(run)


def _drive():
    return FakeDrive({
        "root": {"name": "Health Auto Export", "mimeType": FOLDER},
        "proto": {"name": "Protocol", "mimeType": FOLDER, "parent": "root"},
        "done": {"name": "_processed", "mimeType": FOLDER, "parent": "root"},
        "a": {"name": "HealthAutoExport-2026-12-08.json", "mimeType": "application/json",
              "parent": "proto", "modifiedTime": "2026-12-08T20:51:00Z"},
        "b": {"name": "HealthAutoExport-2026-12-07.json", "mimeType": "application/json",
              "parent": "proto", "modifiedTime": "2026-12-07T15:58:00Z"},
        "old": {"name": "Health Export-2026-12-01.json", "mimeType": "application/json",
                "parent": "done", "modifiedTime": "2026-12-05T22:28:00Z"},
    })


def test_parent_folder_finds_files_in_subfolder_oldest_first():
    names = [f["name"] for f in sync_drive._list_pending(_drive(), "root")]
    assert names == ["HealthAutoExport-2026-12-07.json", "HealthAutoExport-2026-12-08.json"]


def test_archive_and_underscore_folders_are_skipped():
    d = _drive()
    d.items["done"]["name"] = "Archive"  # no underscore: skipped by archive id
    names = [f["name"] for f in sync_drive._list_pending(d, "root", archive_id="done")]
    assert "Health Export-2026-12-01.json" not in names


def test_direct_folder_still_works():
    assert len(sync_drive._list_pending(_drive(), "proto")) == 2


def test_unreachable_folder_is_an_error(monkeypatch):
    monkeypatch.setenv(sync_drive.FOLDER_ENV, "1xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx")
    monkeypatch.setattr(sync_drive, "_drive_service", lambda: _drive())
    report = sync_drive.sync_health_auto_export(data_dir="unused", dry_run=True)
    assert report.files_seen == 0
    assert any("can't open" in e for e in report.errors)
