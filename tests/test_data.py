"""Data-layer tests — offline only.

No network: yfinance is faked at the module level, `_fetch_all_parallel` is
monkeypatched for the loader tests, and cleaning is exercised on hand-built
synthetic panels with hand-computed expected values (flat-head trim + 3-day
centered median, per the inlined hrp `clean_prices` logic).

Adapted from xgb-hrp ``tests/test_data.py`` (cache-key + cached-read tests),
with the pool→vendor delegation tests dropped (pools live in ``bonpere.pools``)
and the fetch/clean paths covered here instead.
"""
from __future__ import annotations

import ast
import sys
import types
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bonpere import data as data_mod
from bonpere.config import Config
from bonpere.data import (
    _cache_path,
    _clean_prices,
    _fetch_all_parallel,
    _fetch_end,
    _fetch_one_ticker,
    _resolve_end,
    load_benchmarks,
    load_prices,
    load_risk_free,
)
from bonpere.pools import get_pool

LEAN_POOL = "us_proxy_lean"
LEAN_TICKERS = get_pool(LEAN_POOL).tickers  # ("IVV", "EFA", "EEM", "SPTL", "SPBO", "IYR", "GLD")


# -----------------------------------------------------------------------------
# Fixtures / helpers
# -----------------------------------------------------------------------------
@pytest.fixture
def tmp_cache_dir(tmp_path: Path) -> Path:
    d = tmp_path / "cache"
    d.mkdir()
    return d


def make_config(cache_dir: Path, **overrides) -> Config:
    defaults = dict(
        pool=LEAN_POOL,
        start_date="2024-01-02",
        end_date="2024-06-28",
        cache_dir=cache_dir,
    )
    defaults.update(overrides)
    return Config(**defaults)


def synthetic_panel(
    tickers, start: str = "2024-01-02", end: str = "2024-06-28", seed: int = 42
) -> pd.DataFrame:
    """Random-walk price panel on business days. Deterministic per seed.

    The index freq is stripped: a parquet round-trip loses it, and keeping it
    would make assert_frame_equal fail on the freq attribute alone.
    """
    idx = pd.DatetimeIndex(pd.bdate_range(start, end).to_numpy())
    rng = np.random.default_rng(seed)
    cols = {
        t: 100.0 * np.cumprod(1.0 + rng.normal(0.0003, 0.01, len(idx)))
        for t in tickers
    }
    return pd.DataFrame(cols, index=idx)


def bdays(n: int, start: str = "2024-01-02") -> pd.DatetimeIndex:
    return pd.bdate_range(start, periods=n)


# -----------------------------------------------------------------------------
# Cache key + window helpers
# -----------------------------------------------------------------------------
def test_cache_path_name_and_parent_creation(tmp_path: Path):
    target = tmp_path / "does" / "not" / "exist"
    p = _cache_path(target, "us_proxy", "2007-01-01", "2026-05-24", "v1")
    assert p.name == "prices_us_proxy_2007-01-01_2026-05-24_v1.parquet"
    assert p.parent == target
    assert target.is_dir()  # mkdir(parents=True) happened


def test_resolve_end_uses_configured_end(tmp_cache_dir: Path):
    cfg = make_config(tmp_cache_dir, end_date="2024-06-28")
    assert _resolve_end(cfg) == "2024-06-28"


def test_resolve_end_defaults_to_today(tmp_cache_dir: Path):
    cfg = make_config(tmp_cache_dir, end_date=None)
    assert _resolve_end(cfg) == date.today().isoformat()


def test_fetch_end_is_exclusive_plus_one_day():
    assert _fetch_end("2024-06-28") == "2024-06-29"
    assert _fetch_end("2024-06-30") == "2024-07-01"  # month rollover
    assert _fetch_end("2024-12-31") == "2025-01-01"  # year rollover


# -----------------------------------------------------------------------------
# _clean_prices — inlined hrp cleaning (flat-head trim + 3-day median)
# -----------------------------------------------------------------------------
def test_clean_trims_flat_head_to_nan():
    # 3 flat days then movement: the flat head (indices before first change)
    # must be NaN'd. 5 non-NaN values remain, so the median filter is skipped
    # (> 5 required) and the tail survives verbatim.
    idx = bdays(8)
    s = pd.Series([50.0, 50.0, 50.0, 52.0, 53.0, 54.0, 55.0, 56.0], index=idx)
    out = _clean_prices(s.to_frame("X"))["X"]
    assert out.iloc[:3].isna().all()
    assert list(out.iloc[3:]) == [52.0, 53.0, 54.0, 55.0, 56.0]


