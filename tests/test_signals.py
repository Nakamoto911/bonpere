"""Selection-rule signal layer — ``apply_rule`` stage semantics + indicators.

Adapted from xgb-hrp's tests/test_forecast.py (the ``rule_ma200`` cases —
everything XGB/forecast-panel-shaped dropped) and tests/test_indicators.py,
plus new coverage for the stateful stages per docs/PORTING.md §Tests:
ma200 warm-up convention, ADX gate holds below threshold / flips at-or-above,
``adx_threshold=0`` ≡ ``ma200``, dwell delays a flip by exactly N days,
momentum-overlay veto, and an all-deselected (empty selection) day.

Offline only — synthetic price frames throughout. Expected values are
derived by hand; where a test needs an ADX level it reads it from
:func:`bonpere.indicators.adx` on the same series rather than hard-coding
smoothed values.

Handy construction trick used below: with ``ma_window=2`` the raw rule
``price >= SMA(2)`` is exactly "price did not fall today" (day 0 = warm-up
bull), so a price path's up/down moves spell out the raw signal directly.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from bonpere.config import Config
from bonpere.indicators import adx, ma_adx_bear_score, sma_bear_signal
from bonpere.signals import apply_rule


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------
def _wide(data: dict[str, list[float]]) -> pd.DataFrame:
    n = len(next(iter(data.values())))
    idx = pd.date_range("2023-01-02", periods=n, freq="B")
    return pd.DataFrame(data, index=idx, dtype=float)


def _cfg(**overrides) -> Config:
    defaults: dict = {
        "signal_rule": "ma200",
        "ma_window": 3,
        "dwell_days": 0,
        "momentum_overlay": False,
    }
    defaults.update(overrides)
    return Config(**defaults)


def _by_symbol(panel: pd.DataFrame) -> dict[str, list[bool]]:
    return {
        s: g.sort_values("date")["selected"].tolist()
        for s, g in panel.groupby("symbol")
    }


@pytest.fixture
def random_walk_panel() -> pd.DataFrame:
    rng = np.random.default_rng(7)
    n, symbols = 120, ["AGG", "GLD", "IVV"]
    idx = pd.date_range("2021-01-04", periods=n, freq="B")
    data = {
        s: 100.0 * np.exp(np.cumsum(0.01 * rng.standard_normal(n))) for s in symbols
    }
    return pd.DataFrame(data, index=idx)


# -----------------------------------------------------------------------------
# Output conventions
# -----------------------------------------------------------------------------
def test_output_shape_columns_and_sort_order():
    # Columns deliberately NOT in sorted order.
    prices = _wide(
        {"B": [100.0, 101, 102, 103, 104, 105], "A": [50.0, 49, 48, 47, 46, 45]}
    )
    panel = apply_rule(prices, _cfg())
    assert list(panel.columns) == ["symbol", "date", "selected"]
    assert panel["selected"].dtype == bool
    # One row per (risky ticker, trading day).
    assert len(panel) == 12
    assert not panel.duplicated(["symbol", "date"]).any()
    # Sorted by [date, symbol].
    assert pd.MultiIndex.from_frame(panel[["date", "symbol"]]).is_monotonic_increasing


def test_empty_price_panel_returns_empty_long_panel():
    prices = pd.DataFrame(index=pd.date_range("2023-01-02", periods=5, freq="B"))
    panel = apply_rule(prices, _cfg())
    assert list(panel.columns) == ["symbol", "date", "selected"]
    assert panel.empty


def test_unknown_signal_rule_raises():
    # Config's Literal blocks this at validation; bypass it to hit the
    # module's own defensive guard.
    cfg = Config.model_construct(**{**Config().model_dump(), "signal_rule": "garbage"})
    with pytest.raises(ValueError, match="Unknown signal_rule"):
        apply_rule(_wide({"A": [100.0, 101.0]}), cfg)


def test_column_order_shuffle_is_byte_identical(random_walk_panel):
    cfg = _cfg(signal_rule="ma200_adx", ma_window=20, adx_window=5, dwell_days=2)
    a = apply_rule(random_walk_panel, cfg)
    b = apply_rule(random_walk_panel[list(reversed(random_walk_panel.columns))], cfg)
    pd.testing.assert_frame_equal(a, b)


# -----------------------------------------------------------------------------
# Stage 1 — raw ma200 rule (warm-up convention, NaN handling)
# -----------------------------------------------------------------------------
def test_ma200_uptrend_all_bull_including_warmup():
    prices = _wide({"A": [100.0, 101, 102, 103, 104, 105]})
    panel = apply_rule(prices, _cfg(ma_window=3))
    assert _by_symbol(panel)["A"] == [True] * 6


def test_ma200_downtrend_bear_after_warmup():
    prices = _wide({"A": [100.0, 99, 98, 97, 96, 95]})
    panel = apply_rule(prices, _cfg(ma_window=3))
    # First 2 days are SMA warm-up (default bull); the rest trail below the SMA.
    assert _by_symbol(panel)["A"] == [True, True, False, False, False, False]


def test_ma200_warmup_defaults_bull():
    prices = _wide({"A": [100.0, 90, 110, 80]})  # choppy, but window never fills
    panel = apply_rule(prices, _cfg(ma_window=10))
    assert _by_symbol(panel)["A"] == [True] * 4


def test_ma200_interior_nan_not_selected_gap_defaults_bull():
    """The NaN date itself is never selected; rolling windows still touching
    the gap have an undefined SMA and fall back to the warm-up (bull) clause."""
    prices = _wide({"A": [100.0, 101, 102, float("nan"), 104, 105, 106, 107]})
    panel = apply_rule(prices, _cfg(ma_window=3))
    # 0-1: SMA warm-up. 2: SMA primed, price above. 3: the NaN date itself.
    # 4-5: windows spanning the gap -> SMA NaN -> default bull. 6-7: primed again.
    assert _by_symbol(panel)["A"] == [True, True, True, False, True, True, True, True]


def test_ma200_pre_listing_nan_days_never_selected():
    prices = _wide({"A": [float("nan"), float("nan"), 100.0, 101, 102, 103]})
    panel = apply_rule(prices, _cfg(ma_window=3))
    assert _by_symbol(panel)["A"] == [False, False, True, True, True, True]


def test_all_assets_deselected_day_keeps_rows():
    """An empty-selection day still emits one (False) row per symbol — the
    executor reads 'no symbol selected' from the rows, not from their absence."""
    prices = _wide(
        {"A": [100.0, 99, 98, 97, 96, 95], "B": [200.0, 198, 196, 194, 192, 190]}
    )
    panel = apply_rule(prices, _cfg(ma_window=3))
    last_day = panel[panel["date"] == panel["date"].max()]
    assert sorted(last_day["symbol"]) == ["A", "B"]
    assert not last_day["selected"].any()


# -----------------------------------------------------------------------------
# Stage 2 — ADX gate (stateful whipsaw filter)
# -----------------------------------------------------------------------------
# Rise / fall / rise / fall in 6-day runs. With ma_window=2 the raw rule is
# T*6, F*6, T*6, F*6; the first raw flip lands on day 6, after the
# adx_window=3 ADX is defined (day 2*3-1 = 5). The two-sided movement keeps
# ADX strictly below 100 from day 6 on.
_ZIGZAG = (
    [100.0 + i for i in range(6)]
    + [104.0 - i for i in range(6)]
    + [100.0 + i for i in range(6)]
    + [104.0 - i for i in range(6)]
)


def test_adx_gate_blocks_all_flips_at_threshold_100():
    prices = _wide({"A": _ZIGZAG})
    raw = _by_symbol(apply_rule(prices, _cfg(ma_window=2)))["A"]
    assert raw.count(False) == 12  # the raw rule genuinely flips on this series
    gated = apply_rule(
        prices,
        _cfg(signal_rule="ma200_adx", ma_window=2, adx_window=3, adx_threshold=100.0),
    )
    # Every flip attempt happens with a defined ADX < 100 -> held bull forever.
    assert _by_symbol(gated)["A"] == [True] * 24


def test_adx_gate_flip_accepted_at_threshold_blocked_just_above():
    """The gate is ``ADX >= threshold``: a flip passes at exactly the
    threshold and is held when the threshold sits just above that day's ADX."""
    prices = _wide({"A": _ZIGZAG})
    thr = float(adx(prices, window=3)["A"].iloc[6])  # ADX on the first flip day
    assert 0.0 < thr < 99.0
    accepted = apply_rule(
        prices,
        _cfg(signal_rule="ma200_adx", ma_window=2, adx_window=3, adx_threshold=thr),
    )
    assert _by_symbol(accepted)["A"][6] is False
    blocked = apply_rule(
        prices,
        _cfg(
            signal_rule="ma200_adx", ma_window=2, adx_window=3, adx_threshold=thr + 0.5
        ),
    )
    assert _by_symbol(blocked)["A"][6] is True


