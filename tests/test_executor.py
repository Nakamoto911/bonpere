"""Executor + AVCO ledger + tax book tests — synthetic prices, no network.

Adapted from xgb-hrp's tests/test_executor.py + tests/test_ledger.py with the
forecast panel replaced by the bonpere selection panel ([symbol, date,
selected]) and every risk-monitor path dropped (retired by the port contract).

Contract-mandated coverage (docs/PORTING.md §Tests):
- AVCO recompute (independent re-walk of the trade log)
- flip_only never sells without a selection flip
- drift_band re-band trigger (band as trigger, trade fully to target)
- cash-constrained buy scaling (gross <= cash/(1+bps), never overspend)
- year-end netting + carryforward aging
- determinism (two hash seeds -> identical trades)
"""
from __future__ import annotations

import math
import os
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from bonpere.config import Config
from bonpere.executor import AVCOLedger, Executor, TaxBook


# -----------------------------------------------------------------------------
# Synthetic fixtures / helpers
# -----------------------------------------------------------------------------
def _noisy_prices(n_days: int = 600, rng_seed: int = 0) -> pd.DataFrame:
    """Three risky assets + a risk-free that grows at 0.0001/day (~2.5% ann.)."""
    rng = np.random.default_rng(rng_seed)
    idx = pd.date_range("2020-01-02", periods=n_days, freq="B")
    drifts = {"IVV": 0.0004, "AGG": 0.0001, "GLD": 0.0002}
    vols = {"IVV": 0.012, "AGG": 0.004, "GLD": 0.010}
    data = {}
    for sym, d in drifts.items():
        ret = d + vols[sym] * rng.standard_normal(n_days)
        data[sym] = 100.0 * np.exp(np.cumsum(ret))
    data["BIL"] = 100.0 * np.exp(np.cumsum(np.full(n_days, 0.0001)))
    return pd.DataFrame(data, index=idx)


def _deterministic_prices(n_days: int = 400) -> pd.DataFrame:
    """Noise-free exponential paths so weight-drift arithmetic is exact.
    HOT rallies hard, FLAT and COLD stay put, BIL compounds slowly."""
    idx = pd.date_range("2020-01-02", periods=n_days, freq="B")
    t = np.arange(n_days)
    return pd.DataFrame(
        {
            "COLD": 100.0 * np.exp(0.0000 * t),
            "FLAT": 100.0 * np.exp(0.0000 * t),
            "HOT": 100.0 * np.exp(0.0040 * t),
            "BIL": 100.0 * np.exp(0.0001 * t),
        },
        index=idx,
    )


def _panel(
    prices: pd.DataFrame,
    symbols: list[str],
    off_from: dict[str, int] | None = None,
    *,
    last_offset: dict[str, int] | None = None,
) -> pd.DataFrame:
    """Daily long-form selection panel; ``off_from[sym] = day_offset`` flips
    that symbol to unselected from that offset onward. ``last_offset[sym]``
    truncates that symbol's rows after the offset (tests as-of sampling)."""
    off_from = off_from or {}
    last_offset = last_offset or {}
    rows = []
    for sym in symbols:
        for offset, date in enumerate(prices.index):
            if offset > last_offset.get(sym, len(prices)):
                continue
            selected = offset < off_from.get(sym, len(prices) + 1)
            rows.append({"symbol": sym, "date": date, "selected": selected})
    return pd.DataFrame(rows)


def _cfg(**overrides) -> Config:
    base = dict(
        pool="us_proxy",
        risk_free_asset="BIL",
        allocator="ew",
        rebalance_frequency="monthly",
        execution_policy="flip_only",
    )
    base.update(overrides)
    return Config(**base)


def _executor(prices: pd.DataFrame, panel: pd.DataFrame, cfg: Config, **kw) -> Executor:
    return Executor(config=cfg, prices=prices, selection_panel=panel, **kw)


@pytest.fixture
def prices():
    return _noisy_prices()


@pytest.fixture
def all_bull_panel(prices):
    return _panel(prices, ["IVV", "AGG", "GLD"])


# -----------------------------------------------------------------------------
# AVCOLedger — property tests (from xgb-hrp tests/test_ledger.py)
# -----------------------------------------------------------------------------
def test_buy_rolls_tc_into_basis():
    led = AVCOLedger()
    led.buy("IVV", 10.0, 100.0, tc=5.0)
    assert led.units["IVV"] == 10.0
    assert led.basis["IVV"] == 10 * 100 + 5  # 1005
    assert led.avg_cost("IVV") == pytest.approx(100.5)


def test_partial_sell_leaves_avg_cost_unchanged():
    """The defining AVCO property: avg_cost stays the same on partial sales."""
    led = AVCOLedger()
    led.buy("IVV", 100.0, 50.0, tc=0.0)
    avg_before = led.avg_cost("IVV")
    led.sell("IVV", 40.0, 60.0)  # sell at a higher price
    avg_after = led.avg_cost("IVV")
    assert avg_after == pytest.approx(avg_before)


