"""Performance module tests — metrics, benchmarks, sub-periods, report. Offline only.

Adapted from xgb-hrp ``tests/test_performance.py`` (risk-monitor report cases
dropped) with new coverage per docs/PORTING.md §performance:
``compute_trades_per_year``, ``build_synthetic_6040_nav`` (hand-computed
values + an independent day-by-day re-walk), the synthetic-60/40 fallback in
``build_benchmark_navs``, the signal-rule header lines, and the GFC-row skip
for post-2010 windows (the EUR-pool case). ``load_benchmarks`` is
monkeypatched — no network.
"""
from __future__ import annotations

import ast
from dataclasses import fields
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import bonpere.performance as perf_mod
from bonpere.config import Config
from bonpere.executor import BacktestResult
from bonpere.performance import (
    SUB_PERIODS,
    PerformanceReport,
    build_benchmark_navs,
    build_buy_and_hold_nav,
    build_report,
    build_synthetic_6040_nav,
    compute_metrics,
    compute_trades_per_year,
    compute_turnover_annual,
    sub_period_metrics,
    write_report,
)


# -----------------------------------------------------------------------------
# Fixtures / helpers
# -----------------------------------------------------------------------------
def bdays(n: int, start: str = "2020-01-02") -> pd.DatetimeIndex:
    return pd.bdate_range(start, periods=n)


def linear_nav(start_val: float, end_val: float, n: int, start: str = "2020-01-02") -> pd.Series:
    return pd.Series(np.linspace(start_val, end_val, n), index=bdays(n, start))


def random_walk_panel(tickers, index: pd.DatetimeIndex, seed: int = 42) -> pd.DataFrame:
    """Deterministic random-walk price panel on the given index."""
    rng = np.random.default_rng(seed)
    return pd.DataFrame(
        {t: 100.0 * np.cumprod(1.0 + rng.normal(0.0003, 0.01, len(index))) for t in tickers},
        index=index,
    )


def make_config(**overrides) -> Config:
    defaults = dict(pool="us_proxy_lean", start_date="2020-01-02", end_date="2020-12-31")
    defaults.update(overrides)
    return Config(**defaults)


def make_result(nav: pd.Series, trades: pd.DataFrame | None = None, **overrides) -> BacktestResult:
    defaults = dict(
        nav=nav,
        weights=pd.DataFrame(),
        trades=trades if trades is not None else pd.DataFrame(),
        tax_history=pd.DataFrame(),
        total_tc=0.0,
        total_tax=0.0,
        final_carryforward=0.0,
    )
    defaults.update(overrides)
    return BacktestResult(**defaults)


# -----------------------------------------------------------------------------
# compute_metrics
# -----------------------------------------------------------------------------
def test_metrics_on_monotonic_up_nav():
    nav = linear_nav(100, 200, 252)  # ~100% over exactly 252 trading days
    m = compute_metrics(nav)
    assert m["n_days"] == 252
    assert m["cum_return"] == pytest.approx(1.0, abs=1e-9)
    assert m["cagr"] == pytest.approx(1.0, abs=1e-9)  # years == 1.0 exactly
    assert m["sharpe"] > 0
    assert m["ann_vol"] > 0
    assert m["mdd"] == pytest.approx(0.0, abs=1e-12)
    assert m["hit_rate"] == pytest.approx(1.0)  # every month positive
    # Source-faithful edges: no negative days → sortino denominator is 0 → 0.0;
    # mdd == 0 → calmar guarded to 0.0.
    assert m["sortino"] == 0.0
    assert m["calmar"] == 0.0


def test_metrics_capture_drawdown_and_negative_sharpe():
    idx = bdays(100)
    nav = pd.Series(
        np.concatenate([np.linspace(100, 150, 50), np.linspace(150, 90, 50)]), index=idx
    )
    m = compute_metrics(nav)
    assert m["mdd"] == pytest.approx((90 - 150) / 150, rel=1e-4)
    assert m["sharpe"] < 0  # net loss → negative Sharpe
    assert m["sortino"] < 0
    assert m["calmar"] < 0


def test_empty_and_single_point_nav_return_zero_metrics():
    expected_keys = {
        "n_days", "cum_return", "cagr", "ann_vol", "sharpe", "sortino",
        "mdd", "calmar", "hit_rate", "turnover_annual", "tax_drag", "tc_drag",
    }
    for nav in (pd.Series(dtype=float), pd.Series([100.0], index=bdays(1))):
        m = compute_metrics(nav)
        assert set(m) == expected_keys
        assert all(v == 0.0 for v in m.values())