def test_adx_nan_warmup_falls_back_to_raw_signal():
    """ADX NaN (warm-up) passes the gate — the state must track the raw
    ma200 signal, not freeze, even at an unattainable threshold."""
    prices = _wide({"A": [100.0, 101, 102, 103, 104, 103, 102, 101, 100, 99]})
    # Precondition: with adx_window=14 on 10 days, ADX is NaN throughout.
    assert adx(prices, window=14)["A"].isna().all()
    base = apply_rule(prices, _cfg(ma_window=2))
    gated = apply_rule(
        prices,
        _cfg(signal_rule="ma200_adx", ma_window=2, adx_window=14, adx_threshold=100.0),
    )
    pd.testing.assert_frame_equal(base, gated)
    assert _by_symbol(base)["A"] == [True] * 5 + [False] * 5


@pytest.mark.parametrize("dwell", [0, 3])
def test_adx_threshold_zero_reproduces_ma200(random_walk_panel, dwell):
    base = apply_rule(random_walk_panel, _cfg(ma_window=20, dwell_days=dwell))
    gated = apply_rule(
        random_walk_panel,
        _cfg(
            signal_rule="ma200_adx",
            ma_window=20,
            adx_window=5,
            adx_threshold=0.0,
            dwell_days=dwell,
        ),
    )
    pd.testing.assert_frame_equal(base, gated)
    # Sanity: the rule actually flips on this panel (the equality is not vacuous).
    assert base["selected"].nunique() == 2