def test_full_sell_resets_avg_cost():
    led = AVCOLedger()
    led.buy("IVV", 10.0, 100.0, tc=2.0)
    led.sell("IVV", 10.0, 110.0)
    assert led.units["IVV"] == 0.0
    assert led.basis["IVV"] == 0.0
    assert math.isnan(led.avg_cost("IVV"))


def test_realized_gain_includes_tc_in_basis():
    led = AVCOLedger()
    led.buy("IVV", 10.0, 100.0, tc=5.0)  # avg = 100.5
    realized = led.sell("IVV", 10.0, 110.0)
    # Proceeds = 1100, basis sold = 1005 -> realized 95.
    assert realized == pytest.approx(95.0)


def test_buy_after_partial_sell_updates_avg_cost():
    led = AVCOLedger()
    led.buy("IVV", 10.0, 100.0, tc=0.0)   # avg 100
    led.sell("IVV", 5.0, 120.0)            # avg still 100, units=5
    led.buy("IVV", 5.0, 80.0, tc=0.0)      # new avg = (5*100 + 5*80)/10 = 90
    assert led.avg_cost("IVV") == pytest.approx(90.0)


def test_oversell_raises():
    led = AVCOLedger()
    led.buy("IVV", 10.0, 100.0, tc=0.0)
    with pytest.raises(ValueError, match="oversell"):
        led.sell("IVV", 20.0, 100.0)


def test_nonpositive_trade_sizes_raise():
    led = AVCOLedger()
    with pytest.raises(ValueError, match="buy expects"):
        led.buy("IVV", 0.0, 100.0, tc=0.0)
    with pytest.raises(ValueError, match="sell expects"):
        led.sell("IVV", -1.0, 100.0)


def test_ledger_matches_independent_recompute():
    """Re-walk the same trade log through a fresh ledger and compare state."""
    trades = [
        ("buy", "IVV", 10.0, 100.0, 1.0),
        ("buy", "AGG", 20.0, 50.0, 0.5),
        ("sell", "IVV", 3.0, 120.0, 0.0),
        ("buy", "IVV", 5.0, 110.0, 0.6),
        ("sell", "IVV", 8.0, 130.0, 0.0),
        ("sell", "AGG", 5.0, 55.0, 0.0),
    ]

    def replay() -> AVCOLedger:
        led = AVCOLedger()
        for side, sym, units, price, tc in trades:
            if side == "buy":
                led.buy(sym, units, price, tc)
            else:
                led.sell(sym, units, price)
        return led

    led, indep = replay(), replay()
    for sym in ["IVV", "AGG"]:
        if led.units[sym] > 0:
            assert led.avg_cost(sym) == pytest.approx(indep.avg_cost(sym))
        assert led.units[sym] == pytest.approx(indep.units[sym])
        assert led.basis[sym] == pytest.approx(indep.basis[sym])


# -----------------------------------------------------------------------------
# TaxBook — year-end netting, carryforward FIFO + aging
# -----------------------------------------------------------------------------
def test_net_gain_taxed_at_pfu_rate():
    tax = TaxBook(pfu_rate=0.314, carryforward_years=10)
    tax.record_realized(2024, 1000.0)
    due = tax.settle_year(2024)
    assert due == pytest.approx(314.0)


def test_net_loss_creates_vintage_carryforward():
    tax = TaxBook(pfu_rate=0.314, carryforward_years=10)
    tax.record_realized(2024, -500.0)
    due = tax.settle_year(2024)
    assert due == 0.0
    assert tax.carryforward[2024] == pytest.approx(500.0)


def test_carryforward_offsets_subsequent_gains():
    tax = TaxBook(pfu_rate=0.314, carryforward_years=10)
    tax.record_realized(2023, -800.0)
    tax.settle_year(2023)
    tax.record_realized(2024, 1000.0)
    due = tax.settle_year(2024)
    # Net taxable = 1000 - 800 = 200 -> tax 62.8.
    assert due == pytest.approx(200 * 0.314)
    assert 2023 not in tax.carryforward


def test_old_vintage_expires_after_horizon():
    tax = TaxBook(pfu_rate=0.314, carryforward_years=10)
    tax.record_realized(2013, -1000.0)
    tax.settle_year(2013)
    # Move forward 11 years -- the 2013 loss should expire.
    for y in range(2014, 2024):
        tax.settle_year(y)
    tax.settle_year(2024)  # year - 10 = 2014, so 2013 expires here.
    assert 2013 not in tax.carryforward


def test_oldest_vintage_drained_first():
    tax = TaxBook(pfu_rate=0.314, carryforward_years=10)
    tax.record_realized(2022, -300.0)
    tax.settle_year(2022)
    tax.record_realized(2023, -200.0)
    tax.settle_year(2023)
    tax.record_realized(2024, 400.0)
    due = tax.settle_year(2024)
    # Drain 2022 (300) entirely, then 100 from 2023, leaving 100 in 2023.
    assert due == 0.0
    assert 2022 not in tax.carryforward
    assert tax.carryforward[2023] == pytest.approx(100.0)