def test_metrics_drop_nans_before_counting_days():
    nav = linear_nav(100, 120, 252)
    nav.iloc[[10, 50, 51]] = np.nan
    m = compute_metrics(nav)
    assert m["n_days"] == 249


def test_metrics_drags_and_turnover_passthrough():
    nav = linear_nav(100_000, 110_000, 252)
    m = compute_metrics(nav, total_tc=250.0, total_tax=500.0, turnover_annual=1.23)
    assert m["tc_drag"] == pytest.approx(250.0 / 100_000)
    assert m["tax_drag"] == pytest.approx(500.0 / 100_000)
    assert m["turnover_annual"] == pytest.approx(1.23)
    # Default: no turnover supplied → 0.0.
    assert compute_metrics(nav)["turnover_annual"] == 0.0


# -----------------------------------------------------------------------------
# compute_turnover_annual
# -----------------------------------------------------------------------------
def test_turnover_zero_when_no_trades_or_no_nav():
    nav = linear_nav(100, 110, 100)
    assert compute_turnover_annual(pd.DataFrame(), nav) == 0.0
    trades = pd.DataFrame({"units": [1.0], "price": [10.0]})
    assert compute_turnover_annual(trades, pd.Series(dtype=float)) == 0.0


def test_turnover_hand_computed_with_years_floor():
    # 100-day NAV → years = max(1.0, 100/252) = 1.0 (floored).
    nav = pd.Series(np.full(100, 100.0), index=bdays(100))
    trades = pd.DataFrame({"units": [2.0, -1.0], "price": [10.0, 30.0]})
    # Σ|units·price| = 20 + 30 = 50; mean_nav = 100 → 50/100/1.0 = 0.5.
    assert compute_turnover_annual(trades, nav) == pytest.approx(0.5)


def test_turnover_does_not_mutate_trades():
    nav = linear_nav(100, 110, 100)
    trades = pd.DataFrame({"units": [2.0], "price": [10.0]})
    compute_turnover_annual(trades, nav)
    assert "notional" not in trades.columns


# -----------------------------------------------------------------------------
# compute_trades_per_year
# -----------------------------------------------------------------------------
def test_trades_per_year_zero_on_empty_inputs():
    nav = linear_nav(100, 110, 100)
    assert compute_trades_per_year(pd.DataFrame(), nav) == 0.0
    trades = pd.DataFrame({"units": [1.0], "price": [10.0]})
    assert compute_trades_per_year(trades, pd.Series(dtype=float)) == 0.0


def test_trades_per_year_hand_computed():
    # 504 valid NAV days = exactly 2 years; 10 trade rows → 5.0/yr
    # (len(trades) / (n_days/252), per xgb-hrp scripts/compare_rules.py).
    nav = linear_nav(100, 120, 504)
    trades = pd.DataFrame({"units": np.ones(10), "price": np.full(10, 50.0)})
    assert compute_trades_per_year(trades, nav) == pytest.approx(5.0)


def test_trades_per_year_ignores_nav_nans():
    nav = linear_nav(100, 120, 514)
    nav.iloc[100:110] = np.nan  # 504 valid days remain
    trades = pd.DataFrame({"units": np.ones(10), "price": np.full(10, 50.0)})
    assert compute_trades_per_year(trades, nav) == pytest.approx(5.0)


# -----------------------------------------------------------------------------
# sub_period_metrics
# -----------------------------------------------------------------------------
def test_sub_periods_clip_to_window():
    nav = linear_nav(100, 110, 500)  # Jan 2020 → ~Dec 2021
    subs = sub_period_metrics(nav)
    assert "COVID" in subs
    assert "Post_COVID" in subs
    assert "GFC" not in subs  # NAV doesn't span 2007-2009
    assert "Recovery" not in subs
    assert "Late_Cycle" not in subs


def test_sub_periods_skip_gfc_for_2010_start():
    # EUR pools start 2010 — the GFC row must be skipped, not crashed on.
    nav = linear_nav(100, 130, 800, start="2010-01-04")  # 2010 → ~2013
    subs = sub_period_metrics(nav)
    assert "GFC" not in subs
    assert "Recovery" in subs