# -----------------------------------------------------------------------------
# Stage 3 — dwell confirmation
# -----------------------------------------------------------------------------
# Rise 5 days then fall: raw (ma_window=2) = T*5 then F*8, first flip day 5.
_DWELL_PRICES = [100.0, 101, 102, 103, 104, 103, 102, 101, 100, 99, 98, 97, 96]


@pytest.mark.parametrize("dwell", [0, 1, 3])
def test_dwell_delays_flip_by_exactly_n_days(dwell):
    prices = _wide({"A": _DWELL_PRICES})
    panel = apply_rule(prices, _cfg(ma_window=2, dwell_days=dwell))
    flip_day = 5 + dwell
    expected = [True] * flip_day + [False] * (len(_DWELL_PRICES) - flip_day)
    assert _by_symbol(panel)["A"] == expected


# Rise 5, fall 3 (days 5-7), rise again: raw = T*5, F*3, T*5.
_REVERT_PRICES = [100.0, 101, 102, 103, 104, 103, 102, 101, 102, 103, 104, 105, 106]


def test_dwell_revert_before_confirmation_cancels_flip():
    prices = _wide({"A": _REVERT_PRICES})
    # The bear run lasts only 3 days; dwell_days=3 needs it held through
    # day t+3 (4 days) -> the flip never lands.
    panel = apply_rule(prices, _cfg(ma_window=2, dwell_days=3))
    assert _by_symbol(panel)["A"] == [True] * 13


