"""Every page of the app renders for both sample companies, and each old tab has exactly one new home."""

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
SAMPLES = ["Northstar Custom Signs & Graphics (sign shop)", "Cedarline Box Co. (corrugated sheet plant)"]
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
    at.button(key="pnl_go_0").click().run()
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