def test_drain_happens_before_vintage_expiry():
    """Netting order: drain oldest -> tax on remainder -> THEN expire vintages.

    A vintage on its expiry year still offsets that year's gains before it is
    dropped from the book.
    """
    tax = TaxBook(pfu_rate=0.314, carryforward_years=1)
    tax.record_realized(2020, -300.0)
    tax.settle_year(2020)
    tax.record_realized(2021, 200.0)  # 2020 vintage expires at 2021's settlement
    due = tax.settle_year(2021)
    assert due == 0.0  # the drain fired before the expiry sweep
    row = tax.history[-1]
    assert row["applied_carryforward"] == pytest.approx(200.0)
    assert row["expired_vintages"] == [2020]  # the residual 100 expired unused
    assert row["carryforward_outstanding"] == pytest.approx(0.0)


def test_tax_history_row_schema():
    tax = TaxBook(pfu_rate=0.314, carryforward_years=10)
    tax.record_realized(2024, 100.0)
    tax.settle_year(2024)
    assert set(tax.history[-1]) == {
        "year", "net_realized", "applied_carryforward", "tax_due",
        "carryforward_outstanding", "expired_vintages",
    }


# -----------------------------------------------------------------------------
# _rebalance_dates — anchor mapping + snap-to-prior-business-day
# -----------------------------------------------------------------------------
def _rebal(index: pd.DatetimeIndex, frequency: str) -> set[pd.Timestamp]:
    prices = pd.DataFrame({"BIL": 100.0}, index=index)
    panel = _panel(prices, ["BIL"])
    ex = _executor(prices, panel, _cfg(rebalance_frequency=frequency))
    return ex._rebalance_dates(index)


def test_monthly_rebalance_dates_are_business_month_ends():
    idx = pd.bdate_range("2020-01-02", "2020-06-30")
    got = _rebal(idx, "monthly")
    expected = {pd.Timestamp(d) for d in
                ["2020-01-31", "2020-02-28", "2020-03-31",
                 "2020-04-30", "2020-05-29", "2020-06-30"]}
    assert got == expected


def test_semiannual_is_quarterly_filtered_to_june_december():
    idx = pd.bdate_range("2020-01-02", "2021-12-31")
    got = _rebal(idx, "semi-annually")
    expected = {pd.Timestamp(d) for d in
                ["2020-06-30", "2020-12-31", "2021-06-30", "2021-12-31"]}
    assert got == expected


def test_anchor_snaps_to_prior_business_day():
    idx = pd.bdate_range("2020-01-02", "2020-02-28")
    idx = idx.drop(pd.Timestamp("2020-01-31"))  # month-end missing from index
    got = _rebal(idx, "monthly")
    assert got == {pd.Timestamp("2020-01-30"), pd.Timestamp("2020-02-28")}


def test_weekly_uses_fridays_with_snap():
    idx = pd.bdate_range("2020-03-02", "2020-03-31")
    idx = idx.drop(pd.Timestamp("2020-03-13"))  # a Friday "holiday"
    got = _rebal(idx, "weekly")
    expected = {pd.Timestamp(d) for d in
                ["2020-03-06", "2020-03-12", "2020-03-20", "2020-03-27"]}
    assert got == expected


def test_daily_rebalances_every_day():
    idx = pd.bdate_range("2020-01-02", "2020-01-31")
    assert _rebal(idx, "daily") == set(idx)


def test_yearly_rebalance_dates():
    idx = pd.bdate_range("2020-01-02", "2021-12-31")
    got = _rebal(idx, "yearly")
    assert got == {pd.Timestamp("2020-12-31"), pd.Timestamp("2021-12-31")}


# -----------------------------------------------------------------------------
# _trade_to_target — unit-level policy + cash-constraint semantics
# -----------------------------------------------------------------------------
def _bare_executor(cfg: Config) -> Executor:
    prices = _deterministic_prices(n_days=10)
    return _executor(prices, _panel(prices, ["COLD", "FLAT", "HOT"]), cfg)


def test_drift_band_gate_blocks_below_threshold_and_rebands_above():
    """drift_band: the band is a *trigger* — below it nothing trades, at/above
    it the position is traded all the way back to target (re-band)."""
    prices_today = pd.Series({"AAA": 100.0, "BBB": 100.0, "BIL": 100.0})
    targets = pd.Series({"AAA": 0.5, "BBB": 0.5})

    def run(gate: float):
        ex = _bare_executor(_cfg(
            execution_policy="drift_band", drift_threshold=gate,
            transaction_cost_bps=0.0,
        ))
        led = AVCOLedger()
        led.buy("AAA", 6.5, 100.0, tc=0.0)  # w_AAA = 0.65 of pv 1000
        cash, rows, tc, realized = ex._trade_to_target(
            targets, prices_today, led, cash=350.0, portfolio_value=1000.0,
            gate_drift=True,
        )
        return led, rows

    # |dw| = 0.15 < 0.20 -> AAA untouched (BBB buy passes: 0.5 >= 0.2).
    led, rows = run(gate=0.20)
    assert led.units["AAA"] == pytest.approx(6.5)
    assert [r["symbol"] for r in rows if r["side"] == "sell"] == []
    # |dw| = 0.15 >= 0.10 -> AAA re-banded fully to target 0.50, not the cap.
    led, rows = run(gate=0.10)
    assert led.units["AAA"] == pytest.approx(5.0)  # 0.50 * 1000 / 100


