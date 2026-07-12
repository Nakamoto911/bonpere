"""Portfolio allocator — SPEC.md §1 Layer 2 (sizing the risk-on sleeve).

Public entry point ``allocate(returns, selected, config)`` dispatches to
one of three allocators:

    ew           — equal weight across the selected set
    inverse_vol  — weights ∝ 1/σ over trailing ``inverse_vol_lookback_days``
    hrp          — self-contained López de Prado HRP (correlation distance →
                   hierarchical clustering → quasi-diagonalization →
                   recursive bisection)

All return a ``pd.Series`` of weights summing to 1.0 (or an empty Series
when ``selected`` is empty — the caller routes those rebalances to the
risk-free asset).

The HRP core is inlined from xgb-hrp's vendored ``hrp_engine.hrp`` with the
RMT denoiser and the tree-bisection variant dropped: plain Lopez de Prado
(index-based bisection over the quasi-diagonal leaf order) only.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import scipy.cluster.hierarchy as sch
from scipy.spatial.distance import pdist, squareform

from bonpere.config import Config

logger = logging.getLogger(__name__)

_MIN_VOL_FLOOR = 1e-6
# Below this, σ is treated as "no variance signal" (flat/stale series) rather
# than a legitimately small vol — see _inverse_vol.
_FLAT_SIGMA_THRESHOLD = 1e-10


# -----------------------------------------------------------------------------
# Individual allocators
# -----------------------------------------------------------------------------
def _ew(selected: list[str]) -> pd.Series:
    if not selected:
        return pd.Series(dtype=float)
    w = 1.0 / len(selected)
    return pd.Series({s: w for s in selected})


def _inverse_vol(
    returns: pd.DataFrame,
    selected: list[str],
    config: Config,
) -> pd.Series:
    """Weights ∝ 1/σ over the trailing ``inverse_vol_lookback_days`` returns.

    σ requires at least ``lookback // 2`` observations (min_periods). Assets
    with undefined σ get the equal weight this call would otherwise assign
    (1/N); the defined assets share the remaining mass ∝ 1/σ. If no asset has
    a defined σ, the whole call falls back to EW.

    A genuinely zero/near-zero σ (< ``_FLAT_SIGMA_THRESHOLD`` — a flat or
    stale series across the whole lookback) carries no usable variance
    signal, same as an asset with too few observations, so it is also
    treated as undefined and pinned to the equal-weight fallback rather than
    floor-clipped to ``_MIN_VOL_FLOOR``: floor-clipping it would let it
    dominate the sleeve via 1/floor, since a real asset's σ sits orders of
    magnitude above the floor. ``_MIN_VOL_FLOOR`` remains only as a
    div-by-zero guard for legitimately small (but non-flat) σ.
    """
    if not selected:
        return pd.Series(dtype=float)
    lookback = config.inverse_vol_lookback_days
    min_periods = lookback // 2
    window = returns.iloc[-lookback:][selected]
    # σ per asset, undefined (NaN) where the asset has too few observations.
    sigma = window.std(ddof=1).where(window.count() >= min_periods)
    # Also undefine flat/stale series (σ ≈ 0) before applying the floor, so
    # they get the EW pin below instead of dominating via 1/floor.
    sigma = sigma.where(sigma.abs() >= _FLAT_SIGMA_THRESHOLD)
    sigma = sigma.clip(lower=_MIN_VOL_FLOOR)
    defined = sigma.notna()
    if not defined.any():
        logger.warning(
            "inverse_vol: no asset has %d of %d required obs — falling back to EW.",
            min_periods, lookback,
        )
        return _ew(selected)
    n_undefined = len(selected) - int(defined.sum())
    if n_undefined:
        logger.warning(
            "inverse_vol: %d asset(s) lack %d obs or have flat/near-zero σ — "
            "pinning them to equal weight: %s",
            n_undefined, min_periods, sorted(sigma.index[~defined]),
        )
    ew_weight = 1.0 / len(selected)
    w = pd.Series(ew_weight, index=selected, dtype=float)
    inv = 1.0 / sigma[defined]
    remaining = 1.0 - ew_weight * n_undefined
    w[inv.index] = remaining * inv / inv.sum()
    return w.reindex(selected).fillna(0.0)


def _hrp(
    returns: pd.DataFrame,
    selected: list[str],
    config: Config,
) -> pd.Series:
    if not selected:
        return pd.Series(dtype=float)
    if len(selected) == 1:
        return pd.Series({selected[0]: 1.0})

    lookback_days = config.hrp_lookback_years * 252
    window = returns.iloc[-lookback_days:][selected].dropna()
    if window.shape[0] < max(60, len(selected) + 1):
        logger.warning(
            "hrp: lookback only %d rows for %d assets — falling back to EW.",
            window.shape[0], len(selected),
        )
        return _ew(selected)

    cov = window.cov()
    weights = _optimize_hrp(cov, linkage_method=config.hrp_linkage)
    # _optimize_hrp returns a Series indexed by the selected symbols.
    return weights.reindex(selected).fillna(0.0)


# -----------------------------------------------------------------------------
# HRP core (inlined, self-contained — plain Lopez de Prado)
# -----------------------------------------------------------------------------
def _get_quasi_diag(link: np.ndarray) -> list[int]:
    """Quasi-diagonalized order of elements from the linkage tree.

    This corresponds to the leaf order in the dendrogram.
    """
    link = link.astype(int)
    # The last merge cluster size is the number of original items
    num_items = link[-1, 3]

    # Start with the two children of the root node
    sort_obs = [link[-1, 0], link[-1, 1]]

    # Expand clusters recursively (indices >= num_items represent cluster nodes)
    while any(x >= num_items for x in sort_obs):
        new_sort = []
        for x in sort_obs:
            if x >= num_items:
                # x is a cluster node, look up its children
                idx = x - num_items
                new_sort.extend([link[idx, 0], link[idx, 1]])
            else:
                new_sort.append(x)
        sort_obs = new_sort

    return sort_obs


def _recursive_bisection(cov: pd.DataFrame, sort_items: list[str]) -> pd.Series:
    """Allocate weights recursively via Lopez de Prado's index-based bisection.

    Splits the leaf-ordered list strictly in half by index; each half's
    variance is that of its inverse-variance-weighted sub-portfolio.
    """
    w = pd.Series(1.0, index=sort_items)
    queue = [sort_items]

    while len(queue) > 0:
        current = queue.pop(0)
        if len(current) <= 1:
            continue

        # Split the cluster in half by index
        mid = len(current) // 2
        left = current[:mid]
        right = current[mid:]

        # Calculate left cluster variance
        cov_left = cov.loc[left, left]
        diag_left = np.diag(cov_left)
        diag_left_safe = np.where(diag_left == 0, 1e-8, diag_left)
        w_left = 1.0 / diag_left_safe
        w_left /= w_left.sum()
        var_left = np.dot(w_left, np.dot(cov_left, w_left))

        # Calculate right cluster variance
        cov_right = cov.loc[right, right]
        diag_right = np.diag(cov_right)
        diag_right_safe = np.where(diag_right == 0, 1e-8, diag_right)
        w_right = 1.0 / diag_right_safe
        w_right /= w_right.sum()
        var_right = np.dot(w_right, np.dot(cov_right, w_right))

        # Calculate split factor alpha
        if var_left + var_right > 0:
            alpha = 1.0 - var_left / (var_left + var_right)
        else:
            alpha = 0.5

        # Scale weights of each sub-cluster
        w[left] *= alpha
        w[right] *= (1.0 - alpha)

        # Append sub-clusters to the queue for further bisection
        queue.append(left)
        queue.append(right)

    return w


def _optimize_hrp(cov: pd.DataFrame, linkage_method: str = "single") -> pd.Series:
    """HRP optimization entry point (plain Lopez de Prado).

    Computes the correlation-distance matrix, performs hierarchical
    clustering, quasi-diagonalizes the leaf order, and allocates weights via
    recursive index-based bisection.

    Parameters
    ----------
    cov : pd.DataFrame
        Covariance matrix (N x N).
    linkage_method : str
        'single', 'complete', or 'ward' (``config.hrp_linkage``).
    """
    assets = list(cov.columns)
    N = len(assets)
    if N == 0:
        return pd.Series(dtype=float)
    if N == 1:
        return pd.Series(1.0, index=assets)

    # Calculate standard deviations
    std = np.sqrt(np.diag(cov))
    std_safe = np.where(std == 0, 1e-8, std)

    # Calculate correlation matrix
    corr = cov / np.outer(std_safe, std_safe)
    corr = np.clip(corr, -1.0, 1.0)

    # Convert correlation to distance matrix: D = sqrt(0.5 * (1 - rho))
    # This matches Lopez de Prado's original formulation exactly.
    dist = np.sqrt(0.5 * np.clip(1.0 - corr.values, 0.0, 2.0))

    # Compute Euclidean distance between columns of the distance matrix (fully vectorized)
    dist_cols = squareform(pdist(dist, metric="euclidean"))

    # Compute linkage matrix
    condensed_dist = squareform(dist_cols)
    Z = sch.linkage(condensed_dist, method=linkage_method)

    # Get the quasi-diagonalized order, then bisect recursively
    ordered_indices = _get_quasi_diag(Z)
    sort_items = [assets[i] for i in ordered_indices]
    w = _recursive_bisection(cov, sort_items)

    # Reindex to match the original assets order
    w = w.reindex(assets)

    return w


# -----------------------------------------------------------------------------
# Public dispatcher
# -----------------------------------------------------------------------------
def allocate(
    returns: pd.DataFrame,
    selected: list[str],
    config: Config,
) -> pd.Series:
    """Allocate capital across ``selected`` symbols using the configured allocator.

    Parameters
    ----------
    returns : pd.DataFrame
        Date-indexed daily returns panel. Columns must be a superset of
        ``selected``.
    selected : list[str]
        Symbols passing the signal layer for this rebalance.
    config : Config
        Driver of allocator choice + inverse-vol/HRP params.
    """
    missing = [s for s in selected if s not in returns.columns]
    if missing:
        raise KeyError(f"returns panel is missing columns for selected symbols: {missing}")

    alloc = config.allocator
    if alloc == "ew":
        w = _ew(selected)
    elif alloc == "inverse_vol":
        w = _inverse_vol(returns, selected, config)
    elif alloc == "hrp":
        w = _hrp(returns, selected, config)
    else:
        raise ValueError(f"Unknown allocator {alloc!r}.")

    # Re-index to selected order and assert weights are valid (long-only, sum=1).
    if not w.empty:
        if (w < -1e-9).any():
            raise ValueError(f"Allocator {alloc!r} produced negative weights: {w[w < 0]}")
        total = w.sum()
        if not np.isclose(total, 1.0, atol=1e-6):
            logger.warning(
                "Allocator %s weights sum to %.9f (≠ 1) — normalizing.", alloc, total
            )
            w = w / total
    return w.reindex(selected).fillna(0.0)


__all__ = ["allocate"]