def test_dwell_counts_reset_and_reflip_after_revert():
    prices = _wide({"A": _REVERT_PRICES})
    # dwell_days=2: bear flip first seen day 5 lands day 7; the bull revert
    # first seen day 8 lands day 10 (the count restarts from the revert).
    panel = apply_rule(prices, _cfg(ma_window=2, dwell_days=2))
    expected = [True] * 7 + [False] * 3 + [True] * 3
    assert _by_symbol(panel)["A"] == expected


def test_dwell_applies_after_adx_gate():
    """Dwell must confirm the GATED signal: with the gate set to accept the
    day-6 flip, dwell=2 pushes it to day 8."""
    prices = _wide({"A": _ZIGZAG})
    thr = float(adx(prices, window=3)["A"].iloc[6])
    panel = apply_rule(
        prices,
        _cfg(
            signal_rule="ma200_adx",
            ma_window=2,
            adx_window=3,
            adx_threshold=thr,
            dwell_days=2,
        ),
    )
    assert _by_symbol(panel)["A"][5:9] == [True, True, True, False]


# -----------------------------------------------------------------------------
# Stage 4 — momentum overlay
# -----------------------------------------------------------------------------
def test_momentum_overlay_requires_rf_prices():
    prices = _wide({"A": [100.0, 101, 102]})
    with pytest.raises(ValueError, match="rf_prices"):
        apply_rule(prices, _cfg(momentum_overlay=True))


def test_rf_prices_ignored_without_overlay():
    prices = _wide({"A": [100.0, 101, 102, 103]})
    rf = pd.Series(100.0, index=prices.index)
    a = apply_rule(prices, _cfg(ma_window=2))
    b = apply_rule(prices, _cfg(ma_window=2), rf_prices=rf)
    pd.testing.assert_frame_equal(a, b)


def test_momentum_overlay_vetoes_laggard_after_warmup_only():
    n, lookback = 26, 20
    idx = pd.date_range("2023-01-02", periods=n, freq="B")
    steps = np.arange(n, dtype=float)
    prices = pd.DataFrame(
        {"FAST": 100.0 * 1.01**steps, "SLOW": 100.0 * 1.0001**steps}, index=idx
    )
    rf = pd.Series(100.0 * 1.001**steps, index=idx)
    panel = apply_rule(
        prices,
        _cfg(ma_window=2, momentum_overlay=True, momentum_lookback_days=lookback),
        rf_prices=rf,
    )
    by = _by_symbol(panel)
    # Both rise every day -> trend rule selects both throughout. SLOW trails
    # the cash leg once the trailing return is defined (day `lookback` on).
    assert by["FAST"] == [True] * n
    assert by["SLOW"] == [True] * lookback + [False] * (n - lookback)


def test_momentum_overlay_tie_with_rf_is_vetoed():
    """Strict ``>``: matching the risk-free return exactly does not pass."""
    n, lookback = 25, 20
    idx = pd.date_range("2023-01-02", periods=n, freq="B")
    vals = 100.0 * 1.001 ** np.arange(n, dtype=float)
    prices = pd.DataFrame({"A": vals}, index=idx)
    rf = pd.Series(vals, index=idx)
    panel = apply_rule(
        prices,
        _cfg(ma_window=2, momentum_overlay=True, momentum_lookback_days=lookback),
        rf_prices=rf,
    )
    assert _by_symbol(panel)["A"] == [True] * lookback + [False] * (n - lookback)