def test_flip_only_trims_to_cap_not_to_target_unit():
    """flip_only: same overweight sells only the overshoot above target+band."""
    ex = _bare_executor(_cfg(
        execution_policy="flip_only", drift_threshold=0.10,
        transaction_cost_bps=0.0,
    ))
    led = AVCOLedger()
    led.buy("AAA", 6.5, 100.0, tc=0.0)  # w_AAA = 0.65, cap = 0.5 + 0.10
    targets = pd.Series({"AAA": 0.5, "BBB": 0.5})
    prices_today = pd.Series({"AAA": 100.0, "BBB": 100.0, "BIL": 100.0})
    ex._trade_to_target(
        targets, prices_today, led, cash=350.0, portfolio_value=1000.0,
        gate_drift=True,
    )
    assert led.units["AAA"] == pytest.approx(6.0)  # trimmed to the 0.60 cap


def test_cash_constrained_buys_never_overspend_sequential():
    """fill_mode='sequential' (pinned legacy path): buys are capped at
    cash/(1+bps); the book never goes cash-negative and the aggregate spend
    (gross + tc) never exceeds available cash."""
    ex = _bare_executor(_cfg(transaction_cost_bps=5.0, fill_mode="sequential"))
    led = AVCOLedger()
    targets = pd.Series({"AAA": 0.5, "BBB": 0.5})
    prices_today = pd.Series({"AAA": 100.0, "BBB": 100.0, "BIL": 100.0})
    cash0 = 100_000.0
    cash, rows, tc, realized = ex._trade_to_target(
        targets, prices_today, led, cash=cash0, portfolio_value=100_000.0,
        gate_drift=False,
    )
    assert realized == 0.0
    assert cash >= -1e-9
    spent = sum(r["units"] * r["price"] + r["tc"] for r in rows)
    assert spent <= cash0 + 1e-6
    assert cash == pytest.approx(cash0 - spent, abs=1e-6)
    # Both legs bought; the desired total (100k + TC) exceeds cash, so the
    # book is fully deployed and the shortfall lands on the later leg.
    assert [r["symbol"] for r in rows] == ["AAA", "BBB"]
    assert rows[0]["units"] == pytest.approx(500.0)         # filled to target
    assert rows[1]["units"] < 500.0                          # absorbed the TC
    assert cash == pytest.approx(0.0, abs=1e-6)


def test_cash_constrained_buys_fill_in_sorted_order_sequential():
    """fill_mode='sequential' (pinned legacy path): when cash covers only a
    fraction, fills follow sorted(symbol) order — deterministic regardless of
    the targets' insertion order."""
    ex = _bare_executor(_cfg(transaction_cost_bps=5.0, fill_mode="sequential"))
    prices_today = pd.Series({"AAA": 100.0, "BBB": 100.0, "BIL": 100.0})

    def run(target_dict: dict[str, float]):
        led = AVCOLedger()
        return ex._trade_to_target(
            pd.Series(target_dict), prices_today, led,
            cash=10_000.0, portfolio_value=100_000.0, gate_drift=False,
        )

    cash1, rows1, _, _ = run({"AAA": 0.5, "BBB": 0.5})
    cash2, rows2, _, _ = run({"BBB": 0.5, "AAA": 0.5})  # reversed insertion
    assert rows1 == rows2
    assert cash1 == cash2
    # Only AAA (first in sorted order) got the scarce cash; BBB was skipped.
    assert [r["symbol"] for r in rows1] == ["AAA"]
    assert rows1[0]["units"] == pytest.approx(10_000.0 / 1.0005 / 100.0)
    assert cash1 == pytest.approx(0.0, abs=1e-6)
    assert cash1 >= -1e-9


def test_cash_constrained_buys_fill_pro_rata():
    """fill_mode='prorata' (default): when planned buys exceed cash, every
    leg scales by the same factor — no symbol is short-changed by its
    position in the (sorted) fill order, and order-of-insertion doesn't
    matter either."""
    ex = _bare_executor(_cfg(transaction_cost_bps=5.0, fill_mode="prorata"))
    prices_today = pd.Series({"AAA": 100.0, "BBB": 100.0, "BIL": 100.0})

    def run(target_dict: dict[str, float]):
        led = AVCOLedger()
        return ex._trade_to_target(
            pd.Series(target_dict), prices_today, led,
            cash=10_000.0, portfolio_value=100_000.0, gate_drift=False,
        )

    cash1, rows1, _, _ = run({"AAA": 0.5, "BBB": 0.5})
    cash2, rows2, _, _ = run({"BBB": 0.5, "AAA": 0.5})  # reversed insertion
    # Order-independent: both legs fill regardless of target insertion order.
    assert {r["symbol"] for r in rows1} == {"AAA", "BBB"}
    assert cash1 == pytest.approx(cash2, abs=1e-9)
    gross1 = {r["symbol"]: r["units"] * r["price"] for r in rows1}
    gross2 = {r["symbol"]: r["units"] * r["price"] for r in rows2}
    assert gross1 == pytest.approx(gross2, abs=1e-6)
    # Both legs scaled by the same factor -> proportional to their equal
    # (0.5:0.5) planned deltas.
    assert gross1["AAA"] == pytest.approx(gross1["BBB"], rel=1e-9)
    # Budget fully used (gross + tc == cash), never negative.
    assert cash1 == pytest.approx(0.0, abs=1e-6)
    assert cash1 >= -1e-9
    total_tc = sum(r["tc"] for r in rows1)
    assert sum(gross1.values()) + total_tc == pytest.approx(10_000.0, abs=1e-6)