def test_sub_periods_skip_windows_shorter_than_5_days():
    # Only 3 business days fall in 2020 → the COVID window is skipped.
    nav = linear_nav(100, 105, 30, start="2020-12-29")
    subs = sub_period_metrics(nav)
    assert "COVID" not in subs
    assert "Post_COVID" in subs


def test_sub_periods_n_days_match_clipped_window():
    nav = linear_nav(100, 120, 252, start="2019-07-01")  # H2 2019 → mid 2020
    subs = sub_period_metrics(nav)
    start, end = SUB_PERIODS["Late_Cycle"]
    assert subs["Late_Cycle"]["n_days"] == len(nav.loc[start:end])


def test_sub_periods_rebase_window_to_one():
    # Drags divide by the window's START value; rebasing to 1.0 means the
    # kwargs pass through undivided — this fails if the rebase is dropped.
    nav = linear_nav(100_000, 120_000, 252)  # entirely within 2020
    subs = sub_period_metrics(nav, total_tax=0.02, total_tc=0.01)
    assert subs["COVID"]["tax_drag"] == pytest.approx(0.02)
    assert subs["COVID"]["tc_drag"] == pytest.approx(0.01)


# -----------------------------------------------------------------------------
# build_buy_and_hold_nav
# -----------------------------------------------------------------------------
def test_buy_and_hold_rebases_to_initial_capital():
    idx = bdays(5)
    prices = pd.DataFrame({"^GSPC": [100, 110, 105, 120, 130]}, index=idx)
    nav = build_buy_and_hold_nav(prices, "^GSPC", initial_capital=10_000)
    assert nav.iloc[0] == pytest.approx(10_000)
    assert nav.iloc[-1] == pytest.approx(10_000 * 1.30)
    assert nav.name == "^GSPC"


def test_buy_and_hold_missing_ticker_raises():
    prices = pd.DataFrame({"^GSPC": [100.0, 101.0]}, index=bdays(2))
    with pytest.raises(KeyError, match="VSMGX"):
        build_buy_and_hold_nav(prices, "VSMGX")


def test_buy_and_hold_all_nan_column_returns_empty():
    prices = pd.DataFrame({"^GSPC": [np.nan] * 4}, index=bdays(4))
    nav = build_buy_and_hold_nav(prices, "^GSPC")
    assert nav.empty
    assert nav.name == "^GSPC"


def test_buy_and_hold_starts_at_first_valid_price():
    idx = bdays(5)
    prices = pd.DataFrame({"X": [np.nan, np.nan, 50.0, 55.0, 60.0]}, index=idx)
    nav = build_buy_and_hold_nav(prices, "X", initial_capital=1_000.0)
    assert nav.index.equals(idx[2:])
    assert nav.iloc[0] == pytest.approx(1_000.0)
    assert nav.iloc[-1] == pytest.approx(1_000.0 * 60.0 / 50.0)


# -----------------------------------------------------------------------------
# build_synthetic_6040_nav
# -----------------------------------------------------------------------------
def _rewalk_6040(prices: pd.DataFrame, weights: dict[str, float], capital: float) -> pd.Series:
    """Independent day-by-day reference implementation (pure-Python holdings walk)."""
    tickers = sorted(weights)
    total = sum(weights.values())
    w = {t: weights[t] / total for t in tickers}
    p = prices[tickers].dropna()
    idx = p.index
    units = {t: capital * w[t] / p[t].iloc[0] for t in tickers}
    out = []
    for i, day in enumerate(idx):
        nav = sum(units[t] * p.at[day, t] for t in tickers)
        out.append(nav)
        last_of_month = (
            i == len(idx) - 1
            or idx[i + 1].month != day.month
            or idx[i + 1].year != day.year
        )
        if last_of_month:
            units = {t: nav * w[t] / p.at[day, t] for t in tickers}
    return pd.Series(out, index=idx)


def test_synthetic_6040_hand_computed_across_month_end():
    # A gains 10%/day, B flat; 50/50, rebalanced at the Jan 31 close.
    idx = pd.bdate_range("2020-01-30", periods=4)  # Jan 30, Jan 31, Feb 3, Feb 4
    prices = pd.DataFrame(
        {"A": [100.0, 110.0, 121.0, 133.1], "B": [100.0] * 4}, index=idx
    )
    nav = build_synthetic_6040_nav(prices, {"A": 0.5, "B": 0.5}, initial_capital=1_000.0)
    # Day 2: post-rebal units_A = 525/110 → 525·1.1 + 525 = 1102.5 (an
    # unrebalanced blend would sit at 1105 — proves the month-end reset ran).
    assert list(nav) == pytest.approx([1000.0, 1050.0, 1102.5, 1160.25])
    assert nav.name == "synthetic_6040"
    assert nav.index.equals(idx)


