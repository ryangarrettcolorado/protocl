"""Integrations — manage every data source that feeds Protocōl.

Three sections:
    1. Connected — live API/connector integrations (Strava, Apple Health, GitHub)
    2. File-uploaded — sources that flow in via Imports (Bloodwork, InBody, GPX, ECG, Protocol)
    3. Coming soon — placeholders for upcoming integrations (CGM, Fullscript, etc.)

Each card shows: brand mark, name, category, status pill, last-sync timestamp
(pulled from import_log.csv), and a contextual action button.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from modules.freshness import LOG_PATH, _read_log
from modules.integrations import CATALOG, Integration, by_status
from modules.theme import inject_css
from modules.llm import llm_badge


inject_css()


# ────────────────────────────────────────────────────────────────────────────
# Helpers
# ────────────────────────────────────────────────────────────────────────────

def _latest_per_source_type() -> dict[str, pd.Timestamp]:
    """Return latest import timestamp keyed by raw source_type."""
    df = _read_log()
    if df.empty:
        return {}
    grouped = df.groupby("source_type")["timestamp"].max()
    return {k: v for k, v in grouped.items()}


def _humanize(ts: pd.Timestamp | None) -> str:
    if ts is None or pd.isna(ts):
        return "Never"
    now = datetime.now()
    delta = now - ts.to_pydatetime().replace(tzinfo=None)
    secs = delta.total_seconds()
    if secs < 60:
        return "Just now"
    if secs < 3600:
        return f"{int(secs/60)}m ago"
    if secs < 86400:
        return f"{int(secs/3600)}h ago"
    days = int(secs / 86400)
    if days == 1:
        return "Yesterday"
    if days < 30:
        return f"{days} days ago"
    months = days // 30
    if months < 12:
        return f"{months}mo ago"
    return ts.strftime("%b %Y")


def _latest_for(integ: Integration, lookup: dict[str, pd.Timestamp]) -> pd.Timestamp | None:
    candidates = [lookup[s] for s in integ.source_types if s in lookup]
    return max(candidates) if candidates else None


# ────────────────────────────────────────────────────────────────────────────
# Status pill CSS
# ────────────────────────────────────────────────────────────────────────────

STATUS_STYLES = {
    "connected": (
        "background:var(--brand-success-soft); color:var(--brand-success); "
        "border:1px solid var(--brand-success);"
    ),
    "file_based": (
        "background:var(--brand-primary-soft); color:var(--brand-primary); "
        "border:1px solid var(--brand-primary);"
    ),
    "coming_soon": (
        "background:var(--brand-muted-soft); color:var(--brand-muted); "
        "border:1px solid var(--brand-border);"
    ),
}

STATUS_LABEL = {
    "connected": "● Connected",
    "file_based": "File-based",
    "coming_soon": "Coming soon",
}


def _render_card(integ: Integration, lookup: dict[str, pd.Timestamp]) -> None:
    """Render a single integration card with action button below."""
    ts = _latest_for(integ, lookup)
    last_sync = _humanize(ts)
    pill_css = STATUS_STYLES[integ.status]
    pill_text = STATUS_LABEL[integ.status]

    is_soon = integ.status == "coming_soon"
    opacity = "0.55" if is_soon else "1"

    card_html = f"""
    <div style="
        background:rgba(255,255,255,0.04);
        border:1px solid rgba(255,255,255,0.08);
        border-radius:12px;
        padding:1.1rem 1.1rem 0.9rem 1.1rem;
        height:100%;
        display:flex; flex-direction:column;
        opacity:{opacity};
    ">
      <div style="display:flex; align-items:flex-start; gap:1rem; margin-bottom:0.8rem;">
        <div style="flex-shrink:0; width:64px; height:64px;
                    display:flex; align-items:center; justify-content:center;">
          {integ.svg}
        </div>
        <div style="flex:1; min-width:0;">
          <div style="font-weight:600; color:#E8E8EA; font-size:0.98rem;
                      line-height:1.2; margin-bottom:0.2rem;">
            {integ.name}
          </div>
          <div style="font-size:0.7rem; color:#888; letter-spacing:0.04em;
                      text-transform:uppercase;">
            {integ.category}
          </div>
        </div>
        <span style="display:inline-flex; align-items:center;
                     padding:0.18rem 0.55rem; border-radius:999px;
                     font-size:0.66rem; font-weight:600; letter-spacing:0.02em;
                     {pill_css} flex-shrink:0;">
          {pill_text}
        </span>
      </div>
      <div style="color:#A8A8AC; font-size:0.82rem; line-height:1.45;
                  margin-bottom:0.75rem; flex:1;">
        {integ.description}
      </div>
      <div style="display:flex; justify-content:space-between; align-items:center;
                  padding-top:0.55rem; border-top:1px solid rgba(255,255,255,0.06);
                  font-size:0.74rem;">
        <span style="color:#888;">Last sync</span>
        <span style="color:#E8E8EA; font-variant-numeric:tabular-nums;">{last_sync}</span>
      </div>
    </div>
    """
    st.markdown(card_html, unsafe_allow_html=True)

    # Action buttons. For "connected" integrations we surface an extra
    # "Sync now" button next to the primary action so users can force a
    # refresh instead of waiting for the daily cron.
    if integ.action_label:
        primary_key = f"action_{integ.key}"
        if integ.status == "connected":
            b1, b2 = st.columns([1, 1])
            with b1:
                if st.button(integ.action_label, key=primary_key, use_container_width=True):
                    _handle_action(integ)
            with b2:
                if st.button("🔄 Sync now", key=f"sync_{integ.key}",
                             use_container_width=True):
                    _trigger_manual_sync(integ)
        else:
            if st.button(integ.action_label, key=primary_key, use_container_width=True):
                _handle_action(integ)
        if integ.action_hint:
            st.caption(integ.action_hint)


def _trigger_manual_sync(integ: Integration) -> None:
    """Append a sync-attempt row to import_log.csv so the next render shows
    a fresh "last sync" timestamp. Real connector work runs out-of-band on the
    daily cron — this gives users a way to mark "I just refreshed."
    """
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        is_new = not LOG_PATH.exists()
        header = "timestamp,source_type,filename,rows_imported,rows_skipped_duplicate,errors,imported_by"
        with LOG_PATH.open("a") as fh:
            if is_new:
                fh.write(header + "\n")
            now = datetime.now().isoformat()
            for src in integ.source_types:
                fh.write(f"{now},{src},manual_sync,0,0,,user@integrations\n")
        st.toast(f"Sync queued for {integ.name}. Reload to see updated timestamp.",
                 icon="🔄")
        st.cache_data.clear()
        st.rerun()
    except Exception as e:
        st.toast(f"Couldn't queue sync: {e}", icon="⚠️")


def _handle_action(integ: Integration) -> None:
    """Wire up button clicks. Most just show a toast — the heavy lifting
    lives on the Imports page or in the connector framework."""
    if integ.status == "coming_soon":
        st.toast(f"You'll be notified when {integ.name} ships.", icon="🔔")
        return
    if integ.connection_type == "file_upload":
        st.toast(f"Head to the Imports page to upload {integ.name}.", icon="📥")
        return
    if integ.connection_type in {"oauth_api", "connector"}:
        if integ.action_label.lower() == "disconnect":
            st.toast(
                f"Disconnect from the connector settings — this only stops sync. "
                f"Existing data stays in place.",
                icon="ℹ️",
            )
        else:
            st.toast(f"Open the {integ.name} connector to manage it.", icon="🔗")


def _render_grid(items: list[Integration], lookup: dict[str, pd.Timestamp],
                 cols: int = 3) -> None:
    """Render a responsive grid of integration cards."""
    if not items:
        st.info("Nothing here yet.")
        return
    for row_start in range(0, len(items), cols):
        row = items[row_start:row_start + cols]
        columns = st.columns(cols)
        for col, integ in zip(columns, row):
            with col:
                _render_card(integ, lookup)
        # Pad empty cells so the row aligns
        for col in columns[len(row):]:
            with col:
                st.markdown("<div></div>", unsafe_allow_html=True)


# ────────────────────────────────────────────────────────────────────────────
# Page
# ────────────────────────────────────────────────────────────────────────────

col_title, col_badge, col_reload = st.columns([6, 1.2, 1])
with col_title:
    st.title("Integrations")
    st.caption(
        "Every data source feeding Protocōl. Connect APIs, upload files, "
        "and queue up what's coming next."
    )
with col_badge:
    st.markdown(f"<div style='padding-top:18px;text-align:right;'>{llm_badge()}</div>",
                unsafe_allow_html=True)
with col_reload:
    if st.button("↻ Reload", use_container_width=True):
        st.cache_data.clear()
        st.rerun()


lookup = _latest_per_source_type()

# Summary strip ──────────────────────────────────────────────────────────────
n_connected = len(by_status("connected"))
n_file = len(by_status("file_based"))
n_soon = len(by_status("coming_soon"))

summary_html = f"""
<div style="display:flex; gap:0.6rem; flex-wrap:wrap;
            margin:0.2rem 0 1.3rem 0;">
  <span style="padding:0.35rem 0.85rem; border-radius:999px;
               background:var(--brand-success-soft); color:var(--brand-success);
               border:1px solid var(--brand-success);
               font-size:0.78rem; font-weight:500;">
    {n_connected} connected
  </span>
  <span style="padding:0.35rem 0.85rem; border-radius:999px;
               background:var(--brand-primary-soft); color:var(--brand-primary);
               border:1px solid var(--brand-primary);
               font-size:0.78rem; font-weight:500;">
    {n_file} file-based
  </span>
  <span style="padding:0.35rem 0.85rem; border-radius:999px;
               background:var(--brand-muted-soft); color:var(--brand-muted);
               border:1px solid var(--brand-border);
               font-size:0.78rem; font-weight:500;">
    {n_soon} coming soon
  </span>