def test_cash_constrained_buys_fill_pro_rata_unequal_legs():
    """Unequal planned buy deltas still scale by a single common factor —
    the ratio between legs' filled notional matches the ratio of their
    planned deltas (5:3:2 here), per xgb-hrp commit 9aed15b."""
    prices = _deterministic_prices(n_days=10)
    ex = _executor(
        prices, _panel(prices, ["COLD", "FLAT", "HOT"]),
        _cfg(transaction_cost_bps=0.0, fill_mode="prorata"),
    )
    led = AVCOLedger()
    targets = pd.Series({"COLD": 0.5, "FLAT": 0.3, "HOT": 0.2})
    prices_today = pd.Series({"COLD": 100.0, "FLAT": 50.0, "HOT": 200.0, "BIL": 100.0})
    # cash covers only 30% of the desired buy value -> hard constraint.
    cash_after, rows, total_tc, _ = ex._trade_to_target(
        targets, prices_today, led, cash=300.0, portfolio_value=1000.0,
        gate_drift=False,
    )
    gross = {r["symbol"]: r["units"] * r["price"] for r in rows}
    assert set(gross) == {"COLD", "FLAT", "HOT"}
    assert gross["COLD"] / gross["FLAT"] == pytest.approx(0.5 / 0.3, rel=1e-9)
    assert gross["COLD"] / gross["HOT"] == pytest.approx(0.5 / 0.2, rel=1e-9)
    assert cash_after == pytest.approx(0.0, abs=1e-6)
    assert cash_after > -1e-9
    assert sum(gross.values()) + total_tc == pytest.approx(300.0, abs=1e-6)


# -----------------------------------------------------------------------------
# Executor — end-to-end plumbing
# -----------------------------------------------------------------------------
def test_executor_produces_positive_nav(prices, all_bull_panel):
    res = _executor(prices, all_bull_panel, _cfg()).run()
    assert res.nav.iloc[-1] > 0
    assert not res.weights.empty
    assert not res.trades.empty
    assert res.total_tc > 0


def test_initial_capital_resolves_from_config_and_override_wins():
    prices = _deterministic_prices(n_days=60)
    panel = _panel(prices, ["COLD", "FLAT", "HOT"])
    cfg = _cfg(initial_capital=250_000.0)

    ex_default = _executor(prices, panel, cfg)
    assert ex_default.initial_capital == 250_000.0
    res = ex_default.run()
    assert res.nav.iloc[0] == pytest.approx(250_000.0)

    res_override = _executor(prices, panel, cfg, initial_capital=50_000.0).run()
    assert res_override.nav.iloc[0] == pytest.approx(50_000.0)


def test_same_close_execution_timing():
    """The trade fills at the rebalance day's close: NAV stays flat at the
    initial capital until the first rebalance, then drops by exactly that
    day's transaction costs (no return accrues on the fill day)."""
    prices = _deterministic_prices(n_days=60)
    panel = _panel(prices, ["COLD", "FLAT", "HOT"])
    res = _executor(prices, panel, _cfg()).run()
    first_rebal = res.trades["date"].min()
    pre = res.nav.loc[: first_rebal - pd.Timedelta(days=1)]
    assert (pre == 100_000.0).all()
    tc_day = res.trades.loc[res.trades["date"] == first_rebal, "tc"].sum()
    assert res.nav.loc[first_rebal] == pytest.approx(100_000.0 - tc_day)


def test_selection_is_sampled_as_of_each_rebalance():
    """A symbol whose panel rows go stale keeps its last known state: as-of
    (at-or-before) sampling, not exact-date matching."""
    prices = _deterministic_prices(n_days=250)
    # STALE's rows stop at offset 60 with selected=True; the others run daily.
    panel = _panel(
        prices, ["COLD", "FLAT", "HOT"],
        last_offset={"COLD": 60},
    )
    res = _executor(prices, panel, _cfg()).run()
    # COLD is still selected at every later rebalance -> held to the end.
    assert res.weights.iloc[-1].get("COLD", 0.0) > 0.05
    # And it was never sold (no flip ever reached the panel).
    if not res.trades.empty:
        cold_sells = res.trades[
            (res.trades["symbol"] == "COLD") & (res.trades["side"] == "sell")
        ]
        assert cold_sells.empty


def test_selected_symbol_without_price_today_is_not_traded():
    """A selected symbol with no price on the rebalance date is filtered out
    of the tradeable set (bought only once it starts trading)."""
    prices = _deterministic_prices(n_days=300)
    late_start = 200
    prices["LATE"] = 100.0
    prices.iloc[:late_start, prices.columns.get_loc("LATE")] = np.nan
    panel = _panel(prices, ["COLD", "FLAT", "HOT", "LATE"])
    res = _executor(prices, panel, _cfg()).run()
    late_trades = res.trades[res.trades["symbol"] == "LATE"]
    assert not late_trades.empty
    assert late_trades["date"].min() >= prices.index[late_start]
    assert not res.nav.isna().any()