def test_synthetic_6040_matches_independent_rewalk():
    idx = pd.bdate_range("2020-01-02", "2020-09-30")
    panel = random_walk_panel(["AAA", "BBB", "CCC"], idx, seed=7)
    weights = {"CCC": 0.2, "AAA": 0.5, "BBB": 0.3}
    fast = build_synthetic_6040_nav(panel, weights, initial_capital=10_000.0)
    slow = _rewalk_6040(panel, weights, 10_000.0)
    assert fast.index.equals(slow.index)
    assert np.allclose(fast.to_numpy(), slow.to_numpy(), rtol=1e-10)


def test_synthetic_6040_single_ticker_equals_buy_and_hold():
    idx = pd.bdate_range("2020-01-02", "2020-06-30")
    panel = random_walk_panel(["AAA", "BBB"], idx, seed=3)
    synth = build_synthetic_6040_nav(panel, {"AAA": 1.0}, initial_capital=5_000.0)
    bh = build_buy_and_hold_nav(panel, "AAA", initial_capital=5_000.0)
    assert synth.index.equals(bh.index)
    assert np.allclose(synth.to_numpy(), bh.to_numpy(), rtol=1e-12)


def test_synthetic_6040_starts_at_initial_capital():
    panel = random_walk_panel(["AAA", "BBB"], bdays(60), seed=11)
    nav = build_synthetic_6040_nav(panel, {"AAA": 0.6, "BBB": 0.4}, initial_capital=42_000.0)
    assert nav.iloc[0] == pytest.approx(42_000.0)


def test_synthetic_6040_weights_renormalized_and_order_independent():
    panel = random_walk_panel(["AAA", "BBB"], bdays(90), seed=5)
    base = build_synthetic_6040_nav(panel, {"AAA": 0.6, "BBB": 0.4})
    scaled = build_synthetic_6040_nav(panel, {"AAA": 60.0, "BBB": 40.0})
    reordered = build_synthetic_6040_nav(panel, {"BBB": 0.4, "AAA": 0.6})
    pd.testing.assert_series_equal(base, scaled)
    pd.testing.assert_series_equal(base, reordered)  # sorted() determinism guard


def test_synthetic_6040_error_cases():
    panel = random_walk_panel(["AAA", "BBB"], bdays(30), seed=1)
    with pytest.raises(ValueError, match="Empty synthetic recipe"):
        build_synthetic_6040_nav(panel, {})
    with pytest.raises(KeyError, match="ZZZ"):
        build_synthetic_6040_nav(panel, {"AAA": 0.5, "ZZZ": 0.5})
    with pytest.raises(ValueError, match="positive"):
        build_synthetic_6040_nav(panel, {"AAA": 0.0})
    with pytest.raises(ValueError, match="positive"):
        build_synthetic_6040_nav(panel, {"AAA": 1.0, "BBB": -1.0})


def test_synthetic_6040_all_nan_recipe_column_returns_empty():
    panel = random_walk_panel(["AAA", "BBB"], bdays(30), seed=1)
    panel["BBB"] = np.nan
    nav = build_synthetic_6040_nav(panel, {"AAA": 0.5, "BBB": 0.5})
    assert nav.empty
    assert nav.name == "synthetic_6040"


# -----------------------------------------------------------------------------
# build_benchmark_navs — load_benchmarks monkeypatched, no network
# -----------------------------------------------------------------------------
def test_benchmark_navs_listed_funds_aligned_and_rebased(monkeypatch):
    cfg = make_config()  # us_proxy_lean → ^GSPC + VSMGX
    nav = linear_nav(100_000, 120_000, 252)
    bench = random_walk_panel(["^GSPC", "VSMGX"], nav.index[:-3], seed=9)  # short tail
    calls: list[tuple] = []

    def fake_load(config, *, force_refresh=False):
        calls.append((config.pool, force_refresh))
        return bench.copy()

    monkeypatch.setattr(perf_mod, "load_benchmarks", fake_load)
    out = build_benchmark_navs(cfg, nav, initial_capital=50_000.0, force_refresh=True)

    assert calls == [("us_proxy_lean", True)]
    assert set(out) == {"S&P_BH", "60_40"}  # xgb-hrp comparability keys
    for s in out.values():
        assert s.index.equals(nav.index)  # reindex + ffill covers the tail
        assert not s.isna().any()
        assert s.iloc[0] == pytest.approx(50_000.0)
    # ffill: the last 3 days repeat the last available bench price.
    assert out["S&P_BH"].iloc[-3:].nunique() == 1


