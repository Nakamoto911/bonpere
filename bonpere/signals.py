"""Daily per-asset selection panel — Layer 1 of SPEC.md §1.

Replaces xgb-hrp's ``forecast.py``: there is no model and no probabilities —
the selection rules are pure functions of the adjusted-close price panel
(plus the cash-leg series for the momentum overlay).

Output convention (consumed by the executor): a long DataFrame
``[symbol, date, selected]`` with one row per (risky ticker, trading day);
``selected`` is a plain bool. Signals are daily; the executor samples the
panel on rebalance dates, so "monthly evaluation" = daily signal + monthly
cadence.

Rule stack, applied in order per symbol:

1. Raw trend rule ``ma200``: selected iff price >= SMA(``ma_window``).
   Warm-up convention (carried over from xgb-hrp ``rule_ma200``): while the
   SMA is NaN but the price exists, default to SELECTED (bull); where the
   price itself is NaN, default to not-selected.
2. ADX gate (``ma200_adx`` only) — STATEFUL whipsaw filter: walk each
   symbol's days in order holding an on/off state; a raw-MA200 flip is
   accepted only when close-only ADX(``adx_window``) >= ``adx_threshold``
   on that day (trend strength confirmed), otherwise the held state
   persists. ADX warm-up (NaN) passes the gate — the state falls back to
   the raw signal rather than freezing — so ``adx_threshold == 0``
   reproduces ``ma200`` exactly.
3. ``dwell_days`` confirmation (every rule) — STATEFUL persistence filter:
   a flip first seen in the rule output at day ``t`` lands in the panel at
   day ``t + dwell_days``, provided the rule output holds the new state
   through the whole interval (any revert resets the count). 0 = off.
4. ``momentum_overlay`` — AND-mask (Antonacci absolute momentum): selected
   only if the asset's trailing ``momentum_lookback_days`` total return
   beats the risk-free series'. Warm-up (either return undefined) passes.
5. NaN-price output mask — final invariant applied after the full stack:
   ``selected`` is forced to False on any day the price itself is NaN,
   even though the ADX/dwell state machines upstream may have (correctly,
   by design) held their prior state through that day to bridge the gap.

The stateful gates walk each symbol's days in a plain Python loop — at
~12 assets x ~5000 days that is trivially cheap, and explicit state is
easier to audit than a vectorized equivalent. Stateless parts (SMA, ADX,
momentum returns) are vectorized.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from bonpere.config import Config
from bonpere.indicators import adx

__all__ = ["apply_rule"]


# -----------------------------------------------------------------------------
# Stage 1 — raw trend rule (stateless, vectorized)
# -----------------------------------------------------------------------------
def _raw_ma200(prices: pd.DataFrame, ma_window: int) -> pd.DataFrame:
    """Raw MA200 bull panel (wide, bool): price at/above its trailing SMA.

    Warm-up convention (mirrors xgb-hrp ``rule_ma200``): while the SMA is
    NaN but price exists, default to bull; where price itself is NaN,
    default to not-selected. ``rolling(ma_window).mean()`` defaults
    ``min_periods`` to the window, so the SMA is NaN for the first
    ``ma_window - 1`` rows and across any window spanning a missing price.
    """
    sma = prices.rolling(ma_window).mean()
    return (prices >= sma) | (sma.isna() & prices.notna())


# -----------------------------------------------------------------------------
# Stage 2 — ADX gate (stateful, per symbol)
# -----------------------------------------------------------------------------
def _adx_gated(raw: pd.Series, adx_values: pd.Series, threshold: float) -> pd.Series:
    """Gate raw-MA200 flips on trend strength, holding state in between.

    Walks the days in order. The initial state is day 0's raw value —
    which by construction IS the ma200 warm-up convention (the SMA is
    always NaN on day 0, so raw day 0 = bull iff the price exists). A
    disagreement between the raw signal and the held state is accepted
    only when ADX >= ``threshold`` that day; ADX NaN (warm-up) passes the
    gate so the state tracks the raw signal instead of freezing. With
    ``threshold == 0`` every defined ADX passes too (ADX is in [0, 100]),
    so the output reproduces the raw signal exactly.
    """
    vals = raw.to_numpy(dtype=bool)
    strength = adx_values.to_numpy(dtype=float)
    n = len(vals)
    out = np.empty(n, dtype=bool)
    if n == 0:
        return pd.Series(out, index=raw.index)
    state = bool(vals[0])
    for i in range(n):
        if vals[i] != state and (np.isnan(strength[i]) or strength[i] >= threshold):
            state = bool(vals[i])
        out[i] = state
    return pd.Series(out, index=raw.index)


# -----------------------------------------------------------------------------
# Stage 3 — dwell confirmation (stateful, per symbol)
# -----------------------------------------------------------------------------
def _dwell_filtered(raw: pd.Series, dwell_days: int) -> pd.Series:
    """Accept a flip only after it has persisted ``dwell_days`` days.

    ``raw`` is the rule output upstream of this filter (post-ADX-gate for
    ``ma200_adx``). A flip first seen at day ``t`` lands at day
    ``t + dwell_days``: the input must hold the new state for
    ``dwell_days`` consecutive trading days after (and including) day
    ``t`` and still hold it on the acceptance day; any revert in between
    resets the count. ``dwell_days == 0`` disables the filter (a flip
    lands the day it appears). The initial state is day 0's input value
    (no flip has occurred yet).
    """
    if dwell_days <= 0:
        return raw
    vals = raw.to_numpy(dtype=bool)
    n = len(vals)
    out = np.empty(n, dtype=bool)
    if n == 0:
        return pd.Series(out, index=raw.index)
    state = bool(vals[0])
    run = 0  # consecutive days the input has disagreed with the held state
    for i in range(n):
        if vals[i] != state:
            run += 1
            if run > dwell_days:
                state = bool(vals[i])
                run = 0
        else:
            run = 0
        out[i] = state
    return pd.Series(out, index=raw.index)


# -----------------------------------------------------------------------------
# Stage 4 — momentum overlay (stateless, vectorized)
# -----------------------------------------------------------------------------
def _momentum_pass(
    prices: pd.DataFrame, rf_prices: pd.Series, lookback: int
) -> pd.DataFrame:
    """Absolute-momentum pass mask (wide, bool): True where NOT vetoed.

    An asset passes when its trailing ``lookback``-day total return is
    strictly greater than the risk-free series' over the same window
    (both computed on the risky panel's trading-day index). Warm-up —
    either return undefined (NaN) — passes: the overlay never vetoes on
    incomplete data.
    """
    asset_ret = prices.pct_change(lookback, fill_method=None)
    rf_ret = rf_prices.reindex(prices.index).pct_change(lookback, fill_method=None)
    beats = asset_ret.gt(rf_ret, axis=0).to_numpy()
    undefined = asset_ret.isna().to_numpy() | rf_ret.isna().to_numpy()[:, None]
    return pd.DataFrame(beats | undefined, index=prices.index, columns=prices.columns)


# -----------------------------------------------------------------------------
# Stage 5 — NaN-price output mask (stateless, applied last)
# -----------------------------------------------------------------------------
def _mask_nan_price(sel: pd.Series, price: pd.Series) -> pd.Series:
    """Force ``selected`` to False on any day the symbol's price is NaN.

    Invariant: the emitted panel must never claim a position on a day
    there is no price to trade at, so this AND-mask runs last, after the
    raw/ADX/dwell/momentum stack. Bridging semantic: it only overrides
    that day's own output — the ADX and dwell state machines upstream
    still carry their held state THROUGH the gap unmodified (their inputs
    are untouched by this mask), so a one-day data hiccup resumes the
    prior state on the next priced day instead of forcing a flip-and-
    flip-back (and the taxable sell+rebuy that would follow).
    """
    return sel & price.notna()


# -----------------------------------------------------------------------------
# Entry point
# -----------------------------------------------------------------------------
def apply_rule(
    prices: pd.DataFrame,
    config: Config,
    *,
    rf_prices: pd.Series | None = None,
) -> pd.DataFrame:
    """Apply the configured selection rule across the full price panel.

    ``prices`` is the wide risky-ticker panel (DatetimeIndex x ticker,
    Adjusted Close) from :func:`bonpere.data.load_prices`. ``rf_prices``
    (the cash-leg adjusted-close series) is required when
    ``config.momentum_overlay`` is on.

    Returns a DataFrame with columns ``[symbol, date, selected]`` — one
    row per (risky ticker, trading day), sorted by ``[date, symbol]``.
    """
    if config.signal_rule not in ("ma200", "ma200_adx"):
        raise ValueError(
            f"Unknown signal_rule {config.signal_rule!r}. Known: ['ma200', 'ma200_adx']."
        )
    if config.momentum_overlay and rf_prices is None:
        raise ValueError(
            "momentum_overlay requires rf_prices (cash-leg adjusted-close series)."
        )

    raw = _raw_ma200(prices, config.ma_window)
    adx_panel = (
        adx(prices, window=config.adx_window)
        if config.signal_rule == "ma200_adx"
        else None
    )
    momentum_ok = (
        _momentum_pass(prices, rf_prices, config.momentum_lookback_days)
        if config.momentum_overlay
        else None
    )

    out: list[pd.DataFrame] = []
    # sorted(): deterministic symbol order — this panel reaches trades.
    for symbol in sorted(prices.columns):
        sel = raw[symbol]
        if adx_panel is not None:
            sel = _adx_gated(sel, adx_panel[symbol], config.adx_threshold)
        sel = _dwell_filtered(sel, config.dwell_days)
        if momentum_ok is not None:
            sel = sel & momentum_ok[symbol]
        sel = _mask_nan_price(sel, prices[symbol])
        out.append(
            pd.DataFrame(
                {
                    "symbol": symbol,
                    "date": sel.index,
                    "selected": sel.to_numpy(dtype=bool),
                }
            )
        )
    if not out:
        return pd.DataFrame(columns=["symbol", "date", "selected"])
    return pd.concat(out, ignore_index=True).sort_values(["date", "symbol"])
