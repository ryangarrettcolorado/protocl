"""Legacy unit-suffixed bloodwork keys must resolve to catalog ranges.

Real LabCorp data stores keys like ``hdl_c_mg_dl``; the v2.0 catalog keys
are ``hdl_c``. Without a bridge, the Bloodwork page showed "Unknown" for
45 of 53 markers.
"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "protocl"))

from modules import biomarker_catalog  # noqa: E402
from modules.reference_ranges import load_reference  # noqa: E402


@pytest.mark.parametrize("legacy,canonical", [
    ("hdl_c_mg_dl", "hdl_c"),
    ("glucose_mg_dl", "glucose_fasting"),
    ("fasting_insulin_uiu_ml", "insulin_fasting"),
    ("hscrp_mg_l", "hs_crp"),
    ("alp_u_l", "alkaline_phosphatase"),
    ("dhea_s_ug_dl", "dhea_sulfate"),
    ("vitamin_d_ng_ml", "vitamin_d_25oh"),
    ("testosterone_total_ng_dl", "total_testosterone"),
    ("testosterone_free_pg_ml", "free_testosterone_direct"),
    ("lymphocytes_abs_k_ul", "lymphocytes_abs"),
    ("lymphocytes_pct", "lymphocytes_pct"),  # real key that ends in _pct
])
def test_legacy_key_resolves(legacy, canonical):
    assert biomarker_catalog.load_catalog().get(legacy).canonical_key == canonical


def test_unknown_key_still_none():
    assert biomarker_catalog.load_catalog().get("not_a_marker_mg_dl") is None


def test_reference_dict_answers_legacy_keys():
    ref = load_reference()
    assert ref.get("hdl_c_mg_dl") == ref["hdl_c"]
    assert "tsh_uiu_ml" in ref
    assert ref["tsh_uiu_ml"]["optimal_high"] == ref["tsh"]["optimal_high"]
    assert ref.get("nope", {}) == {}
    assert "hdl_c_mg_dl" not in list(ref)  # iteration stays canonical-only


def test_reference_dict_survives_pickle():
    # st.cache_data pickles the return value.
    ref = pickle.loads(pickle.dumps(load_reference()))
    assert ref.get("hdl_c_mg_dl") is not None


def test_owner_bloodwork_mostly_resolves():
    bw = pd.read_csv(ROOT / "protocl" / "data" / "ryan" / "bloodwork.csv")
    ref = load_reference()
    keys = bw["biomarker_canonical"].unique()
    missing = [k for k in keys if ref.get(k) is None]
    assert missing == ["vldl_c_mg_dl"]


@pytest.mark.parametrize("value,opt,lab,expected", [
    (90, (None, 100), (None, None), "Optimal"),     # LDL < 100
    (120, (None, 100), (None, None), "Monitor"),
    (70, (60, None), (None, None), "Optimal"),      # HDL > 60
    (50, (60, None), (39, None), "Monitor"),
    (30, (60, None), (39, None), "Risk"),           # below one-sided lab floor
    (5, (4.8, 5.4), (float("nan"), 6.0), "Optimal"),  # NaN bound ignored
    (5.6, (4.8, 5.4), (float("nan"), 6.0), "Monitor"),
    (5, (None, None), (None, None), "Unknown"),
])
def test_status_label_one_sided_bounds(value, opt, lab, expected):
    from modules.charts import status_label
    assert status_label(value, *opt, *lab) == expected