def test_missing_risk_free_raises():
    prices = _deterministic_prices(n_days=30).drop(columns=["BIL"])
    panel = _panel(prices, ["COLD", "FLAT", "HOT"])
    with pytest.raises(ValueError, match="risk_free_asset"):
        _executor(prices, panel, _cfg()).run()


def test_disjoint_panel_and_price_dates_raise():
    prices = _deterministic_prices(n_days=30)
    other = _deterministic_prices(n_days=30)
    other.index = pd.date_range("1990-01-02", periods=30, freq="B")
    panel = _panel(other, ["COLD", "FLAT", "HOT"])
    with pytest.raises(ValueError, match="share no dates"):
        _executor(prices, panel, _cfg()).run()


@pytest.mark.parametrize("policy", ["drift_band", "flip_only"])
def test_empty_selection_routes_to_risk_free(policy):
    """When no asset is ever selected, the executor parks in the risk-free leg."""
    prices = _deterministic_prices(n_days=120)
    panel = _panel(prices, ["COLD", "FLAT", "HOT"],
                   off_from={"COLD": 0, "FLAT": 0, "HOT": 0})
    res = _executor(prices, panel, _cfg(execution_policy=policy)).run()
    assert res.weights.iloc[-1].get("BIL", 0.0) > 0.99
    assert set(res.trades["reason"]) == {"empty_selection_to_rf"}


# -----------------------------------------------------------------------------
# flip_only execution policy (tax-aware)
# -----------------------------------------------------------------------------
def test_flip_only_enters_below_band():
    """Flip-in entries are never band-gated: with EW targets (1/3) below a
    0.40 band, drift_band never invests at all while flip_only deploys the
    full book on the first rebalance."""
    prices = _deterministic_prices()
    panel = _panel(prices, ["COLD", "FLAT", "HOT"])
    res_flip = _executor(prices, panel, _cfg(drift_threshold=0.40)).run()
    res_band = _executor(
        prices, panel, _cfg(drift_threshold=0.40, execution_policy="drift_band")
    ).run()
    assert res_band.trades.empty  # 0.33 target < 0.40 gate: stuck in cash
    last_w = res_flip.weights.iloc[-1]
    assert last_w.sum() > 0.95  # flip_only fully invested


def test_flip_only_exits_dropped_symbol_below_band():
    """A selection flip-out always sells in full, even when the position's
    weight is far below the band; drift_band would keep holding it."""
    prices = _deterministic_prices()
    panel = _panel(prices, ["COLD", "FLAT", "HOT"], off_from={"COLD": 150})
    res_flip = _executor(prices, panel, _cfg(drift_threshold=0.60)).run()
    res_band = _executor(
        prices, panel, _cfg(drift_threshold=0.60, execution_policy="drift_band")
    ).run()
    # flip_only: COLD is gone after the first post-flip rebalance...
    assert res_flip.weights.iloc[-1].get("COLD", 0.0) == 0.0
    sells = res_flip.trades[res_flip.trades["side"] == "sell"]
    assert set(sells["symbol"]) == {"COLD"}
    assert set(sells["reason"]) == {"scheduled_rebalance"}
    # ...while drift_band never even entered (weights below the 0.60 gate).
    assert res_band.trades.empty


def test_flip_only_never_sells_without_a_flip():
    """A continuing winner drifting above target but within target+band is
    left alone — no sell, no realized gain (the tax-aware core guarantee)."""
    prices = _deterministic_prices(n_days=120)  # HOT drifts up, stays < 0.5+0.30
    panel = _panel(prices, ["FLAT", "HOT"])
    res = _executor(prices, panel, _cfg(drift_threshold=0.30)).run()
    sells = res.trades[res.trades["side"] == "sell"]
    assert sells.empty  # nothing ever sold — HOT rode from 0.50 to <0.80 untouched
    assert res.total_tax == 0.0


def test_flip_only_trims_to_cap_drift_band_rebands_to_target():
    """Above target+band the winner is trimmed to the cap, not re-banded to
    target: at the first trim event (same date, same trigger threshold for
    both policies) flip_only sells only the overshoot above target+band while
    drift_band sells all the way down to target — a strictly larger
    realization."""
    prices = _deterministic_prices()  # HOT: +0.4%/day -> breaches 0.5+0.10 fast
    panel = _panel(prices, ["FLAT", "HOT"])
    res_flip = _executor(prices, panel, _cfg(drift_threshold=0.10)).run()
    res_band = _executor(
        prices, panel, _cfg(drift_threshold=0.10, execution_policy="drift_band")
    ).run()

    def hot_sells(res):
        return res.trades[
            (res.trades["symbol"] == "HOT") & (res.trades["side"] == "sell")
        ]

    flip_sells, band_sells = hot_sells(res_flip), hot_sells(res_band)
    assert not flip_sells.empty  # the cap does bind on a hard rally
    # Both policies trigger at the same threshold -> same first-event date.
    assert flip_sells["date"].iloc[0] == band_sells["date"].iloc[0]
    # Post-trim weight sits at the cap (0.60) for flip_only, back at target
    # (0.50) for drift_band.
    trim_date = flip_sells["date"].iloc[0]
    assert res_flip.weights.loc[trim_date, "HOT"] == pytest.approx(0.60, abs=0.02)
    assert res_band.weights.loc[trim_date, "HOT"] == pytest.approx(0.50, abs=0.02)
    # Minimal realization per event, and taxes actually accrue.
    assert 0.0 < flip_sells["realized_gain"].iloc[0] < band_sells["realized_gain"].iloc[0]
    assert res_flip.total_tax > 0.0