def test_clean_keeps_single_flat_day():
    # Only one flat day (price moves on day 2): flat_days == 1, no trim.
    idx = bdays(5)
    s = pd.Series([100.0, 101.0, 102.0, 103.0, 104.0], index=idx)
    out = _clean_prices(s.to_frame("X"))["X"]
    assert out.notna().all()


def test_clean_entirely_flat_series_all_nan():
    idx = bdays(8)
    s = pd.Series([10.0] * 8, index=idx)
    out = _clean_prices(s.to_frame("X"))["X"]
    assert out.isna().all()


def test_clean_median_filter_removes_single_day_spike():
    # No flat head; 8 non-NaN values (> 5) so the centered 3-day median runs.
    # Expected values hand-computed (min_periods=1 shrinks the edge windows).
    idx = bdays(8)
    s = pd.Series([100.0, 101.0, 102.0, 103.0, 200.0, 105.0, 106.0, 107.0], index=idx)
    out = _clean_prices(s.to_frame("X"))["X"]
    expected = pd.Series(
        [100.5, 101.0, 102.0, 103.0, 105.0, 106.0, 106.0, 106.5], index=idx, name="X"
    )
    pd.testing.assert_series_equal(out, expected)
    assert out.max() < 200.0  # the spike is gone


def test_clean_short_series_skips_median_filter():
    # Exactly 5 non-NaN values: notna().sum() > 5 is False → untouched.
    idx = bdays(5)
    s = pd.Series([100.0, 101.0, 300.0, 103.0, 104.0], index=idx)
    out = _clean_prices(s.to_frame("X"))["X"]
    pd.testing.assert_series_equal(out, s.rename("X"))
    assert out.iloc[2] == 300.0  # spike NOT filtered on short series


def test_clean_preserves_leading_nans_of_late_start_column():
    idx = bdays(12)
    vals = [np.nan] * 4 + [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0]
    s = pd.Series(vals, index=idx)
    out = _clean_prices(s.to_frame("X"))["X"]
    assert out.iloc[:4].isna().all()
    assert out.iloc[4:].notna().all()


def test_clean_preserves_mid_series_nan():
    idx = bdays(10)
    vals = [100.0, 101.0, 102.0, 103.0, np.nan, 105.0, 106.0, 107.0, 108.0, 109.0]
    s = pd.Series(vals, index=idx)
    out = _clean_prices(s.to_frame("X"))["X"]
    assert np.isnan(out.iloc[4])
    assert out.drop(out.index[4]).notna().all()


def test_clean_is_per_column_independent():
    # A flat-headed column must not affect a clean sibling column.
    idx = bdays(8)
    flat = pd.Series([50.0, 50.0, 50.0, 52.0, 53.0, 54.0, 55.0, 56.0], index=idx)
    ok = pd.Series([100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0], index=idx)
    out = _clean_prices(pd.DataFrame({"FLAT": flat, "OK": ok}))
    assert out["FLAT"].iloc[:3].isna().all()
    assert out["OK"].notna().all()


# -----------------------------------------------------------------------------
# _fetch_one_ticker — yfinance faked in sys.modules (imported lazily)
# -----------------------------------------------------------------------------
def _install_fake_yf(monkeypatch, download):
    fake = types.ModuleType("yfinance")
    fake.download = download
    monkeypatch.setitem(sys.modules, "yfinance", fake)


def test_fetch_one_ticker_multiindex_adj_close(monkeypatch):
    idx = bdays(4)
    df = pd.DataFrame(
        {
            ("Adj Close", "IVV"): [1.0, 2.0, 3.0, 4.0],
            ("Close", "IVV"): [10.0, 20.0, 30.0, 40.0],
        },
        index=idx,
    )

    _install_fake_yf(monkeypatch, lambda *a, **k: df)
    s = _fetch_one_ticker("IVV", "2024-01-02", "2024-01-08")
    assert s.name == "IVV"
    assert list(s) == [1.0, 2.0, 3.0, 4.0]  # Adj Close, not Close


