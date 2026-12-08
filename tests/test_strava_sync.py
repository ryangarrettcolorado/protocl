"""scripts/daily_sync.sync_strava — Strava API pull merged into training.csv."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_daily_sync():
    spec = importlib.util.spec_from_file_location(
        "daily_sync_under_test", ROOT / "scripts" / "daily_sync.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ACT = {
    "id": 987654321,
    "name": "Evening ride",
    "sport_type": "Ride",
    "start_date_local": "2026-11-30T17:05:00Z",
    "moving_time": 3600,
    "distance": 32186.9,
    "total_elevation_gain": 300.0,
    "has_heartrate": True,
    "average_heartrate": 140.0,
    "max_heartrate": 170.0,
}


class _Resp:
    def __init__(self, payload):
        self._p = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._p


@pytest.fixture
def ds(tmp_path, monkeypatch):
    mod = _load_daily_sync()
    training = tmp_path / "training.csv"
    cols = pd.read_csv(ROOT / "protocl" / "data" / "samples" / "training.csv",
                       nrows=0).columns
    row = dict.fromkeys(cols)
    row.update({"date": "2026-06-14", "activity_type": "walk", "source": "strava",
                "duration_min": 36.3, "notes": "Walk · strava_id:1"})
    pd.DataFrame([row], columns=cols).to_csv(training, index=False)
    monkeypatch.setattr(mod, "TRAINING_CSV", training)
    monkeypatch.setattr(mod, "STRAVA_RAW_JSON", tmp_path / "_strava_raw.json")
    for k in ("STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET", "STRAVA_REFRESH_TOKEN"):
        monkeypatch.setenv(k, "x")

    import requests
    calls = {"get": []}
    monkeypatch.setattr(requests, "post", lambda *a, **k: _Resp({"access_token": "t"}))

    def fake_get(url, params=None, **k):
        calls["get"].append(params)
        return _Resp([ACT] if params["page"] == 1 else [])
    monkeypatch.setattr(requests, "get", fake_get)
    mod._calls = calls
    return mod


def test_skips_when_unconfigured(monkeypatch):
    mod = _load_daily_sync()
    for k in ("STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET", "STRAVA_REFRESH_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    assert mod.sync_strava() == 0


def test_new_activity_is_merged_once(ds):
    assert ds.sync_strava() == 0
    df = pd.read_csv(ds.TRAINING_CSV)
    assert len(df) == 2
    assert df["notes"].str.contains("strava_id:987654321").sum() == 1

    # Second run sees the same activity and writes nothing new.
    assert ds.sync_strava() == 0
    assert len(pd.read_csv(ds.TRAINING_CSV)) == 2


def test_window_starts_before_newest_strava_row(ds):
    ds.sync_strava()
    after = ds._calls["get"][0]["after"]
    newest = pd.Timestamp("2026-06-14", tz="UTC")
    assert after == int((newest - pd.Timedelta(days=ds.STRAVA_LOOKBACK_DAYS)).timestamp())
