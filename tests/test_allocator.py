"""Portfolio allocator — dispatcher + each allocator on synthetic returns.

Adapted from xgb-hrp's tests/test_allocator.py with the retired allocators
(momentum_30d, min_vol_30d) dropped and the new inverse_vol allocator plus
the self-contained HRP core covered per docs/PORTING.md §Tests. Offline only.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

import bonpere.allocator as alloc_mod
from bonpere.allocator import allocate
from bonpere.config import Config


@pytest.fixture
def returns_panel() -> pd.DataFrame:
    rng = np.random.default_rng(42)
    n_days, symbols = 1200, ["IVV", "AGG", "GLD", "DBC"]  # ~4.5 years × 4 assets
    # Different vols + slight drifts so allocators distinguish them.
    vols = [0.012, 0.004, 0.010, 0.018]
    drifts = [0.0006, 0.0001, 0.0003, 0.0]
    idx = pd.date_range("2020-01-01", periods=n_days, freq="B")
    data = {
        s: drifts[i] + vols[i] * rng.standard_normal(n_days) for i, s in enumerate(symbols)
    }
    return pd.DataFrame(data, index=idx)


ALL_ALLOCATORS = ("ew", "inverse_vol", "hrp")


# -----------------------------------------------------------------------------
# Dispatcher contract (all allocators)
# -----------------------------------------------------------------------------
def test_empty_selected_returns_empty_series(returns_panel):
    for allocator in ALL_ALLOCATORS:
        cfg = Config(allocator=allocator)
        w = allocate(returns_panel, [], cfg)
        assert w.empty
        assert w.dtype == float


def test_empty_selected_on_empty_panel():
    cfg = Config(allocator="ew")
    w = allocate(pd.DataFrame(), [], cfg)
    assert w.empty


def test_singleton_collapses_to_100pct(returns_panel):
    for allocator in ALL_ALLOCATORS:
        cfg = Config(allocator=allocator)
        w = allocate(returns_panel, ["IVV"], cfg)
        assert np.isclose(w.sum(), 1.0)
        assert w["IVV"] == pytest.approx(1.0)


def test_hrp_singleton_short_circuits_before_lookback_guard():
    # A panel far too short for HRP still yields 1.0 for a singleton.
    idx = pd.date_range("2024-01-01", periods=10, freq="B")
    returns = pd.DataFrame({"IVV": 0.001}, index=idx)
    cfg = Config(allocator="hrp")
    w = allocate(returns, ["IVV"], cfg)
    assert w["IVV"] == pytest.approx(1.0)


def test_weights_long_only_sum_to_one_in_selected_order(returns_panel):
    selected = ["GLD", "IVV", "DBC", "AGG"]  # deliberately not column order
    for allocator in ALL_ALLOCATORS:
        cfg = Config(allocator=allocator)
        w = allocate(returns_panel, selected, cfg)
        assert np.isclose(w.sum(), 1.0, atol=1e-6)
        assert (w >= 0).all()
        assert list(w.index) == selected


def test_extra_columns_in_returns_are_ignored(returns_panel):
    cfg = Config(allocator="inverse_vol")
    w = allocate(returns_panel, ["IVV", "AGG"], cfg)
    assert list(w.index) == ["IVV", "AGG"]
    assert np.isclose(w.sum(), 1.0)


def test_unknown_selected_symbol_raises(returns_panel):
    cfg = Config(allocator="ew")
    with pytest.raises(KeyError, match="missing columns"):
        allocate(returns_panel, ["IVV", "ZZZZ"], cfg)


def test_unknown_allocator_raises(returns_panel):
    # model_copy(update=...) bypasses the Literal validator by design, which
    # lets us reach the dispatcher's own guard.
    cfg = Config(allocator="ew").model_copy(update={"allocator": "bogus"})
    with pytest.raises(ValueError, match="Unknown allocator"):
        allocate(returns_panel, ["IVV"], cfg)


def test_retired_allocators_rejected_by_config():
    for retired in ("momentum_30d", "min_vol_30d"):
        with pytest.raises(ValidationError):
            Config(allocator=retired)


def test_deterministic_across_repeated_calls(returns_panel):
    selected = ["IVV", "AGG", "GLD", "DBC"]
    for allocator in ALL_ALLOCATORS:
        linkages = ("single", "complete", "ward") if allocator == "hrp" else ("single",)
        for linkage in linkages:
            cfg = Config(allocator=allocator, hrp_linkage=linkage)
            w1 = allocate(returns_panel, selected, cfg)
            w2 = allocate(returns_panel, selected, cfg)
            pd.testing.assert_series_equal(w1, w2)


def test_dispatcher_renormalizes_non_unit_sum(returns_panel, monkeypatch, caplog):
    # Force an allocator to return weights summing to 2 → dispatcher must
    # warn and renormalize to 1.
    monkeypatch.setattr(
        alloc_mod, "_ew", lambda selected: pd.Series({"IVV": 1.5, "AGG": 0.5})
    )
    cfg = Config(allocator="ew")
    with caplog.at_level(logging.WARNING, logger="bonpere.allocator"):
        w = allocate(returns_panel, ["IVV", "AGG"], cfg)
    assert np.isclose(w.sum(), 1.0)
    assert w["IVV"] == pytest.approx(0.75)
    assert any("normalizing" in rec.message for rec in caplog.records)


def test_dispatcher_rejects_negative_weights(returns_panel, monkeypatch):
    monkeypatch.setattr(
        alloc_mod, "_ew", lambda selected: pd.Series({"IVV": 1.5, "AGG": -0.5})
    )
    cfg = Config(allocator="ew")
    with pytest.raises(ValueError, match="negative weights"):
        allocate(returns_panel, ["IVV", "AGG"], cfg)


# -----------------------------------------------------------------------------
# ew
# -----------------------------------------------------------------------------
def test_ew_equal_weights(returns_panel):
    cfg = Config(allocator="ew")
    w = allocate(returns_panel, ["IVV", "AGG", "GLD"], cfg)
    assert np.isclose(w.sum(), 1.0)
    assert np.allclose(w.values, [1 / 3, 1 / 3, 1 / 3])


# -----------------------------------------------------------------------------
# inverse_vol
# -----------------------------------------------------------------------------
def test_inverse_vol_proportional_to_inverse_sigma(returns_panel):
    cfg = Config(allocator="inverse_vol", inverse_vol_lookback_days=90)
    selected = ["IVV", "AGG", "GLD", "DBC"]
    w = allocate(returns_panel, selected, cfg)
    # Independent recomputation of the expected weights.
    window = returns_panel.iloc[-90:][selected]
    inv = 1.0 / window.std(ddof=1)
    expected = inv / inv.sum()
    assert np.allclose(w.values, expected.reindex(selected).values)
    # AGG has the lowest vol so it should get the largest weight.
    assert w["AGG"] > w["IVV"] > w["DBC"]


def test_inverse_vol_pins_undefined_sigma_to_equal_weight(returns_panel):
    # DBC gets only 30 non-NaN obs in the trailing 90-day window — below
    # min_periods = 45 — so it is pinned to 1/N while IVV/AGG/GLD share the
    # remaining mass ∝ 1/σ.
    returns = returns_panel.copy()
    returns.iloc[:-30, returns.columns.get_loc("DBC")] = np.nan
    cfg = Config(allocator="inverse_vol", inverse_vol_lookback_days=90)
    selected = ["IVV", "AGG", "GLD", "DBC"]
    w = allocate(returns, selected, cfg)
    assert np.isclose(w.sum(), 1.0)
    assert w["DBC"] == pytest.approx(1 / 4)
    window = returns.iloc[-90:][["IVV", "AGG", "GLD"]]
    inv = 1.0 / window.std(ddof=1)
    expected_defined = (1 - 1 / 4) * inv / inv.sum()
    assert np.allclose(w[["IVV", "AGG", "GLD"]].values, expected_defined.values)


def test_inverse_vol_min_periods_boundary(returns_panel):
    # Exactly lookback//2 obs → defined; one fewer → pinned to 1/N.
    lookback, min_periods = 90, 45
    returns = returns_panel.copy()
    returns.iloc[:-min_periods, returns.columns.get_loc("GLD")] = np.nan  # exactly 45
    returns.iloc[:-(min_periods - 1), returns.columns.get_loc("DBC")] = np.nan  # 44
    cfg = Config(allocator="inverse_vol", inverse_vol_lookback_days=lookback)
    selected = ["IVV", "AGG", "GLD", "DBC"]
    w = allocate(returns, selected, cfg)
    assert np.isclose(w.sum(), 1.0)
    assert w["DBC"] == pytest.approx(1 / 4)  # 44 obs → undefined → pinned
    # GLD (45 obs) participates in the 1/σ mass, so it is not pinned to 1/N.
    window = returns.iloc[-lookback:][["IVV", "AGG", "GLD"]]
    inv = 1.0 / window.std(ddof=1)
    expected_defined = (1 - 1 / 4) * inv / inv.sum()
    assert np.allclose(w[["IVV", "AGG", "GLD"]].values, expected_defined.values)


def test_inverse_vol_all_undefined_falls_back_to_ew(returns_panel, caplog):
    # Every selected asset has too few obs in the trailing window → EW.
    returns = returns_panel.copy()
    returns.iloc[:-10] = np.nan
    cfg = Config(allocator="inverse_vol", inverse_vol_lookback_days=90)
    selected = ["IVV", "AGG", "GLD", "DBC"]
    with caplog.at_level(logging.WARNING, logger="bonpere.allocator"):
        w = allocate(returns, selected, cfg)
    assert np.allclose(w.values, 0.25)
    assert any("falling back to EW" in rec.message for rec in caplog.records)


def test_inverse_vol_flat_asset_pinned_to_equal_weight_not_floor():
    # A flat/stale asset (constant return -> sigma == 0 across the whole
    # lookback) must be treated like an asset with insufficient observations
    # -- pinned to the equal-weight fallback -- NOT floor-clipped to
    # _MIN_VOL_FLOOR. Floor-clipping it would let it dominate the sleeve via
    # 1/floor (previously >99% of the sleeve for a single flat asset among
    # four liquid ones).
    rng = np.random.default_rng(5)
    n_days = 200
    idx = pd.date_range("2020-01-01", periods=n_days, freq="B")
    symbols = ["A", "B", "C", "D", "FLAT"]
    vols = [0.010, 0.012, 0.008, 0.015]
    data = {s: vols[i] * rng.standard_normal(n_days) for i, s in enumerate(symbols[:-1])}
    data["FLAT"] = 0.0001  # constant across the whole lookback -> std 0
    returns = pd.DataFrame(data, index=idx)
    cfg = Config(allocator="inverse_vol", inverse_vol_lookback_days=90)
    w = allocate(returns, symbols, cfg)
    assert np.isfinite(w.values).all()
    assert np.isclose(w.sum(), 1.0)
    assert w["FLAT"] == pytest.approx(1 / 5)
    assert w["FLAT"] < 0.9
    assert (w > 0).all()


def test_inverse_vol_tiny_nonzero_sigma_still_hits_floor(returns_panel):
    # A sigma that's tiny but not "flat" (>= _FLAT_SIGMA_THRESHOLD, e.g. an
    # asset that ticks by +/-1e-9 every day) is a legitimately small vol, not
    # a zero-variance series -- it still gets the _MIN_VOL_FLOOR div-by-zero
    # guard and participates in the 1/sigma mass (it is not pinned to EW).
    returns = returns_panel.copy()
    tiny = np.empty(len(returns))
    tiny[::2] = 1e-9
    tiny[1::2] = -1e-9
    returns["AGG"] = tiny
    cfg = Config(allocator="inverse_vol", inverse_vol_lookback_days=90)
    w = allocate(returns, ["IVV", "AGG", "GLD"], cfg)
    assert np.isfinite(w.values).all()
    assert np.isclose(w.sum(), 1.0)
    # Floored sigma (1e-6) is still far below IVV/GLD's real vol, so AGG
    # dominates the sleeve -- this is the intended div-by-zero guard, not
    # the EW pin.
    assert w["AGG"] > 0.99


# -----------------------------------------------------------------------------
# hrp
# -----------------------------------------------------------------------------
def test_hrp_produces_positive_weights_summing_to_one(returns_panel):
    for linkage in ("single", "complete", "ward"):
        cfg = Config(allocator="hrp", hrp_lookback_years=4, hrp_linkage=linkage)
        w = allocate(returns_panel, ["IVV", "AGG", "GLD", "DBC"], cfg)
        assert np.isclose(w.sum(), 1.0, atol=1e-6)
        assert (w >= 0).all()
        assert len(w) == 4


def test_hrp_two_assets_is_inverse_variance_split():
    # Analytic LdP result for N=2: the recursive bisection assigns
    # w_A = σ_B² / (σ_A² + σ_B²) computed on the lookback window's cov.
    rng = np.random.default_rng(7)
    n_days = 1200
    idx = pd.date_range("2020-01-01", periods=n_days, freq="B")
    returns = pd.DataFrame(
        {"A": 0.020 * rng.standard_normal(n_days), "B": 0.005 * rng.standard_normal(n_days)},
        index=idx,
    )
    cfg = Config(allocator="hrp", hrp_lookback_years=4, hrp_linkage="single")
    w = allocate(returns, ["A", "B"], cfg)
    window = returns.iloc[-1008:][["A", "B"]].dropna()
    cov = window.cov()
    var_a, var_b = cov.loc["A", "A"], cov.loc["B", "B"]
    assert w["A"] == pytest.approx(var_b / (var_a + var_b), abs=1e-12)
    assert w["B"] == pytest.approx(var_a / (var_a + var_b), abs=1e-12)


def test_hrp_diversifies_away_from_correlated_cluster():
    # Two highly correlated equities + one independent low-vol bond: HRP
    # should give the bond the largest weight regardless of leaf order.
    rng = np.random.default_rng(11)
    n_days = 1200
    idx = pd.date_range("2020-01-01", periods=n_days, freq="B")
    common = rng.standard_normal(n_days)
    returns = pd.DataFrame(
        {
            "EQ1": 0.012 * (0.95 * common + 0.31 * rng.standard_normal(n_days)),
            "EQ2": 0.012 * (0.95 * common + 0.31 * rng.standard_normal(n_days)),
            "BND": 0.004 * rng.standard_normal(n_days),
        },
        index=idx,
    )
    cfg = Config(allocator="hrp", hrp_lookback_years=4, hrp_linkage="single")
    w = allocate(returns, ["EQ1", "EQ2", "BND"], cfg)
    assert np.isclose(w.sum(), 1.0, atol=1e-6)
    assert w["BND"] > w["EQ1"]
    assert w["BND"] > w["EQ2"]


def test_hrp_short_lookback_falls_back_to_ew(caplog):
    # 50 rows < max(60, N+1) → EW fallback.
    rng = np.random.default_rng(3)
    idx = pd.date_range("2024-01-01", periods=50, freq="B")
    returns = pd.DataFrame(
        {s: 0.01 * rng.standard_normal(50) for s in ["IVV", "AGG", "GLD", "DBC"]}, index=idx
    )
    cfg = Config(allocator="hrp", hrp_lookback_years=4)
    with caplog.at_level(logging.WARNING, logger="bonpere.allocator"):
        w = allocate(returns, ["IVV", "AGG", "GLD", "DBC"], cfg)
    assert np.allclose(w.values, 0.25)
    assert any("falling back to EW" in rec.message for rec in caplog.records)


def test_hrp_dropna_can_trigger_ew_fallback(returns_panel):
    # One asset with NaN everywhere except the last 30 rows → dropna leaves
    # 30 aligned rows < 60 → EW fallback for the whole call.
    returns = returns_panel.copy()
    returns.iloc[:-30, returns.columns.get_loc("DBC")] = np.nan
    cfg = Config(allocator="hrp", hrp_lookback_years=4)
    w = allocate(returns, ["IVV", "AGG", "GLD", "DBC"], cfg)
    assert np.allclose(w.values, 0.25)


def test_hrp_partial_nan_history_still_allocates(returns_panel):
    # NaN only in the early part of the window — dropna leaves plenty of
    # aligned rows, so HRP proceeds (weights differ from EW).
    returns = returns_panel.copy()
    returns.iloc[:300, returns.columns.get_loc("DBC")] = np.nan
    cfg = Config(allocator="hrp", hrp_lookback_years=4)
    w = allocate(returns, ["IVV", "AGG", "GLD", "DBC"], cfg)
    assert np.isclose(w.sum(), 1.0, atol=1e-6)
    assert (w >= 0).all()
    assert not np.allclose(w.values, 0.25)