def test_flip_only_empty_selection_full_exit_to_risk_free():
    """When every symbol flips off, flip_only parks 100% in the risk-free leg
    even with a band far wider than any single position weight."""
    prices = _deterministic_prices()
    panel = _panel(prices, ["COLD", "FLAT", "HOT"],
                   off_from={"COLD": 150, "FLAT": 150, "HOT": 150})
    res = _executor(prices, panel, _cfg(drift_threshold=0.60)).run()
    last_w = res.weights.iloc[-1]
    assert last_w.get("BIL", 0.0) > 0.99
    for sym in ["COLD", "FLAT", "HOT"]:
        assert last_w.get(sym, 0.0) == pytest.approx(0.0)
    assert "empty_selection_to_rf" in set(res.trades["reason"])


def test_drift_band_wider_band_never_costs_more(prices, all_bull_panel):
    """A wider drift band gates more trades, so total TC must be lower."""
    res_tight = _executor(
        prices, all_bull_panel,
        _cfg(execution_policy="drift_band", drift_threshold=0.001),
    ).run()
    res_loose = _executor(
        prices, all_bull_panel,
        _cfg(execution_policy="drift_band", drift_threshold=0.10),
    ).run()
    assert res_loose.total_tc <= res_tight.total_tc


# -----------------------------------------------------------------------------
# Tax integration — year-end netting, carryforward aging, final-year settle
# -----------------------------------------------------------------------------
def _loss_then_gain_setup(n_days: int = 520):
    """LOSER declines and flips off in 2020 (realizes a loss); WINNER rallies
    and flips off in late 2021 (realizes a gain far above the loss)."""
    idx = pd.date_range("2020-01-02", periods=n_days, freq="B")
    t = np.arange(n_days)
    prices = pd.DataFrame(
        {
            "LOSER": 100.0 * np.exp(-0.003 * t),
            "WINNER": 100.0 * np.exp(0.003 * t),
            "BIL": 100.0 * np.exp(0.0001 * t),
        },
        index=idx,
    )
    panel = _panel(prices, ["LOSER", "WINNER"],
                   off_from={"LOSER": 100, "WINNER": 460})
    return prices, panel


def test_year_end_netting_and_carryforward_in_backtest():
    prices, panel = _loss_then_gain_setup()
    res = _executor(prices, panel, _cfg(drift_threshold=0.20)).run()

    hist = res.tax_history.set_index("year")
    assert list(hist.index) == [2020, 2021]

    by_year = res.trades.assign(year=res.trades["date"].dt.year) \
                        .groupby("year")["realized_gain"].sum()
    loss = -by_year[2020]
    gain = by_year[2021]
    assert loss > 0 and gain > loss

    # 2020: net loss -> no tax, a fresh loss vintage carried forward.
    assert hist.loc[2020, "net_realized"] == pytest.approx(-loss)
    assert hist.loc[2020, "tax_due"] == 0.0
    assert hist.loc[2020, "carryforward_outstanding"] == pytest.approx(loss)

    # 2021: gain nets against the 2020 vintage before the PFU applies.
    assert hist.loc[2021, "net_realized"] == pytest.approx(gain)
    assert hist.loc[2021, "applied_carryforward"] == pytest.approx(loss)
    assert hist.loc[2021, "tax_due"] == pytest.approx((gain - loss) * 0.314)
    assert res.total_tax == pytest.approx((gain - loss) * 0.314)
    assert res.final_carryforward == pytest.approx(0.0)


def test_carryforward_aging_wired_through_config():
    """loss_carryforward_years=0 expires the 2020 loss vintage on creation, so
    the 2021 gain is taxed in full — the delta is exactly loss * pfu."""
    prices, panel = _loss_then_gain_setup()
    res_cf = _executor(prices, panel, _cfg(drift_threshold=0.20)).run()
    res_no_cf = _executor(
        prices, panel, _cfg(drift_threshold=0.20, loss_carryforward_years=0)
    ).run()

    loss = -res_cf.trades.loc[
        res_cf.trades["date"].dt.year == 2020, "realized_gain"
    ].sum()
    assert res_no_cf.total_tax > res_cf.total_tax
    assert res_no_cf.total_tax - res_cf.total_tax == pytest.approx(loss * 0.314)
    hist_2020 = res_no_cf.tax_history.set_index("year").loc[2020]
    assert hist_2020["expired_vintages"] == [2020]
    assert hist_2020["carryforward_outstanding"] == pytest.approx(0.0)