def test_benchmark_navs_empty_bench_or_nav_returns_empty(monkeypatch):
    cfg = make_config()
    nav = linear_nav(100_000, 110_000, 100)
    monkeypatch.setattr(perf_mod, "load_benchmarks", lambda c, *, force_refresh=False: pd.DataFrame())
    assert build_benchmark_navs(cfg, nav) == {}

    bench = random_walk_panel(["^GSPC", "VSMGX"], nav.index)
    monkeypatch.setattr(perf_mod, "load_benchmarks", lambda c, *, force_refresh=False: bench)
    assert build_benchmark_navs(cfg, pd.Series(dtype=float)) == {}


def test_benchmark_navs_synthetic_6040_fallback_for_eur_pool(monkeypatch):
    cfg = make_config(pool="eur_ucits")  # benchmark_6040 is None → recipe fallback
    assert cfg.benchmark_6040 is None
    nav = linear_nav(100_000, 115_000, 252)
    recipe_tickers = ["EUNH.DE", "EUNL.DE"]
    prices = random_walk_panel(recipe_tickers + ["XEON.DE"], nav.index, seed=13)
    bench = prices[["EUNL.DE"]].copy()
    monkeypatch.setattr(perf_mod, "load_benchmarks", lambda c, *, force_refresh=False: bench.copy())

    out = build_benchmark_navs(cfg, nav, initial_capital=100_000.0, prices=prices)
    assert set(out) == {"S&P_BH", "60_40"}
    expected = build_synthetic_6040_nav(
        prices[recipe_tickers], {"EUNL.DE": 0.60, "EUNH.DE": 0.40}, 100_000.0
    )
    pd.testing.assert_series_equal(out["60_40"], expected)
    assert out["60_40"].iloc[0] == pytest.approx(100_000.0)


def test_benchmark_navs_no_synthetic_without_prices_or_recipe_ticker(monkeypatch):
    cfg = make_config(pool="eur_ucits")
    nav = linear_nav(100_000, 110_000, 100)
    bench = random_walk_panel(["EUNL.DE"], nav.index, seed=4)
    monkeypatch.setattr(perf_mod, "load_benchmarks", lambda c, *, force_refresh=False: bench.copy())

    # No prices panel supplied → no 60_40.
    out = build_benchmark_navs(cfg, nav)
    assert set(out) == {"S&P_BH"}

    # Prices panel missing a recipe ticker (EUNH.DE) → no 60_40 either.
    partial = random_walk_panel(["EUNL.DE", "XEON.DE"], nav.index, seed=4)
    out = build_benchmark_navs(cfg, nav, prices=partial)
    assert set(out) == {"S&P_BH"}


# -----------------------------------------------------------------------------
# PerformanceReport rendering
# -----------------------------------------------------------------------------
def test_report_header_has_signal_lines_and_no_retired_sections():
    cfg = make_config()
    nav = linear_nav(100_000, 110_000, 252)
    report = PerformanceReport(
        config=cfg,
        strategy_metrics=compute_metrics(nav),
        strategy_sub_periods=sub_period_metrics(nav),
        benchmark_metrics={"S&P_BH": compute_metrics(nav * 0.9)},
    )
    md = report.render_markdown()
    assert "# Pipeline Report — pool=`us_proxy_lean`" in md
    assert "- Window: `2020-01-02` → `2020-12-31`" in md
    assert "- Allocator: `ew` | rebalance `quarterly` | drift `0.2` | policy `flip_only`" in md
    assert (
        "- Signal rule: `ma200_adx` (adx_threshold=20.0, dwell_days=0, "
        "momentum_overlay=False)" in md
    )
    assert "Strategy" in md
    assert "S&P_BH" in md
    # Retired xgb-hrp sections must not survive the port.
    assert "Forecast rule" not in md
    assert "Risk monitor" not in md
    assert "bear" not in md.lower()