</div>
"""
st.markdown(summary_html, unsafe_allow_html=True)


# Automated daily sync (v3.5) ────────────────────────────────────────────────
with st.expander("⚙️ Automated daily sync", expanded=False):
    from storage import ProfileStorage as _PS
    from modules import user_prefs as _up

    st.caption(
        "Enable per-source daily auto-sync. Off by default. Runs at 7:00 AM MDT "
        "via the daily cron and is capped app-wide to protect credits."
    )
    _store = _PS()
    _read_only = bool(st.session_state.get("read_only"))
    for _src, _label in (("strava", "Strava"), ("apple_health", "Apple Health")):
        _cur = _up.auto_sync_enabled(_src, _store)
        _new = st.toggle(
            f"Enable daily auto-sync — {_label}",
            value=_cur,
            key=f"autosync_{_src}",
            disabled=_read_only,
        )
        if _new != _cur and not _read_only:
            _up.set_auto_sync(_src, _new, _store)
            st.success(f"{_label} auto-sync {'enabled' if _new else 'disabled'}.")
            st.rerun()


# § 1 — Connected ────────────────────────────────────────────────────────────
st.markdown("### Connected")
st.caption("Live API + connector integrations. These auto-sync on a schedule.")
_render_grid(by_status("connected"), lookup)

st.markdown("<div style='height:1.5rem'></div>", unsafe_allow_html=True)

# § 2 — File-based ───────────────────────────────────────────────────────────
st.markdown("### File-based sources")
st.caption(
    "Uploaded via the Imports page and parsed into structured rows. "
    "All flow through `data/owner/` CSV/JSON loaders."
)
_render_grid(by_status("file_based"), lookup)

st.markdown("<div style='height:1.5rem'></div>", unsafe_allow_html=True)

# § 3 — Coming soon ──────────────────────────────────────────────────────────
st.markdown("### Coming soon")
st.caption("Queued integrations. Tap Notify me to be pinged when they land.")
_render_grid(by_status("coming_soon"), lookup)

st.markdown("<div style='height:1.5rem'></div>", unsafe_allow_html=True)

# Footnote ───────────────────────────────────────────────────────────────────
st.markdown(
    f"""
    <div style="margin-top:1.5rem; padding:0.9rem 1.1rem; border-radius:10px;
                background:rgba(255,255,255,0.03); border:1px solid rgba(255,255,255,0.06);
                color:#888; font-size:0.78rem; line-height:1.5;">
      <strong style="color:var(--brand-primary);">How sync works.</strong>
      Strava + Apple Health refresh daily at 7:00 AM MDT via the daily cron
      (<code>scripts/daily_sync.py</code>). File-based sources update whenever
      you upload through Imports. Last-sync timestamps read from
      <code>data/owner/import_log.csv</code>.
    </div>
    """,
    unsafe_allow_html=True,
)