def test_momentum_overlay_only_ever_deselects(random_walk_panel):
    rf = pd.Series(
        100.0 * 1.0002 ** np.arange(len(random_walk_panel), dtype=float),
        index=random_walk_panel.index,
    )
    base = apply_rule(random_walk_panel, _cfg(ma_window=20))
    over = apply_rule(
        random_walk_panel,
        _cfg(ma_window=20, momentum_overlay=True, momentum_lookback_days=20),
        rf_prices=rf,
    )
    base_sel = base["selected"].to_numpy()
    over_sel = over["selected"].to_numpy()
    # Rows align (same sort, same shape); the overlay is a pure AND-mask.
    pd.testing.assert_frame_equal(
        base[["symbol", "date"]], over[["symbol", "date"]]
    )
    assert not (over_sel & ~base_sel).any()


# -----------------------------------------------------------------------------
# NaN-price output invariant across the STATEFUL gates (ADX gate, dwell)
# -----------------------------------------------------------------------------
# Adversarial review found the stateful gates (ADX gate, dwell) can hold their
# prior True state THROUGH a NaN-price day (that's correct, bon-pere bridging
# behavior — see _mask_nan_price's docstring) but were emitting that held True
# straight into the panel on the NaN day itself. These pin the fix: the panel
# must show False on every NaN-price day, and the day right after a one-day
# gap must resume the pre-gap state directly (no extra flip, no re-entry).
def test_adx_gate_interior_nan_never_selected_and_resumes_without_churn():
    """A single interior NaN under ``ma200_adx`` never selects that day, and
    every other day is byte-identical to the same series with no gap at all —
    i.e. the held state bridges the gap with zero extra churn."""
    i = np.arange(50)
    vals = (100.0 + 0.05 * i + 1.2 * np.sin(i * 1.3)).tolist()
    idx = pd.date_range("2021-01-04", periods=50, freq="B")
    cfg = _cfg(
        signal_rule="ma200_adx", ma_window=35, adx_window=14, adx_threshold=20.0
    )
    prices_full = pd.DataFrame({"A": vals}, index=idx)
    # Precondition: ADX at the gap day is a genuine defined value (held
    # forward across the gap by Wilder smoothing) below the threshold, so
    # the gate actually blocks the disagreement rather than passing on NaN.
    assert 0.0 < float(adx(prices_full, window=14)["A"].iloc[30]) < 20.0

    vals_gap = list(vals)
    vals_gap[30] = float("nan")
    prices_gap = pd.DataFrame({"A": vals_gap}, index=idx)

    base = _by_symbol(apply_rule(prices_full, cfg))["A"]
    gapped = _by_symbol(apply_rule(prices_gap, cfg))["A"]
    assert gapped[30] is False
    assert base[30] is True  # confirms this is the bug the mask fixes, not a coincidence
    assert gapped[:30] == base[:30]
    assert gapped[31:] == base[31:]  # no re-entry churn: rest is untouched


def test_dwell_interior_nan_never_selected_and_resumes_without_churn():
    """Same invariant under ``ma200`` + ``dwell_days=5``: the single NaN day
    can't accumulate the dwell run needed to flip, so dwell holds True
    through the gap — but the emitted row on the gap day must still be
    False, and the day after must resume True directly."""
    idx = pd.date_range("2021-01-04", periods=13, freq="B")
    vals = [100.0 + j for j in range(13)]
    cfg = _cfg(ma_window=2, dwell_days=5)

    base = _by_symbol(apply_rule(_wide({"A": vals}), cfg))["A"]
    vals_gap = list(vals)
    vals_gap[5] = float("nan")
    gapped = _by_symbol(apply_rule(pd.DataFrame({"A": vals_gap}, index=idx), cfg))["A"]

    assert gapped[5] is False
    assert base[5] is True
    assert gapped[:5] == base[:5]
    assert gapped[6:] == base[6:]  # no re-entry churn