def test_fetch_one_ticker_flat_columns_close_fallback(monkeypatch):
    idx = bdays(3)
    df = pd.DataFrame({"Close": [7.0, 8.0, 9.0]}, index=idx)  # no Adj Close

    _install_fake_yf(monkeypatch, lambda *a, **k: df)
    s = _fetch_one_ticker("GLD", "2024-01-02", "2024-01-05")
    assert s.name == "GLD"
    assert list(s) == [7.0, 8.0, 9.0]


def test_fetch_one_ticker_error_returns_empty_series(monkeypatch):
    def boom(*a, **k):
        raise ValueError("simulated network failure")

    _install_fake_yf(monkeypatch, boom)
    s = _fetch_one_ticker("IVV", "2024-01-02", "2024-01-05")
    assert s.empty
    assert s.name == "IVV"
    assert s.dtype == float


def test_fetch_one_ticker_empty_frame_returns_empty_series(monkeypatch):
    _install_fake_yf(monkeypatch, lambda *a, **k: pd.DataFrame())
    s = _fetch_one_ticker("IVV", "2024-01-02", "2024-01-05")
    assert s.empty
    assert s.name == "IVV"


# -----------------------------------------------------------------------------
# _fetch_all_parallel
# -----------------------------------------------------------------------------
def test_fetch_all_parallel_raises_when_every_fetch_fails(monkeypatch):
    monkeypatch.setattr(
        data_mod, "_fetch_one_ticker",
        lambda t, s, e: pd.Series(dtype=float, name=t),
    )
    with pytest.raises(RuntimeError, match="All ticker fetches failed"):
        _fetch_all_parallel(["IVV", "GLD"], "2024-01-02", "2024-01-05")


def test_fetch_all_parallel_drops_empty_and_sorts_index(monkeypatch):
    idx = bdays(4)

    def fake_one(t, s, e):
        if t == "DEAD":
            return pd.Series(dtype=float, name=t)
        # Return in reverse index order to prove sort_index() runs.
        return pd.Series([4.0, 3.0, 2.0, 1.0], index=idx[::-1], name=t)

    monkeypatch.setattr(data_mod, "_fetch_one_ticker", fake_one)
    df = _fetch_all_parallel(["IVV", "DEAD", "GLD"], "2024-01-02", "2024-01-08")
    assert set(df.columns) == {"IVV", "GLD"}  # DEAD dropped
    assert df.index.is_monotonic_increasing
    assert list(df["IVV"]) == [1.0, 2.0, 3.0, 4.0]


# -----------------------------------------------------------------------------
# load_prices
# -----------------------------------------------------------------------------
def test_load_prices_fetch_path_cleans_reindexes_and_caches(tmp_cache_dir, monkeypatch):
    cfg = make_config(tmp_cache_dir)
    raw = synthetic_panel(LEAN_TICKERS)
    scrambled = raw[list(reversed(LEAN_TICKERS))]  # fetch returns arbitrary order
    calls: list[tuple] = []

    def fake_fetch(tickers, start, end, max_workers=12):
        calls.append((tuple(tickers), start, end, max_workers))
        return scrambled.copy()

    monkeypatch.setattr(data_mod, "_fetch_all_parallel", fake_fetch)
    df = load_prices(cfg, max_workers=5)

    # Fetch args: pool tickers, config start, EXCLUSIVE end (+1 day).
    assert calls == [(LEAN_TICKERS, "2024-01-02", "2024-06-29", 5)]
    # Columns reindexed back to pool order despite scrambled fetch order.
    assert list(df.columns) == list(LEAN_TICKERS)
    # Cleaning applied (bit-for-bit vs. calling _clean_prices directly).
    expected = _clean_prices(raw[list(LEAN_TICKERS)])
    pd.testing.assert_frame_equal(df, expected)
    # Parquet cache written under the contract key, content == returned frame.
    cache_file = tmp_cache_dir / "prices_us_proxy_lean_2024-01-02_2024-06-28_v1.parquet"
    assert cache_file.exists()
    pd.testing.assert_frame_equal(pd.read_parquet(cache_file), df)


