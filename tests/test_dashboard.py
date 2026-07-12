"""scripts/build_dashboard.py tests — synthetic frames, no network.

Adapted in style from tests/test_executor.py and tests/test_performance.py
(hand-built pandas frames, no pipeline I/O). ``build_dashboard.py`` lives
under ``scripts/`` (not the ``bonpere`` package) and is imported via
``importlib.util.spec_from_file_location`` per the porting-contract convention
for research-harness scripts.

Coverage (per task spec):
- build_pool_payload schema/shape/JSON-strictness/rounding on a tiny
  synthetic BacktestResult + panel + benchmark dict
- selection interval extraction (two runs + a 1-day gap)
- yearly returns (known year-end closes, partial-year flags)
- weekly weight sampling (keeps final row, residual_cash clipped to [0, 1])
- render_dashboard marker substitution + </script> escaping
- determinism (two payload builds -> identical json.dumps string)
- benchmarks absent -> bh/s6040 None, no crash
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bonpere.config import Config
from bonpere.executor import BacktestResult

# -----------------------------------------------------------------------------
# Import scripts/build_dashboard.py by path (it's a script, not a package
# module) — mirrors how scripts/compare_rules.py etc. are driven ad hoc.
# -----------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parent.parent
_DASHBOARD_PATH = _REPO_ROOT / "scripts" / "build_dashboard.py"
_spec = importlib.util.spec_from_file_location("build_dashboard", _DASHBOARD_PATH)
build_dashboard = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(build_dashboard)

build_pool_payload = build_dashboard.build_pool_payload
render_dashboard = build_dashboard.render_dashboard


# -----------------------------------------------------------------------------
# Fixtures / helpers
# -----------------------------------------------------------------------------
def bdays(n: int, start: str = "2020-01-02") -> pd.DatetimeIndex:
    return pd.bdate_range(start, periods=n)


def make_config(**overrides) -> Config:
    defaults = dict(pool="us_proxy_lean", start_date="2020-01-02", end_date="2020-12-31")
    defaults.update(overrides)
    return Config(**defaults)


def make_result(nav: pd.Series, **overrides) -> BacktestResult:
    defaults = dict(
        nav=nav,
        weights=pd.DataFrame(),
        trades=pd.DataFrame(
            columns=["date", "symbol", "side", "units", "price", "tc", "realized_gain"]
        ),
        tax_history=pd.DataFrame(
            columns=["year", "net_realized", "applied_carryforward", "tax_due",
                     "carryforward_outstanding"]
        ),
        total_tc=0.0,
        total_tax=0.0,
        final_carryforward=0.0,
    )
    defaults.update(overrides)
    return BacktestResult(**defaults)


def _simple_nav(n: int = 260, start_val: float = 100_000.0) -> pd.Series:
    idx = bdays(n)
    rng = np.random.default_rng(0)
    rets = rng.normal(0.0003, 0.008, n)
    return pd.Series(start_val * np.cumprod(1.0 + rets), index=idx)


def _simple_panel(symbols: list[str], idx: pd.DatetimeIndex) -> pd.DataFrame:
    rows = []
    for sym in symbols:
        for d in idx:
            rows.append({"symbol": sym, "date": d, "selected": True})
    return pd.DataFrame(rows)


def _assert_json_strict(payload: dict) -> str:
    """json.dumps(allow_nan=False) must succeed (no NaN/Infinity anywhere)."""
    return json.dumps(payload, sort_keys=True, allow_nan=False)


# -----------------------------------------------------------------------------
# 1. build_pool_payload — schema / shape / strict-JSON / rounding
# -----------------------------------------------------------------------------
def test_build_pool_payload_schema_and_json_strictness():
    cfg = make_config()
    nav = _simple_nav(260)
    trades = pd.DataFrame(
        [
            {"date": nav.index[10], "symbol": "IVV", "side": "buy", "units": 12.3456789,
             "price": 101.23456, "tc": 1.005, "realized_gain": 0.0},
            {"date": nav.index[50], "symbol": "IVV", "side": "sell", "units": 5.0,
             "price": 110.5, "tc": 0.5, "realized_gain": 42.987654},
        ]
    )
    tax_history = pd.DataFrame(
        [{"year": 2020, "net_realized": 42.987654, "applied_carryforward": 0.0,
          "tax_due": 13.49825, "carryforward_outstanding": 0.0}]
    )
    weights = pd.DataFrame(
        {"IVV": [0.5, 0.6], "BIL": [0.4, 0.3]},
        index=[nav.index[0], nav.index[-1]],
    )
    result = make_result(nav, trades=trades, tax_history=tax_history, weights=weights,
                          total_tc=1.505, total_tax=13.49825, final_carryforward=0.0)
    panel = _simple_panel(["IVV"], nav.index)
    bh = pd.Series(np.linspace(100_000, 120_000, len(nav)), index=nav.index)
    s6040 = pd.Series(np.linspace(100_000, 110_000, len(nav)), index=nav.index)

    payload = build_pool_payload(cfg, result, {"S&P_BH": bh, "60_40": s6040}, panel)

    # Top-level keys exact
    assert set(payload) == {
        "config", "meta", "nav", "weights", "selection", "metrics",
        "sub_periods", "yearly_returns", "tax_history", "trades", "summary",
    }

    # config block
    cfg_block = payload["config"]
    assert cfg_block["pool"] == "us_proxy_lean"
    assert cfg_block["signal_rule"] == cfg.signal_rule
    assert cfg_block["end_date"] == nav.index.max().date().isoformat()

    # nav block — dates aligned to strategy/bh/s6040 series lengths
    nav_block = payload["nav"]
    assert len(nav_block["dates"]) == len(nav)
    assert len(nav_block["strategy"]) == len(nav)
    assert len(nav_block["bh"]) == len(nav)
    assert len(nav_block["s6040"]) == len(nav)
    assert nav_block["strategy"][0] == round(float(nav.iloc[0]), 2)

    # weights block — rows x symbols aligned
    w_block = payload["weights"]
    assert w_block["symbols"] == sorted(w_block["symbols"])
    for row in w_block["rows"]:
        assert len(row) == len(w_block["symbols"])
    assert len(w_block["rows"]) == len(w_block["dates"]) == len(w_block["residual_cash"])

    # trades — rounding per contract (units 6dp via round(), price 2dp)
    t0 = payload["trades"][0]
    assert t0["units"] == round(12.3456789, 6)
    assert t0["price"] == round(101.23456, 2)
    assert t0["notional"] == round(12.3456789 * 101.23456, 2)
    assert t0["tc"] == round(1.005, 2)

    # summary
    assert payload["summary"]["n_trades"] == 2
    assert payload["summary"]["nav_final"] == round(float(nav.iloc[-1]), 2)

    # Strict JSON: no NaN/Infinity anywhere in the tree.
    _assert_json_strict(payload)


def test_build_pool_payload_metrics_have_trades_per_year_and_sub_periods_present():
    cfg = make_config()
    nav = _simple_nav(120)
    result = make_result(nav)
    panel = _simple_panel(["IVV"], nav.index)
    payload = build_pool_payload(cfg, result, {}, panel)

    assert "trades_per_year" in payload["metrics"]["strategy"]
    assert isinstance(payload["sub_periods"]["strategy"], dict)


# -----------------------------------------------------------------------------
# 2. Selection intervals — two on-runs with a 1-day gap
# -----------------------------------------------------------------------------
def test_selection_block_intervals_exact_with_gap():
    idx = bdays(10)
    # selected True for offsets 0-2, False at 3 (gap), True 4-6, False 7-9
    selected = [True, True, True, False, True, True, True, False, False, False]
    panel = pd.DataFrame(
        {"symbol": ["IVV"] * 10, "date": idx, "selected": selected}
    )
    cfg = make_config()
    nav = pd.Series(np.linspace(100_000, 101_000, 10), index=idx)
    result = make_result(nav)
    payload = build_pool_payload(cfg, result, {}, panel)

    sel = payload["selection"]
    assert sel["symbols"] == ["IVV"]
    intervals = sel["intervals"]["IVV"]
    assert intervals == [
        [idx[0].date().isoformat(), idx[2].date().isoformat()],
        [idx[4].date().isoformat(), idx[6].date().isoformat()],
    ]


def test_selection_block_empty_panel():
    cfg = make_config()
    nav = _simple_nav(30)
    result = make_result(nav)
    payload = build_pool_payload(cfg, result, {}, pd.DataFrame())
    assert payload["selection"] == {"symbols": [], "intervals": {}}


# -----------------------------------------------------------------------------
# 3. Yearly returns — known year-end closes, partial-year flags
# -----------------------------------------------------------------------------
def test_yearly_returns_block_exact_values_and_partial_flags():
    # Starts mid-January 2020 (partial first year), ends mid-2021 (partial
    # last year), with an exact known value at end of 2020.
    idx = pd.DatetimeIndex(
        ["2020-01-15", "2020-06-15", "2020-12-31", "2021-06-15"]
    )
    nav = pd.Series([100.0, 110.0, 120.0, 90.0], index=idx)
    cfg = make_config(start_date="2020-01-15", end_date="2021-06-15")
    result = make_result(nav)
    panel = _simple_panel(["IVV"], idx)
    payload = build_pool_payload(cfg, result, {}, panel)

    yr = payload["yearly_returns"]
    assert yr["years"] == [2020, 2021]
    # 2020: last value in-year (120.0) vs first nav value (100.0) -> +0.2
    assert yr["strategy"][0] == pytest.approx(0.2, abs=1e-9)
    # 2021: last value in-year (90.0) vs prior year-end (120.0) -> -0.25
    assert yr["strategy"][1] == pytest.approx(-0.25, abs=1e-9)
    assert yr["partial_years"] == [2020, 2021]
    assert yr["bh"] == [None, None]
    assert yr["s6040"] == [None, None]


def test_yearly_returns_block_full_year_not_flagged_partial():
    idx = pd.bdate_range("2020-01-02", "2020-12-31")  # full calendar year of business days
    nav = pd.Series(np.linspace(100.0, 110.0, len(idx)), index=idx)
    cfg = make_config()
    result = make_result(nav)
    panel = _simple_panel(["IVV"], idx)
    payload = build_pool_payload(cfg, result, {}, panel)
    yr = payload["yearly_returns"]
    # Starts Jan 2 (<=5th) and last business day of Dec is >= 28th -> not partial.
    assert yr["partial_years"] == []


# -----------------------------------------------------------------------------
# 4. Weekly weights sampling — keeps final row, residual_cash clipped [0,1]
# -----------------------------------------------------------------------------
def test_weekly_weights_keeps_final_row_and_clips_residual():
    idx = bdays(12)  # spans >2 iso weeks
    weights = pd.DataFrame(
        {
            "IVV": np.linspace(0.3, 0.9, 12),   # rises above 1 combined w/ BIL at the end
            "BIL": np.linspace(0.2, 0.3, 12),
        },
        index=idx,
    )
    cfg = make_config()
    nav = pd.Series(np.linspace(100_000, 105_000, 12), index=idx)
    result = make_result(nav, weights=weights)
    panel = _simple_panel(["IVV"], idx)
    payload = build_pool_payload(cfg, result, {}, panel)

    w = payload["weights"]
    # Final daily row must be included.
    assert w["dates"][-1] == idx[-1].date().isoformat()
    # residual_cash always within [0, 1] even though IVV+BIL sums exceed 1 at the end.
    assert all(0.0 <= v <= 1.0 for v in w["residual_cash"])
    # At the last row IVV(0.9)+BIL(0.3)=1.2 > 1 -> residual clipped to 0.
    assert w["residual_cash"][-1] == 0.0


def test_weekly_weights_empty_frame():
    cfg = make_config()
    nav = _simple_nav(30)
    result = make_result(nav, weights=pd.DataFrame())
    panel = _simple_panel(["IVV"], nav.index)
    payload = build_pool_payload(cfg, result, {}, panel)
    assert payload["weights"] == {"dates": [], "symbols": [], "rows": [], "residual_cash": []}


# -----------------------------------------------------------------------------
# 5. render_dashboard — marker substitution + </script> escaping
# -----------------------------------------------------------------------------
def test_render_dashboard_replaces_marker_once_and_escapes_closing_script():
    template = "<html><body><script id=\"dashboard-data\">__PAYLOAD_JSON__</script></body></html>"
    payload = {
        "generated_on": "2026-07-12",
        "default_pool": "us_proxy_lean",
        "pool_order": ["us_proxy_lean"],
        "pools": {
            "us_proxy_lean": {
                "meta": {"names": {"IVV": "Evil</script><script>alert(1)</script>Corp"}}
            }
        },
    }
    html = render_dashboard(payload, template)

    assert html.count("__PAYLOAD_JSON__") == 0
    # The marker must have been substituted exactly once, i.e. one JSON blob present.
    assert html.count('<script id="dashboard-data">') == 1

    start = html.index('<script id="dashboard-data">') + len('<script id="dashboard-data">')
    end = html.index("</script>", start)
    blob = html[start:end]
    # No raw closing-script sequence inside the embedded JSON blob.
    assert "</script" not in blob
    assert "</" not in blob or "<\\/" in blob
    # But it round-trips back to the original string once unescaped.
    restored = blob.replace("<\\/", "</")
    parsed = json.loads(restored)
    assert parsed["pools"]["us_proxy_lean"]["meta"]["names"]["IVV"] == (
        "Evil</script><script>alert(1)</script>Corp"
    )


def test_render_dashboard_requires_exactly_one_marker():
    payload = {"a": 1}
    with pytest.raises(ValueError):
        render_dashboard(payload, "<script>__PAYLOAD_JSON__</script>__PAYLOAD_JSON__")
    with pytest.raises(ValueError):
        render_dashboard(payload, "<script>no marker here</script>")


# -----------------------------------------------------------------------------
# 6. Determinism — two builds produce identical json.dumps strings
# -----------------------------------------------------------------------------
def test_build_pool_payload_is_deterministic():
    cfg = make_config()
    nav = _simple_nav(180)
    trades = pd.DataFrame(
        [
            {"date": nav.index[5], "symbol": "GLD", "side": "buy", "units": 3.0,
             "price": 150.0, "tc": 0.2, "realized_gain": 0.0},
            {"date": nav.index[5], "symbol": "IVV", "side": "buy", "units": 2.0,
             "price": 300.0, "tc": 0.3, "realized_gain": 0.0},
        ]
    )
    result = make_result(nav, trades=trades)
    panel = _simple_panel(["IVV", "GLD"], nav.index)
    bh = pd.Series(np.linspace(100_000, 115_000, len(nav)), index=nav.index)

    p1 = build_pool_payload(cfg, result, {"S&P_BH": bh}, panel)
    p2 = build_pool_payload(cfg, result, {"S&P_BH": bh}, panel)

    s1 = json.dumps(p1, sort_keys=True, separators=(",", ":"), allow_nan=False)
    s2 = json.dumps(p2, sort_keys=True, separators=(",", ":"), allow_nan=False)
    assert s1 == s2


# -----------------------------------------------------------------------------
# 7. Benchmarks absent -> bh / s6040 null, no crash
# -----------------------------------------------------------------------------
def test_build_pool_payload_without_benchmarks_is_null_not_crash():
    cfg = make_config()
    nav = _simple_nav(90)
    result = make_result(nav)
    panel = _simple_panel(["IVV"], nav.index)

    payload = build_pool_payload(cfg, result, {}, panel)

    assert payload["nav"]["bh"] is None
    assert payload["nav"]["s6040"] is None
    assert payload["metrics"]["bh"] is None
    assert payload["metrics"]["s6040"] is None
    assert payload["sub_periods"]["bh"] is None
    assert payload["sub_periods"]["s6040"] is None
    assert payload["yearly_returns"]["bh"] == [None] * len(payload["yearly_returns"]["years"])
    assert payload["yearly_returns"]["s6040"] == [None] * len(payload["yearly_returns"]["years"])
    _assert_json_strict(payload)


def test_build_pool_payload_empty_nav_no_crash():
    # Regression: build_pool_payload used to raise IndexError from
    # _yearly_returns_block indexing idx[0]/idx[-1] on an empty NAV series
    # (e.g. a zero-day backtest window) — every other block already guarded
    # emptiness, this one didn't. Fixed in scripts/build_dashboard.py.
    cfg = make_config()
    nav = pd.Series(dtype=float)
    result = make_result(nav)
    payload = build_pool_payload(cfg, result, {}, pd.DataFrame())
    assert payload["nav"] == {"dates": [], "strategy": [], "bh": None, "s6040": None}
    assert payload["summary"]["nav_final"] is None
    assert payload["yearly_returns"] == {
        "years": [], "strategy": [], "bh": [], "s6040": [], "partial_years": [],
    }
    _assert_json_strict(payload)
