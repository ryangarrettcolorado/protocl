"""Scheduled sync entry point for GitHub Actions.

Runs every 6 hours (see ``.github/workflows/sync.yml``). Each sync task
is self-contained — failure in one does not block the others.

Tasks currently wired up:
1. **healthkit_json** — pull new Health Auto Export JSON files from
   Google Drive and merge into ``protocl/data/ryan/`` CSVs.
2. **strava** — refresh an OAuth token, pull recent activities from the
   Strava API, and merge them into ``protocl/data/ryan/training.csv`` via
   ``protocl/scripts/load_strava.py`` (dedupes by strava_id). Needs the
   STRAVA_CLIENT_ID / STRAVA_CLIENT_SECRET / STRAVA_REFRESH_TOKEN secrets;
   a no-op when they are unset.

Exit code is the count of tasks that errored. ``0`` is success.

Also writes a status JSON to ``protocl/data/ryan/healthkit_sync_status.json``
so the running Streamlit app can show the truthful pipeline state to the
user — "service account not configured" vs "connected, 0 files" vs
"connected, last sync 3h ago, 124 rows added" — instead of guessing from
file-system mtimes.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# Ensure ``protocl`` is importable when run from repo root
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s  %(name)s  %(message)s",
)
log = logging.getLogger("daily_sync")

STATUS_PATH = REPO_ROOT / "protocl" / "data" / "ryan" / "healthkit_sync_status.json"


def _write_status(
    *,
    state: str,
    detail: str,
    files_seen: int = 0,
    files_processed: int = 0,
    rows_added: int = 0,
    rows_wearables: int = 0,
    rows_cgm: int = 0,
    rows_inbody: int = 0,
    errors: list[str] | None = None,
) -> None:
    """Persist the latest sync result so the app can read & display it.

    ``state`` is one of: ``not_configured``, ``connected_no_data``,
    ``connected_with_data``, ``error``. The app's HealthKit alert reads
    this file and shows a truthful, actionable message based on the state.
    """
    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "state": state,
        "detail": detail,
        "last_run_utc": datetime.now(tz=timezone.utc).isoformat(),
        "files_seen": files_seen,
        "files_processed": files_processed,
        "rows_added": rows_added,
        "rows_wearables": rows_wearables,
        "rows_cgm": rows_cgm,
        "rows_inbody": rows_inbody,
        "errors": errors or [],
    }
    STATUS_PATH.write_text(json.dumps(payload, indent=2))
    log.info("wrote sync status: state=%s detail=%s", state, detail)


def sync_healthkit() -> int:
    """Pull Health Auto Export JSON files from Drive and ingest. Returns
    0 on success, 1 on error."""
    folder_id = os.environ.get("HEALTH_AUTO_EXPORT_DRIVE_FOLDER_ID")
    sa_json = os.environ.get("GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON")

    # Loud, scannable banner so it's the first thing you see in the
    # workflow log when debugging.
    log.info("────────── healthkit pipeline preflight ──────────")
    log.info("  HEALTH_AUTO_EXPORT_DRIVE_FOLDER_ID : %s",
             "SET" if folder_id else "NOT SET (set in GitHub Secrets to enable)")
    log.info("  GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON  : %s",
             "SET" if sa_json else "NOT SET (set in GitHub Secrets to enable)")
    log.info("────────────────────────────────────────────────────")

    if not folder_id or not sa_json:
        missing = []
        if not folder_id:
            missing.append("HEALTH_AUTO_EXPORT_DRIVE_FOLDER_ID")
        if not sa_json:
            missing.append("GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON")
        _write_status(
            state="not_configured",
            detail=f"Missing GitHub Secrets: {', '.join(missing)}. "
                   "See docs/operator-runbook.md to enable HealthKit sync.",
        )
        log.info("skipping healthkit sync (secrets missing)")
        return 0

    try:
        from protocl.modules.sync_drive import sync_health_auto_export
    except ImportError as e:
        log.error("Failed to import sync_drive: %s", e)
        _write_status(state="error", detail=f"Import error: {e}",
                      errors=[str(e)])
        return 1

    try:
        report = sync_health_auto_export(data_dir="protocl/data/ryan")
    except Exception as e:
        log.exception("healthkit sync raised: %s", e)
        _write_status(state="error", detail=f"Sync raised: {e}",
                      errors=[str(e)])
        return 1

    log.info(
        "healthkit_json: %d files seen, %d processed, %d skipped, "
        "%d rows added (wearables=%d cgm=%d inbody=%d), errors=%d",
        report.files_seen, report.files_processed, report.files_skipped,
        report.rows_added, report.rows_added_wearables,
        report.rows_added_cgm, report.rows_added_inbody,
        len(report.errors),
    )
    if report.errors:
        for err in report.errors:
            log.warning("healthkit_json error: %s", err)
    if report.skipped_metrics:
        log.info("healthkit_json skipped unmapped metrics: %s",
                 ", ".join(report.skipped_metrics))

    if report.errors and report.files_processed == 0:
        state = "error"
        detail = "Sync failed: " + "; ".join(str(e) for e in report.errors)
    elif report.rows_added > 0:
        state = "connected_with_data"
        detail = (
            f"Synced {report.files_processed} file"
            f"{'s' if report.files_processed != 1 else ''}, "
            f"{report.rows_added} new row{'s' if report.rows_added != 1 else ''} added."
        )
    elif report.files_seen == 0:
        state = "connected_no_data"
        detail = (
            "Drive folder is empty. Confirm Health Auto Export's automation "
            "is writing JSON files to the shared folder."
        )
    else:
        state = "connected_no_data"
        detail = (
            f"Saw {report.files_seen} file(s) but added 0 rows — likely all "
            "already processed or empty payloads."
        )
    _write_status(
        state=state,
        detail=detail,
        files_seen=report.files_seen,
        files_processed=report.files_processed,
        rows_added=report.rows_added,
        rows_wearables=report.rows_added_wearables,
        rows_cgm=report.rows_added_cgm,
        rows_inbody=report.rows_added_inbody,
        errors=[str(e) for e in report.errors],
    )
    return 0


STRAVA_TOKEN_URL = "https://www.strava.com/oauth/token"
STRAVA_ACTIVITIES_URL = "https://www.strava.com/api/v3/athlete/activities"
TRAINING_CSV = REPO_ROOT / "protocl" / "data" / "ryan" / "training.csv"
# Raw API dump goes to a temp dir: protocl/data/ryan is the private data
# repo checkout and everything in it gets committed.
STRAVA_RAW_JSON = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "_strava_raw.json"
# Re-pull this many days before the newest Strava row so late uploads and
# edits are caught. load_strava.py dedupes by strava_id, so overlap is safe.
STRAVA_LOOKBACK_DAYS = 30


def _strava_after_epoch() -> int:
    """Unix time to request activities after: newest Strava row minus lookback."""
    import pandas as pd

    floor = datetime(2024, 1, 1, tzinfo=timezone.utc)
    try:
        df = pd.read_csv(TRAINING_CSV)
        dates = pd.to_datetime(
            df.loc[df["source"].fillna("").str.contains("strava"), "date"],
            errors="coerce", utc=True,
        ).dropna()
        if not dates.empty:
            floor = max(floor, dates.max() - pd.Timedelta(days=STRAVA_LOOKBACK_DAYS))
    except FileNotFoundError:
        pass
    return int(floor.timestamp())


def _fetch_strava_activities(client_id: str, client_secret: str,
                             refresh_token: str) -> list[dict]:
    import requests

    tok = requests.post(STRAVA_TOKEN_URL, data={
        "client_id": client_id,
        "client_secret": client_secret,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    }, timeout=30)
    tok.raise_for_status()
    access = tok.json()["access_token"]

    after = _strava_after_epoch()
    acts: list[dict] = []
    page = 1
    while True:
        r = requests.get(
            STRAVA_ACTIVITIES_URL,
            headers={"Authorization": f"Bearer {access}"},
            params={"after": after, "per_page": 100, "page": page},
            timeout=30,
        )
        r.raise_for_status()
        batch = r.json()
        if not batch:
            break
        acts.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    log.info("strava: fetched %d activities since %s", len(acts),
             datetime.fromtimestamp(after, tz=timezone.utc).date())
    return acts


def _load_strava_module():
    import importlib.util

    path = REPO_ROOT / "protocl" / "scripts" / "load_strava.py"
    spec = importlib.util.spec_from_file_location("load_strava", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sync_strava() -> int:
    """Pull recent Strava activities via the API and merge into training.csv.

    Needs STRAVA_CLIENT_ID, STRAVA_CLIENT_SECRET and STRAVA_REFRESH_TOKEN
    (a refresh token issued with the ``activity:read_all`` scope). Returns 0
    on success or when not configured, 1 on error.
    """
    client_id = os.environ.get("STRAVA_CLIENT_ID")
    client_secret = os.environ.get("STRAVA_CLIENT_SECRET")
    refresh_token = os.environ.get("STRAVA_REFRESH_TOKEN")

    log.info("────────── strava pipeline preflight ──────────")
    for name, val in (("STRAVA_CLIENT_ID", client_id),
                      ("STRAVA_CLIENT_SECRET", client_secret),
                      ("STRAVA_REFRESH_TOKEN", refresh_token)):
        log.info("  %-21s: %s", name,
                 "SET" if val else "NOT SET (set in GitHub Secrets to enable)")
    if not (client_id and client_secret and refresh_token):
        log.info("skipping strava sync (secrets missing)")
        return 0

    try:
        acts = _fetch_strava_activities(client_id, client_secret, refresh_token)
    except Exception as e:  # noqa: BLE001 — report, don't crash other tasks
        log.error("strava fetch failed: %s", e)
        return 1

    if not acts:
        log.info("strava: no activities in window")
        return 0

    try:
        loader = _load_strava_module()
        import pandas as pd

        notes = pd.read_csv(TRAINING_CSV)["notes"].fillna("")
        fresh = [a for a in acts
                 if not notes.str.contains(f"strava_id:{a.get('id')}", regex=False).any()]
        if not fresh:
            log.info("strava: all %d activities already merged", len(acts))
            return 0

        STRAVA_RAW_JSON.write_text(json.dumps({"result": fresh}))
        loader.RAW_JSON = STRAVA_RAW_JSON
        loader.TRAINING_CSV = TRAINING_CSV
        loader.IMPORT_LOG_CSV = TRAINING_CSV.parent / "import_log.csv"
        loader.main()
    except Exception as e:  # noqa: BLE001
        log.exception("strava merge failed: %s", e)
        return 1
    return 0


def main() -> int:
    failures = 0
    log.info("=== daily_sync starting ===")
    failures += sync_healthkit()
    failures += sync_strava()
    log.info("=== daily_sync done (%d task failures) ===", failures)
    return failures


if __name__ == "__main__":
    sys.exit(main())