def test_load_prices_reads_cache_without_fetch(tmp_cache_dir, monkeypatch):
    cfg = make_config(tmp_cache_dir)
    panel = synthetic_panel(LEAN_TICKERS)
    cache_file = _cache_path(
        tmp_cache_dir, cfg.pool, cfg.start_date, cfg.end_date, cfg.feature_version
    )
    panel.to_parquet(cache_file)

    def no_fetch(*a, **k):
        raise AssertionError("network fetch attempted despite warm cache")

    monkeypatch.setattr(data_mod, "_fetch_all_parallel", no_fetch)
    df = load_prices(cfg)
    assert isinstance(df.index, pd.DatetimeIndex)
    pd.testing.assert_frame_equal(df, panel)


def test_load_prices_cached_string_index_coerced_to_datetime(tmp_cache_dir, monkeypatch):
    cfg = make_config(tmp_cache_dir)
    panel = synthetic_panel(LEAN_TICKERS)
    stringified = panel.copy()
    stringified.index = panel.index.strftime("%Y-%m-%d")  # object index in parquet
    cache_file = _cache_path(
        tmp_cache_dir, cfg.pool, cfg.start_date, cfg.end_date, cfg.feature_version
    )
    stringified.to_parquet(cache_file)

    monkeypatch.setattr(
        data_mod, "_fetch_all_parallel",
        lambda *a, **k: pytest.fail("must not fetch"),
    )
    df = load_prices(cfg)
    assert isinstance(df.index, pd.DatetimeIndex)
    assert (df.index == panel.index).all()


def test_load_prices_force_refresh_bypasses_cache(tmp_cache_dir, monkeypatch):
    cfg = make_config(tmp_cache_dir)
    stale = synthetic_panel(LEAN_TICKERS, seed=1)
    cache_file = _cache_path(
        tmp_cache_dir, cfg.pool, cfg.start_date, cfg.end_date, cfg.feature_version
    )
    stale.to_parquet(cache_file)

    fresh_raw = synthetic_panel(LEAN_TICKERS, seed=2)
    monkeypatch.setattr(data_mod, "_fetch_all_parallel", lambda *a, **k: fresh_raw.copy())
    df = load_prices(cfg, force_refresh=True)

    expected = _clean_prices(fresh_raw[list(LEAN_TICKERS)])
    pd.testing.assert_frame_equal(df, expected)
    # Cache overwritten with the fresh (cleaned) panel.
    pd.testing.assert_frame_equal(pd.read_parquet(cache_file), df)


def test_load_prices_drops_failed_ticker_keeps_pool_order(tmp_cache_dir, monkeypatch):
    cfg = make_config(tmp_cache_dir)
    survivors = [t for t in LEAN_TICKERS if t != "EEM"]
    raw = synthetic_panel(survivors)
    monkeypatch.setattr(
        data_mod, "_fetch_all_parallel",
        lambda *a, **k: raw[list(reversed(survivors))].copy(),
    )
    df = load_prices(cfg)
    assert "EEM" not in df.columns
    assert list(df.columns) == survivors  # pool order, minus the failure


# -----------------------------------------------------------------------------
# load_benchmarks
# -----------------------------------------------------------------------------
def test_load_benchmarks_fetches_both_tickers_and_caches(tmp_cache_dir, monkeypatch):
    cfg = make_config(tmp_cache_dir)  # us_proxy_lean → ^GSPC + VSMGX
    bench = synthetic_panel([cfg.benchmark_bh, cfg.benchmark_6040])
    calls: list[tuple] = []

    def fake_fetch(tickers, start, end, max_workers=12):
        calls.append((tuple(tickers), start, end, max_workers))
        return bench.copy()

    monkeypatch.setattr(data_mod, "_fetch_all_parallel", fake_fetch)
    df = load_benchmarks(cfg)

    assert calls == [(("^GSPC", "VSMGX"), "2024-01-02", "2024-06-29", 2)]
    assert set(df.columns) == {"^GSPC", "VSMGX"}
    cache_file = (
        tmp_cache_dir / "prices_us_proxy_lean_bench_2024-01-02_2024-06-28_v1.parquet"
    )
    assert cache_file.exists()

    # Second call: served from parquet, no fetch.
    monkeypatch.setattr(
        data_mod, "_fetch_all_parallel",
        lambda *a, **k: pytest.fail("must not fetch"),
    )
    df2 = load_benchmarks(cfg)
    pd.testing.assert_frame_equal(df2, df)