def test_report_dataclass_has_no_risk_events_field():
    names = {f.name for f in fields(PerformanceReport)}
    assert "risk_events" not in names
    assert names == {
        "config", "strategy_metrics", "strategy_sub_periods",
        "benchmark_metrics", "benchmark_sub_periods", "tax_history",
    }


def test_report_sub_period_table_uses_dash_for_uncovered_windows():
    cfg = make_config()
    report = PerformanceReport(
        config=cfg,
        strategy_metrics={},
        strategy_sub_periods={"COVID": {"sharpe": 1.0}, "Post_COVID": {"sharpe": 0.5}},
        benchmark_metrics={"S&P_BH": {}},
        benchmark_sub_periods={"S&P_BH": {"COVID": {"sharpe": 0.25}}},
    )
    md = report.render_markdown()
    assert "| Series | COVID | Post_COVID |" in md
    assert "| Strategy | +1.00 | +0.50 |" in md
    assert "| S&P_BH | +0.25 | — |" in md  # benchmark doesn't cover Post_COVID


def test_report_tax_section_rendering():
    cfg = make_config()
    tax_history = pd.DataFrame(
        [
            {"year": 2020, "net_realized": 1000.0, "applied_carryforward": 0.0,
             "tax_due": 314.0, "carryforward_outstanding": 0.0},
            {"year": 2021, "net_realized": -500.0, "applied_carryforward": 0.0,
             "tax_due": 0.0, "carryforward_outstanding": 500.0},
        ]
    )
    report = PerformanceReport(
        config=cfg,
        strategy_metrics={},
        strategy_sub_periods={},
        benchmark_metrics={},
        tax_history=tax_history,
    )
    md = report.render_markdown()
    assert "## Tax accruals (PFU 31.4%, AVCO basis, 10y carryforward)" in md
    assert "- Total tax paid: **$314**" in md
    assert "- Outstanding loss carryforward: $500" in md
    assert "| 2020 | $1,000 | $0 | $314 | $0 |" in md
    assert "| 2021 | $-500 | $0 | $0 | $500 |" in md


def test_report_omits_empty_sections():
    cfg = make_config()
    report = PerformanceReport(
        config=cfg, strategy_metrics={}, strategy_sub_periods={}, benchmark_metrics={}
    )
    md = report.render_markdown()
    assert "Sub-period" not in md
    assert "Tax accruals" not in md


# -----------------------------------------------------------------------------
# build_report + write_report
# -----------------------------------------------------------------------------
def test_build_report_composes_metrics_benchmarks_and_tax(monkeypatch):
    cfg = make_config()
    nav = linear_nav(100_000, 115_000, 252)
    trades = pd.DataFrame(
        {
            "date": [nav.index[10], nav.index[10], nav.index[50], nav.index[120]],
            "symbol": ["IVV", "GLD", "IVV", "SPTL"],
            "side": ["buy", "buy", "sell", "buy"],
            "units": [10.0, 5.0, -4.0, 8.0],
            "price": [300.0, 150.0, 310.0, 40.0],
        }
    )
    tax_history = pd.DataFrame(
        [{"year": 2020, "net_realized": 100.0, "applied_carryforward": 0.0,
          "tax_due": 31.4, "carryforward_outstanding": 0.0}]
    )
    result = make_result(
        nav, trades, tax_history=tax_history, total_tc=25.0, total_tax=31.4
    )
    bench = random_walk_panel(["^GSPC", "VSMGX"], nav.index, seed=21)
    monkeypatch.setattr(perf_mod, "load_benchmarks", lambda c, *, force_refresh=False: bench.copy())

    report = build_report(cfg, result, initial_capital=100_000.0)

    # trades/yr (SPEC §3 acceptance metric) is injected into strategy_metrics.
    assert report.strategy_metrics["trades_per_year"] == pytest.approx(4.0)  # 4 rows / 1 yr
    assert report.strategy_metrics["turnover_annual"] == pytest.approx(
        compute_turnover_annual(trades, nav)
    )
    assert report.strategy_metrics["tax_drag"] == pytest.approx(31.4 / 100_000)
    assert report.strategy_metrics["tc_drag"] == pytest.approx(25.0 / 100_000)
    assert set(report.benchmark_metrics) == {"S&P_BH", "60_40"}
    assert set(report.benchmark_sub_periods) == {"S&P_BH", "60_40"}
    assert report.tax_history is tax_history
    md = report.render_markdown()
    assert "S&P_BH" in md and "60_40" in md and "Tax accruals" in md