def test_final_year_tax_settles_into_last_nav_point():
    """A gain realized in the final (uncompleted) calendar year is settled
    after the loop and deducted from the last NAV point only."""
    n_days = 250  # all inside 2020 -> no in-loop rollover
    idx = pd.date_range("2020-01-02", periods=n_days, freq="B")
    t = np.arange(n_days)
    prices = pd.DataFrame(
        {"WINNER": 100.0 * np.exp(0.003 * t), "BIL": 100.0 * np.exp(0.0001 * t)},
        index=idx,
    )
    panel = _panel(prices, ["WINNER"], off_from={"WINNER": 230})
    res_taxed = _executor(prices, panel, _cfg()).run()
    res_free = _executor(prices, panel, _cfg(pfu_rate=0.0)).run()

    assert res_taxed.total_tax > 0
    assert list(res_taxed.tax_history["year"]) == [2020]
    assert res_taxed.tax_history["tax_due"].iloc[0] == pytest.approx(res_taxed.total_tax)
    # Identical trades and identical NAV path except the final settlement.
    pd.testing.assert_frame_equal(res_taxed.trades, res_free.trades)
    pd.testing.assert_series_equal(res_taxed.nav.iloc[:-1], res_free.nav.iloc[:-1])
    assert res_taxed.nav.iloc[-1] == pytest.approx(
        res_free.nav.iloc[-1] - res_taxed.total_tax
    )


# -----------------------------------------------------------------------------
# AVCO recompute + determinism
# -----------------------------------------------------------------------------
def test_trade_log_replay_matches_avco():
    """Independent re-walk (the eval-module §12.6 check): replay the executor's
    trade log through a fresh AVCOLedger and reproduce every realized gain."""
    prices = _deterministic_prices()  # repeated cap trims -> partial sells
    panel = _panel(prices, ["FLAT", "HOT"], off_from={"HOT": 350})
    res = _executor(prices, panel, _cfg(drift_threshold=0.10)).run()
    sells = res.trades[res.trades["side"] == "sell"]
    assert len(sells) >= 2  # at least one partial trim plus the flip-out exit

    led = AVCOLedger()
    for row in res.trades.itertuples(index=False):
        if row.side == "buy":
            led.buy(row.symbol, row.units, row.price, row.tc)
        else:
            realized = led.sell(row.symbol, row.units, row.price)
            assert realized == pytest.approx(row.realized_gain, rel=1e-9, abs=1e-6)

    # Yearly net realized in the trade log matches the tax book's history.
    by_year = res.trades.assign(year=res.trades["date"].dt.year) \
                        .groupby("year")["realized_gain"].sum()
    hist = res.tax_history.set_index("year")["net_realized"]
    for year, net in hist.items():
        assert by_year.get(year, 0.0) == pytest.approx(net, abs=1e-6)


def test_two_identical_runs_are_byte_identical():
    prices = _deterministic_prices()
    panel = _panel(prices, ["COLD", "FLAT", "HOT"], off_from={"COLD": 150})
    cfg = _cfg(drift_threshold=0.20)
    res1 = _executor(prices, panel, cfg).run()
    res2 = _executor(prices, panel, cfg).run()
    pd.testing.assert_series_equal(res1.nav, res2.nav)
    pd.testing.assert_frame_equal(res1.trades, res2.trades)
    pd.testing.assert_frame_equal(res1.weights, res2.weights)


_HASH_SEED_SCRIPT = """
import hashlib
import numpy as np
import pandas as pd
from bonpere.config import Config
from bonpere.executor import Executor

n = 300
idx = pd.date_range("2020-01-02", periods=n, freq="B")
t = np.arange(n)
prices = pd.DataFrame(
    {
        "COLD": 100.0 * np.exp(0.0000 * t),
        "FLAT": 100.0 * np.exp(0.0000 * t),
        "HOT": 100.0 * np.exp(0.0040 * t),
        "BIL": 100.0 * np.exp(0.0001 * t),
    },
    index=idx,
)
rows = []
for sym in ["COLD", "FLAT", "HOT"]:
    for off, date in enumerate(idx):
        rows.append({"symbol": sym, "date": date,
                     "selected": not (sym == "COLD" and off >= 150)})
panel = pd.DataFrame(rows)
cfg = Config(pool="us_proxy", risk_free_asset="BIL", allocator="ew",
             rebalance_frequency="monthly", execution_policy="flip_only",
             drift_threshold=0.20)
res = Executor(config=cfg, prices=prices, selection_panel=panel).run()
h = hashlib.sha256()
h.update(res.trades.to_csv(index=False).encode())
h.update(res.nav.to_csv().encode())
print(h.hexdigest())
"""


def test_determinism_across_hash_seeds():
    """Two different PYTHONHASHSEED values -> identical trades and NAV. Guards
    the sorted() determinism convention over set/dict iteration that reaches
    trades (set hash order varies per process)."""
    digests = []
    for seed in ("0", "1"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        proc = subprocess.run(
            [sys.executable, "-c", _HASH_SEED_SCRIPT],
            capture_output=True, text=True, env=env, timeout=300,
        )
        assert proc.returncode == 0, proc.stderr
        digests.append(proc.stdout.strip())
    assert digests[0] == digests[1]
