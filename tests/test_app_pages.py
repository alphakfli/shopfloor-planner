"""Every page of the app renders for every sample company, and each old tab has exactly one new home."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP_DIR = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_DIR))
import navigation as nav  # noqa: E402

APP = str(APP_DIR / "streamlit_app.py")
# Saved state (budget versions, order book...) goes to a fresh database, never the plant's own
os.environ["SHOPFLOOR_DB_PATH"] = str(Path(tempfile.mkdtemp(prefix="sf_app_test_")) / "state.db")
SAMPLES = ["Northstar Custom Signs & Graphics (sign shop)", "Cedarline Box Co. (corrugated sheet plant)",
           "Filling & Packing Demo Line (simulated data)"]
OLD_TABS = ["Overview", "Planning workbench", "Order promise", "Schedule", "Dispatch list", "Plan versions",
            "Levelling & trade-offs", "Changeovers", "Material & sub-assemblies", "Shop floor (SQDCC)", "Workforce & ERP",
            "Alerts & actions", "Kaizen & standard work", "Fix data", "Data & exports"]


def _open(page: str, sample: str = SAMPLES[0], **state) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["sf_sample"] = sample
    for k, v in state.items():
        at.session_state[k] = v
    at.session_state[nav.GOTO] = page
    at.run()
    return _stay(at, page)


def _stay(at: AppTest, page: str) -> AppTest:
    """Keep the test on this page for its next click, as a browser does. The Streamlit that Python 3.10 gets (1.65) sends a
    test back to Home after a page switch, and AppTest.switch_page() only knows pages that are files."""
    url = next(p.url for p in nav.PAGES if p.key == page)
    if page != "home":
        at._page_hash = next(h for h, info in at._registered_pages.items() if info.get("url_pathname") == url)
    return at


def test_registry_is_consistent():
    keys = [p.key for p in nav.PAGES]
    assert len(keys) == len(set(keys))
    assert len({p.url for p in nav.PAGES}) == len(keys)
    assert [g.key for g in nav.GROUPS][:7] == ["orders", "plan", "execute", "daily", "improve", "people", "money"]
    for g in nav.GROUPS:
        assert 1 <= len(nav.pages_in(g.key)) <= 6, g.key
    for k, rel in nav.RELATED.items():
        assert k in nav.PAGE and all(r in nav.PAGE and r != k for r in rel)
    assert all(p.key in nav.RELATED for p in nav.PAGES)


def test_every_old_tab_has_a_new_page():
    for tab in OLD_TABS:
        assert any(tab in p.replaces for p in nav.PAGES), tab


@pytest.mark.parametrize("sample", SAMPLES)
@pytest.mark.parametrize("page", [p.key for p in nav.PAGES])
def test_page_renders(page, sample):
    at = _open(page, sample)
    assert not at.exception, [e.value for e in at.exception]
    assert at.title[0].value == (nav.PAGE[page].title if page != "home" else "ShopFloor Planner")


def test_home_has_seven_cards_and_the_headline_kpis():
    at = _open("home")
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    for g in nav.GROUPS[:7]:
        assert g.title in text
    assert len(at.metric) >= 6


def test_home_link_opens_page_with_filter():
    at = _open("home", SAMPLES[1])
    risk = [b for b in at.button if b.key and b.key.startswith("home_orders_") and "at risk" in b.label]
    assert risk, [b.label for b in at.button if b.key and b.key.startswith("home_")]
    risk[0].click().run()
    assert not at.exception
    assert at.title[0].value == "Order book"
    assert at.checkbox(key="op_ob_r").value is True


def test_levers_persist_across_pages():
    at = _open("levers")
    at.checkbox(key="sf_level").check().run()
    at.session_state[nav.GOTO] = "schedule"
    at.run()
    assert not at.exception
    assert at.session_state["sf_level"] is True
    assert any("Levelled" in c.value for c in at.caption)


def test_home_money_card_and_variance_drill_down():
    """Scenario 1 in the app: Home's Money alert opens Variance analysis on labour efficiency; its first link opens Labour
    standards on FFG-2."""
    at = _open("home", SAMPLES[1])
    money = [b for b in at.button if b.key and b.key.startswith("home_money_")]
    assert money and "Labour efficiency" in money[0].label and "FFG-2" in money[0].label
    money[0].click().run()
    assert not at.exception
    assert at.title[0].value == "Variance analysis"
    assert at.selectbox(key="pnl_var").value == "Labour efficiency"
    _stay(at, "variance").button(key="pnl_go_0").click().run()
    assert not at.exception
    assert at.title[0].value == "Labour standards"
    assert at.selectbox(key="kz_lab_wc").value == "FFG-2"


def test_budget_what_if_creates_a_version():
    at = _open("budget", SAMPLES[1])
    n_before = len(at.selectbox(key="pnl_ver_w_0").options)
    at.button(key="pnl_wi_go").click().run()
    assert not at.exception
    assert len(at.selectbox(key="pnl_ver_w_1").options) == n_before + 1
    assert "+15%" in at.selectbox(key="pnl_ver_w_1").value
    assert "+15%" in at.session_state["pnl_version"]


# ---- Time study add-on, on the filling and packing demo line
def _fresh_db(monkeypatch, tmp_path):
    import streamlit as st
    monkeypatch.setenv("SHOPFLOOR_DB_PATH", str(tmp_path / "state.db"))
    st.cache_resource.clear()


def _text(at) -> str:
    return " ".join(str(e.value) for kind in (at.markdown, at.caption, at.info, at.warning, at.success, at.error) for e in kind)


def test_navigation_has_no_new_tab():
    """Spec: everything sits on the existing Time study page."""
    assert [p.key for p in nav.pages_in("improve")] == ["kaizen", "time_study", "line_balance", "standard_work", "labour"]
    assert len(nav.PAGES) == 35


@pytest.mark.parametrize("sample", SAMPLES)
@pytest.mark.parametrize("view", ["Stopwatch", "Crew comparison", "Line trial"])
def test_time_study_views_render(view, sample):
    at = _open("time_study", sample, kz_ts_view=view)
    assert not at.exception, [e.value for e in at.exception]
    assert at.radio(key="kz_ts_view").value == view


def test_a_refresh_keeps_the_plant():
    at = AppTest.from_file(APP, default_timeout=120)
    for k, v in dict(view="Stopwatch", study="TS-F01", plant=SAMPLES[2]).items():
        at.query_params[k] = v
    at.run()   # no GOTO here: moving between pages drops the address, a real refresh keeps it
    assert not at.exception
    assert at.selectbox(key="sf_sample").value == SAMPLES[2]


def test_crew_choice_to_approval_in_the_app(monkeypatch, tmp_path):
    """Choose option B, send it, approve it as someone else: only then do the standard and the plan change."""
    from shopfloor.db import PlanStore, company_state_key
    _fresh_db(monkeypatch, tmp_path)
    at = _open("time_study", SAMPLES[2], kz_ts_view="Crew comparison")
    shown = next(d.value for d in at.dataframe if "Measure" in d.value.columns).set_index("Measure")
    assert shown.loc["Units per shift"].tolist() == ["3,443", "5,184"]
    assert shown.loc["Labour cost per unit"].tolist() == ["$0.240", "$0.159"]
    assert shown.loc["Meets demand of 4,500"].tolist() == ["❌ No, 1,057 short", "✅ Yes"]
    assert "26 more cycles needed" in _text(at)
    assert at.radio(key="kz_cc_choice_LN-FILL").value == "Three grouped stations"
    at.text_input(key="kz_cc_who_LN-FILL").set_value("Engineer").run()
    assert at.button(key="kz_cc_send_LN-FILL").disabled                  # space and tooling not confirmed yet
    at.checkbox(key="kz_cc_space_LN-FILL_1").check().run()
    at.button(key="kz_cc_send_LN-FILL").click().run()
    assert not at.exception and "waits for approval" in _text(at)

    store, key = PlanStore(tmp_path / "state.db"), company_state_key(SAMPLES[2])
    std = store.load_table(key, "standards").set_index("version")["status"].to_dict()
    assert std == {1: "Provisional", 2: "Proposed"} and store.load_plan_actions(key) == []
    did = int(store.list_drafts(key)["draft_id"].iloc[0])
    store.decide_draft(did, True, "Plant manager")
    store.save_plan_actions(key, store.get_draft(did)["actions"])
    at.radio(key="kz_ts_view").set_value("Line trial").run()
    assert not at.exception and "Approved: the provisional standard is retired" in _text(at)
    assert store.load_table(key, "standards").set_index("version")["status"].to_dict() == {1: "Retired", 2: "Approved"}


def test_stopwatch_laps_are_saved_through_the_page(monkeypatch, tmp_path):
    from shopfloor.db import PlanStore, company_state_key
    _fresh_db(monkeypatch, tmp_path)
    laps = [dict(seconds=2.0 + k / 10, reason="", recorded_at=f"2026-12-29T10:00:{k:02d}Z") for k in range(10)]
    batch = [dict(run_id="r1", study="TS-F01", element="E4", laps=laps), dict(run_id="r2", study="TS-F01", element="nope", laps=laps)]
    calls = []

    def fake(**kw):
        calls.append(kw)
        return {"batch": batch}
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["sf_sample"] = SAMPLES[2]
    at.session_state["kz_ts_view"] = "Stopwatch"
    at.session_state[nav.GOTO] = "time_study"
    import time_study_page
    monkeypatch.setattr(time_study_page, "_stopwatch", fake)
    at.run()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    ob = PlanStore(tmp_path / "state.db").load_table(company_state_key(SAMPLES[2]), "observations")
    assert (ob["source"] == "stopwatch").sum() == 10                      # once, although the page ran several times
    assert calls[-1]["saved"] == ["r1"] and list(calls[-1]["rejected"]) == ["r2"]
    assert len(next(e for e in calls[-1]["elements"] if e["id"] == "E4")["valid"]) == 20