def test_adx_gate_pre_listing_nan_never_selected():
    """Leading (pre-listing) NaN days under ``ma200_adx`` are never selected;
    ADX stays undefined through the short warm-up here so the gate simply
    tracks the raw ma200 warm-up convention (bull) once trading starts."""
    idx = pd.date_range("2021-01-04", periods=20, freq="B")
    vals = [float("nan")] * 3 + [100.0 + j for j in range(17)]
    cfg = _cfg(
        signal_rule="ma200_adx", ma_window=2, adx_window=14, adx_threshold=20.0
    )
    panel = apply_rule(pd.DataFrame({"A": vals}, index=idx), cfg)
    assert _by_symbol(panel)["A"] == [False] * 3 + [True] * 17


def test_dwell_pre_listing_nan_never_selected():
    """Leading (pre-listing) NaN days under ``dwell_days=5`` are never
    selected; the post-listing entry itself is delayed by the dwell run
    (ordinary dwell semantics, not the invariant under test here)."""
    idx = pd.date_range("2021-01-04", periods=15, freq="B")
    vals = [float("nan")] * 3 + [100.0 + j for j in range(12)]
    cfg = _cfg(ma_window=2, dwell_days=5)
    panel = apply_rule(pd.DataFrame({"A": vals}, index=idx), cfg)
    # Listed at day 3; dwell needs 5 more consecutive bull days -> day 8.
    assert _by_symbol(panel)["A"] == [False] * 8 + [True] * 7


# -----------------------------------------------------------------------------
# Indicators (adapted from xgb-hrp tests/test_indicators.py)
# -----------------------------------------------------------------------------
def test_sma_bear_signal_rising_bull_falling_bear_after_warmup():
    rising = _wide({"A": [100.0, 101, 102, 103, 104, 105, 106]})
    falling = _wide({"A": [106.0, 105, 104, 103, 102, 101, 100]})
    bull = sma_bear_signal(rising, window=5)["A"]
    bear = sma_bear_signal(falling, window=5)["A"]
    # First 4 rows are SMA warm-up (min_periods=5) -> NaN.
    assert bull.iloc[:4].isna().all() and bear.iloc[:4].isna().all()
    assert bull.iloc[4:].tolist() == [0.0, 0.0, 0.0]
    assert bear.iloc[4:].tolist() == [1.0, 1.0, 1.0]


def test_adx_trend_scores_higher_than_chop():
    n = 30
    trend = _wide({"A": [100.0 + i for i in range(n)]})
    chop_vals = [100.0]
    for i in range(n - 1):
        chop_vals.append(chop_vals[-1] + (1.0 if i % 2 == 0 else -1.0))
    chop = _wide({"A": chop_vals})
    assert (
        adx(trend, window=5)["A"].dropna().iloc[-1]
        > adx(chop, window=5)["A"].dropna().iloc[-1]
    )


def test_adx_values_within_0_100():
    prices = _wide({"A": [100.0 + np.sin(i / 3.0) * 5 for i in range(30)]})
    vals = adx(prices, window=5)["A"].dropna()
    assert (vals >= 0).all()
    assert (vals <= 100).all()


def test_adx_constant_series_no_inf_no_exception():
    prices = _wide({"A": [100.0] * 20})
    vals = adx(prices, window=5)["A"]
    assert not np.isinf(vals).any()
    assert (vals.dropna() == 0.0).all()


def test_ma_adx_bear_score_direction_and_bounds():
    falling = _wide({"A": [120.0 - i for i in range(20)]})
    rising = _wide({"A": [100.0 + i for i in range(20)]})
    bear = ma_adx_bear_score(falling, ma_window=5, adx_window=5)["A"].dropna()
    bull = ma_adx_bear_score(rising, ma_window=5, adx_window=5)["A"].dropna()
    assert (bear > 0.5).all() and bear.iloc[-1] == pytest.approx(1.0, abs=1e-6)
    assert (bull < 0.5).all() and bull.iloc[-1] == pytest.approx(0.0, abs=1e-6)
    wavy = _wide({"A": [100.0 + np.sin(i / 3.0) * 5 for i in range(30)]})
    score = ma_adx_bear_score(wavy, ma_window=5, adx_window=5)["A"].dropna()
    assert (score >= 0).all()
    assert (score <= 1).all()