def test_load_benchmarks_empty_frame_when_no_benchmarks(tmp_cache_dir, monkeypatch):
    cfg = make_config(tmp_cache_dir).model_copy(
        update={"benchmark_bh": None, "benchmark_6040": None}
    )
    monkeypatch.setattr(
        data_mod, "_fetch_all_parallel",
        lambda *a, **k: pytest.fail("must not fetch"),
    )
    df = load_benchmarks(cfg)
    assert isinstance(df, pd.DataFrame)
    assert df.empty


def test_load_benchmarks_single_ticker_pool(tmp_cache_dir, monkeypatch):
    # eur pools have no listed 60/40 fund → only benchmark_bh is fetched.
    cfg = make_config(tmp_cache_dir).model_copy(update={"benchmark_6040": None})
    bench = synthetic_panel([cfg.benchmark_bh])
    calls: list[tuple] = []

    def fake_fetch(tickers, start, end, max_workers=12):
        calls.append(tuple(tickers))
        return bench.copy()

    monkeypatch.setattr(data_mod, "_fetch_all_parallel", fake_fetch)
    df = load_benchmarks(cfg)
    assert calls == [("^GSPC",)]
    assert list(df.columns) == ["^GSPC"]


# -----------------------------------------------------------------------------
# load_risk_free
# -----------------------------------------------------------------------------
def test_load_risk_free_returns_named_series_and_caches(tmp_cache_dir, monkeypatch):
    cfg = make_config(tmp_cache_dir)  # us_proxy_lean → BIL
    rf = synthetic_panel(["BIL"])
    calls: list[tuple] = []

    def fake_fetch(tickers, start, end, max_workers=12):
        calls.append((tuple(tickers), start, end, max_workers))
        return rf.copy()

    monkeypatch.setattr(data_mod, "_fetch_all_parallel", fake_fetch)
    s = load_risk_free(cfg)

    assert calls == [(("BIL",), "2024-01-02", "2024-06-29", 1)]
    assert isinstance(s, pd.Series)
    assert s.name == "BIL"
    pd.testing.assert_series_equal(s, rf["BIL"])
    cache_file = tmp_cache_dir / "prices_us_proxy_lean_rf_2024-01-02_2024-06-28_v1.parquet"
    assert cache_file.exists()

    # Second call: served from parquet, no fetch.
    monkeypatch.setattr(
        data_mod, "_fetch_all_parallel",
        lambda *a, **k: pytest.fail("must not fetch"),
    )
    s2 = load_risk_free(cfg)
    pd.testing.assert_series_equal(s2, s)


def test_load_risk_free_raises_without_ticker(tmp_cache_dir):
    # model_copy bypasses the pool-default validator, exposing the guard.
    cfg = make_config(tmp_cache_dir).model_copy(update={"risk_free_asset": None})
    with pytest.raises(ValueError, match="No risk_free_asset resolved"):
        load_risk_free(cfg)


# -----------------------------------------------------------------------------
# Port hygiene — public surface + no banned imports survive
# -----------------------------------------------------------------------------
def test_public_api_surface():
    assert sorted(data_mod.__all__) == ["load_benchmarks", "load_prices", "load_risk_free"]


def test_no_banned_imports_or_symbols_in_source():
    """No pipeline/vendor/XGB/JM/risk-monitor code may survive the port."""
    source = Path(data_mod.__file__).read_text()
    tree = ast.parse(source)
    allowed_roots = {
        "__future__", "logging", "concurrent", "datetime", "pathlib",
        "numpy", "pandas", "yfinance", "bonpere",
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
    banned = ("p_bull", "p_bear", "xgb", "jump", "regime", "risk_monitor", "fred", "vendor")
    for name in sorted(identifiers):
        low = name.lower()
        for b in banned:
            assert b not in low, f"banned symbol {b!r} survived the port as {name!r}"
