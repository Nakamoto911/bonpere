"""Data layer.

Responsibilities:
1. Resolve the configured pool → ticker list (``bonpere.pools.get_pool``).
2. Load daily prices for the pool with parallel per-ticker yfinance fetch +
   the cleaning pipeline (flat-trim + 3-day median), inlined from the hrp
   engine so no vendor import survives the port.
3. Cache as Parquet under cache/ keyed by {pool}_{start}_{end}_{feature_version}.

Ported from xgb-hrp ``pipeline/data.py`` with the pool→vendor delegation and
FRED plumbing removed (both retired — pools live in ``bonpere.pools`` and no
macro features exist in bonpere).
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from bonpere.config import Config
from bonpere.pools import get_pool

logger = logging.getLogger(__name__)


# -----------------------------------------------------------------------------
# Parquet cache key
# -----------------------------------------------------------------------------
def _cache_path(cache_dir: Path, pool: str, start: str, end: str, feature_version: str) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"prices_{pool}_{start}_{end}_{feature_version}.parquet"


def _resolve_end(config: Config) -> str:
    """Resolved end of the window: the configured end, else *today*.

    Blank/None always rolls forward to today's date, so a live run shows the
    latest session no matter when the user connects.
    """
    return config.end_date or date.today().isoformat()


def _fetch_end(end: str) -> str:
    """yfinance ``end`` is *exclusive*; add a day so the latest available bar
    (including today's, once the session opens) is returned regardless of the
    hour of day. The cache filename still keys on the inclusive ``end``."""
    return (date.fromisoformat(end) + timedelta(days=1)).isoformat()


# -----------------------------------------------------------------------------
# Parallel per-ticker yfinance fetch
# -----------------------------------------------------------------------------
def _fetch_one_ticker(ticker: str, start: str, end: str) -> pd.Series:
    """Fetch Adj Close for one ticker. Empty Series on error (logged)."""
    import yfinance as yf

    try:
        df = yf.download(
            ticker,
            start=start,
            end=end,
            progress=False,
            auto_adjust=False,
            threads=False,  # we parallelize externally
        )
    except Exception as e:  # network/auth/etc.
        logger.warning("yfinance fetch failed for %s: %s", ticker, e)
        return pd.Series(dtype=float, name=ticker)

    if df is None or df.empty:
        logger.warning("yfinance returned empty frame for %s", ticker)
        return pd.Series(dtype=float, name=ticker)

    if isinstance(df.columns, pd.MultiIndex):
        col = "Adj Close" if "Adj Close" in df.columns.levels[0] else "Close"
        series = df[col].squeeze()
    else:
        series = df["Adj Close"] if "Adj Close" in df.columns else df["Close"]

    series.name = ticker
    return series


def _fetch_all_parallel(
    tickers: list[str], start: str, end: str, max_workers: int = 12
) -> pd.DataFrame:
    """ThreadPoolExecutor across tickers (yfinance is HTTP-I/O bound)."""
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {ex.submit(_fetch_one_ticker, t, start, end): t for t in tickers}
        series_list: list[pd.Series] = []
        for fut in as_completed(futs):
            s = fut.result()
            if not s.empty:
                series_list.append(s)
    if not series_list:
        raise RuntimeError(
            f"All ticker fetches failed for tickers={tickers}. "
            "Check network and yfinance version."
        )
    return pd.concat(series_list, axis=1).sort_index()


# -----------------------------------------------------------------------------
# Cleaning — inlined from vendor/hrp/hrp_engine/data.py::clean_prices
# -----------------------------------------------------------------------------
def _clean_prices(df: pd.DataFrame) -> pd.DataFrame:
    """Apply data cleaning to the price series.

    1. Trims the initial flat price segment by setting it to NaN.
    2. Applies a 3-day rolling median filter to eliminate single-day bad
       ticks/spikes.

    Logic inlined verbatim from the hrp engine's ``clean_prices`` so the
    cleaned panels stay bit-for-bit comparable with xgb-hrp caches.
    """
    df_clean = df.copy()
    for col in df_clean.columns:
        series = df_clean[col].copy()

        # 1. Trim initial flat price segment
        first_valid = series.first_valid_index()
        if first_valid is not None:
            non_nan_series = series.loc[first_valid:]
            first_val = non_nan_series.iloc[0]
            # Find the first index where the price is not equal to first_val
            diff_mask = non_nan_series != first_val
            if diff_mask.any():
                first_change = diff_mask.idxmax()
                # Count flat days
                flat_days = len(non_nan_series.loc[:first_change]) - 1
                # If flat for more than 1 day (i.e. at least 2 days), trim it
                if flat_days > 1:
                    series.loc[series.index < first_change] = np.nan
            else:
                # The series is entirely flat, set all to NaN
                series.loc[:] = np.nan

        # 2. Apply 3-day rolling median filter on the non-NaN part to preserve
        #    original NaNs
        if series.notna().sum() > 5:
            valid_idx = series.dropna().index
            valid_series = series.loc[valid_idx]
            cleaned_valid = valid_series.rolling(window=3, min_periods=1, center=True).median()
            series.loc[valid_idx] = cleaned_valid

        df_clean[col] = series
    return df_clean


# -----------------------------------------------------------------------------
# Public API
# -----------------------------------------------------------------------------
def load_prices(
    config: Config,
    *,
    force_refresh: bool = False,
    max_workers: int = 12,
) -> pd.DataFrame:
    """Load cleaned price panel for the configured pool.

    Reads from a Parquet cache if present; otherwise fetches in parallel via
    yfinance, applies the cleaning pipeline, and persists.
    """
    pool = config.pool
    start = config.start_date
    end = _resolve_end(config)
    cache_path = _cache_path(config.cache_dir, pool, start, end, config.feature_version)

    if cache_path.exists() and not force_refresh:
        logger.info("Loading cached prices from %s", cache_path)
        df = pd.read_parquet(cache_path)
        df.index = pd.to_datetime(df.index)
        return df

    tickers = list(get_pool(pool).tickers)
    logger.info(
        "Fetching %d tickers for pool=%s window=[%s, %s]", len(tickers), pool, start, end
    )
    df_raw = _fetch_all_parallel(tickers, start, _fetch_end(end), max_workers=max_workers)

    # Reorder columns to match the pool list, dropping any that failed.
    df_raw = df_raw.reindex(columns=[t for t in tickers if t in df_raw.columns])

    df_clean = _clean_prices(df_raw)

    df_clean.to_parquet(cache_path)
    logger.info("Saved %s — shape %s", cache_path, df_clean.shape)
    return df_clean


def load_benchmarks(config: Config, *, force_refresh: bool = False) -> pd.DataFrame:
    """Fetch the benchmark series (B&H + 60/40 fund, when the pool lists one)."""
    tickers = [config.benchmark_bh, config.benchmark_6040]
    tickers = [t for t in tickers if t]  # drop None
    if not tickers:
        return pd.DataFrame()

    start = config.start_date
    end = _resolve_end(config)
    cache_path = _cache_path(
        config.cache_dir, f"{config.pool}_bench", start, end, config.feature_version
    )
    if cache_path.exists() and not force_refresh:
        return pd.read_parquet(cache_path)

    df = _fetch_all_parallel(tickers, start, _fetch_end(end), max_workers=len(tickers))
    df.to_parquet(cache_path)
    return df


def load_risk_free(config: Config, *, force_refresh: bool = False) -> pd.Series:
    """Fetch the risk-free series for the pool (e.g. BIL / XEON.DE)."""
    ticker = config.risk_free_asset
    if not ticker:
        raise ValueError(f"No risk_free_asset resolved for pool={config.pool!r}.")
    start = config.start_date
    end = _resolve_end(config)
    cache_path = _cache_path(
        config.cache_dir, f"{config.pool}_rf", start, end, config.feature_version
    )
    if cache_path.exists() and not force_refresh:
        return pd.read_parquet(cache_path)[ticker]

    df = _fetch_all_parallel([ticker], start, _fetch_end(end), max_workers=1)
    df.to_parquet(cache_path)
    return df[ticker]


__all__ = [
    "load_prices",
    "load_benchmarks",
    "load_risk_free",
]