def test_build_report_eur_pool_synthetic_6040_via_prices_with_rf(monkeypatch):
    cfg = make_config(pool="eur_ucits")
    nav = linear_nav(100_000, 112_000, 252)
    prices = random_walk_panel(["EUNL.DE", "EUNH.DE", "XEON.DE"], nav.index, seed=17)
    bench = prices[["EUNL.DE"]].copy()
    monkeypatch.setattr(perf_mod, "load_benchmarks", lambda c, *, force_refresh=False: bench.copy())

    report = build_report(cfg, make_result(nav), prices_with_rf=prices)
    assert set(report.benchmark_metrics) == {"S&P_BH", "60_40"}


def test_build_report_2010_window_has_no_gfc_row(monkeypatch):
    # EUR-pool case: backtest starts 2010 → the GFC sub-period is skipped
    # everywhere (strategy + benchmarks), and rendering doesn't crash.
    cfg = make_config(pool="eur_ucits", start_date="2010-01-01", end_date="2013-12-31")
    nav = linear_nav(100_000, 130_000, 800, start="2010-01-04")
    bench = random_walk_panel(["EUNL.DE"], nav.index, seed=2)
    monkeypatch.setattr(perf_mod, "load_benchmarks", lambda c, *, force_refresh=False: bench.copy())

    report = build_report(cfg, make_result(nav))
    assert "GFC" not in report.strategy_sub_periods
    assert "Recovery" in report.strategy_sub_periods
    assert all("GFC" not in subs for subs in report.benchmark_sub_periods.values())
    assert "GFC" not in report.render_markdown()


def test_write_report_filename_and_content(tmp_path, monkeypatch):
    cfg = make_config()
    nav = linear_nav(100_000, 110_000, 100)
    report = PerformanceReport(
        config=cfg,
        strategy_metrics=compute_metrics(nav),
        strategy_sub_periods={},
        benchmark_metrics={},
    )
    out_dir = tmp_path / "reports" / "nested"  # must be created by write_report
    path = write_report(report, out_dir)
    assert path.parent == out_dir
    assert path.name == "report_us_proxy_lean_2020-01-02_2020-12-31_v1.md"
    assert path.read_text() == report.render_markdown()


# -----------------------------------------------------------------------------
# Port hygiene — public surface + no banned imports/symbols survive
# -----------------------------------------------------------------------------
def test_public_api_surface():
    assert sorted(perf_mod.__all__) == [
        "PerformanceReport",
        "SUB_PERIODS",
        "build_benchmark_navs",
        "build_buy_and_hold_nav",
        "build_report",
        "build_synthetic_6040_nav",
        "compute_metrics",
        "compute_trades_per_year",
        "compute_turnover_annual",
        "sub_period_metrics",
        "write_report",
    ]


def test_sharpe_raw_returns_caveat_comment_retained():
    # PORTING.md: "KEEP the known caveat comment that Sharpe uses raw returns".
    source = Path(perf_mod.__file__).read_text()
    assert "raw returns" in source.lower()


def test_no_banned_imports_or_symbols_in_source():
    """No pipeline/vendor/XGB/JM/risk-monitor code may survive the port."""
    source = Path(perf_mod.__file__).read_text()
    tree = ast.parse(source)
    allowed_roots = {
        "__future__", "dataclasses", "datetime", "pathlib",
        "numpy", "pandas", "bonpere",
    }
    identifiers: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in allowed_roots, alias.name
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            assert node.module.split(".")[0] in allowed_roots, node.module
        # Collect code identifiers (docstrings may mention xgb-hrp provenance;
        # the contract bans surviving CODE, not commentary).
        if isinstance(node, ast.Name):
            identifiers.add(node.id)
        elif isinstance(node, ast.Attribute):
            identifiers.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            identifiers.add(node.name)
        elif isinstance(node, ast.arg):
            identifiers.add(node.arg)
    banned = (
        "p_bull", "p_bear", "xgb", "jump", "regime", "risk_monitor",
        "risk_event", "forecast", "fred", "vendor",
    )
    for name in sorted(identifiers):
        low = name.lower()
        for b in banned:
            assert b not in low, f"banned symbol {b!r} survived the port as {name!r}"
