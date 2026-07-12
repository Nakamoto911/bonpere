"""Config — single source of truth for run-time options.

Mirrors SPEC.md §Config. Ported from xgb-hrp's PipelineConfig with the
JM/XGB regime layer and the daily risk monitor removed (both retired by
the xgb-hrp research log: trend beats regime structurally; the daily
probability monitor whipsaws and only adds tax realizations).

All tax/execution defaults are carried over unchanged from xgb-hrp so
results stay comparable across the two projects; signal defaults encode
the "bon père de famille" mandate (quarterly cadence, flip_only execution,
wide drift band — per the MEMORY.md evidence grids: monthly ~doubles trades
and tax drag for ≤ +0.4pp CAGR).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bonpere.pools import POOLS

PoolName = Literal["us_proxy", "us_proxy_lean", "eur_ucits", "eur_ucits_lean"]


class Config(BaseModel):
    """End-to-end run configuration. Frozen and validated; mutate via model_copy."""

    model_config = ConfigDict(frozen=True, extra="forbid", validate_assignment=True)

    # ---- Pool ---------------------------------------------------------------
    # us_proxy*: long-history US-listed ETFs — rule EVIDENCE (2007+ incl. GFC).
    # eur_ucits*: EUR-quoted UCITS + XEON — the LIVE tradable universe (short
    # history, ~2010+). Same rules/executor/tax model on both (SPEC §Universe).
    pool: PoolName = "us_proxy"
    risk_free_asset: str | None = Field(
        default=None, description="Cash leg ticker. Resolved from the pool if omitted."
    )
    benchmark_bh: str | None = Field(
        default=None,
        description="Buy-and-hold benchmark ticker. Resolved from the pool if omitted.",
    )
    benchmark_6040: str | None = Field(
        default=None,
        description=(
            "60/40 benchmark ticker (e.g. VSMGX). Resolved from the pool if omitted; "
            "pools without a listed 60/40 fund use the pool's synthetic 60/40 recipe "
            "(see pools.PoolSpec.synthetic_6040)."
        ),
    )

    # ---- Signal (layer 1) ----------------------------------------------------
    # Rules produce a daily per-asset bool panel; the executor samples it on
    # rebalance dates, so "monthly evaluation" = daily signal + monthly cadence.
    signal_rule: Literal["ma200", "ma200_adx"] = "ma200_adx"
    ma_window: int = Field(default=200, ge=2, description="SMA window (trading days).")
    adx_window: int = Field(default=14, ge=2, description="Wilder ADX window (close-only proxy).")
    adx_threshold: float = Field(
        default=20.0,
        ge=0.0,
        le=100.0,
        description=(
            "ma200_adx only: an MA200 flip is accepted only when ADX >= threshold "
            "(trend confirmed); otherwise the previous state is held. 0 disables the "
            "gate (rule degenerates to ma200)."
        ),
    )
    dwell_days: int = Field(
        default=0,
        ge=0,
        description=(
            "Confirmation dwell: a flip must persist this many consecutive trading "
            "days before it is accepted into the selection panel. 0 = act immediately."
        ),
    )
    momentum_overlay: bool = Field(
        default=False,
        description=(
            "Dual-momentum backstop: an asset must ALSO have a trailing "
            "momentum_lookback_days total return above the risk-free asset's to stay "
            "on (Antonacci absolute momentum). Applied after the trend rule."
        ),
    )
    momentum_lookback_days: int = Field(default=252, ge=20)

    # ---- Allocator (layer 2) --------------------------------------------------
    allocator: Literal["ew", "inverse_vol", "hrp"] = "ew"
    inverse_vol_lookback_days: int = Field(default=90, ge=20)
    hrp_lookback_years: int = Field(default=4, ge=1)
    hrp_linkage: Literal["single", "complete", "ward"] = "single"

    # ---- Execution (layer 3) — carried over verbatim from xgb-hrp -------------
    rebalance_frequency: Literal[
        "daily", "weekly", "monthly", "quarterly", "semi-annually", "yearly"
    ] = "quarterly"
    drift_threshold: float = Field(default=0.20, ge=0.0, lt=1.0)
    # drift_band: the band is a *trigger* — any asset with |w_target - w_current|
    # >= drift_threshold is traded all the way back to target (realizes gains
    # merely to re-band). flip_only (tax-aware, the bonpere default): sells only
    # on selection flips (always full exit) or to trim an overweight back to
    # target + band (band as *cap*); buys are never band-gated.
    execution_policy: Literal["drift_band", "flip_only"] = "flip_only"
    fill_mode: Literal["prorata", "sequential"] = Field(
        default="prorata",
        description=(
            "Cash-constrained buy fills when planned buys exceed available cash. "
            "sequential = xgb-hrp-fidelity behavior (fills in sorted-symbol order; "
            "fill order decides who gets short-changed when cash is tight). "
            "prorata = order-independent scaling: every buy leg is scaled by the "
            "same cash/total factor, removing the >1pp fill-order artifact xgb-hrp "
            "documented."
        ),
    )
    transaction_cost_bps: float = Field(default=5.0, ge=0.0)
    # Statutory PFU is 30.0% (12.8 IR + 17.2 PS); 31.4% carries over xgb-hrp's
    # modeling choice (approximates the CEHR surtax) so results stay comparable.
    pfu_rate: float = Field(default=0.314, ge=0.0, lt=1.0)
    loss_carryforward_years: int = Field(default=10, ge=0)
    initial_capital: float = Field(default=100_000.0, gt=0.0)

    # ---- Backtest window -------------------------------------------------------
    start_date: str = "2007-01-01"
    end_date: str | None = None  # None → today at run time

    # ---- Infrastructure ---------------------------------------------------------
    feature_version: str = Field(
        default="v1",
        description="Cache-key salt. Bump to invalidate parquet caches after a data change.",
    )
    cache_dir: Path = Path("cache")
    seed: int = 42

    # ------------------------------------------------------------------------
    # Validators
    # ------------------------------------------------------------------------
    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def _normalize_dates(cls, v: Any) -> str | None:
        """Normalize any parseable date to zero-padded ISO (YYYY-MM-DD).

        Keeps cache keys stable and lets the data layer compute an exclusive
        end with ``date.fromisoformat``. Blank end_date → None (resolved to
        *today* at run time).
        """
        if v is None:
            return None
        s = str(v).strip()
        if not s:
            return None
        try:
            return pd.Timestamp(s).date().isoformat()
        except Exception as exc:  # noqa: BLE001 — surface a clear config error
            raise ValueError(f"Unparseable date {v!r}: {exc}") from exc

    @model_validator(mode="before")
    @classmethod
    def _resolve_pool_defaults(cls, data: Any) -> Any:
        """Fill risk-free + benchmarks from the pool spec when omitted."""
        if not isinstance(data, dict):
            return data
        pool = data.get("pool", "us_proxy")
        spec = POOLS.get(pool)
        if spec is not None:
            if data.get("risk_free_asset") is None:
                data["risk_free_asset"] = spec.risk_free
            if data.get("benchmark_bh") is None:
                data["benchmark_bh"] = spec.benchmark_bh
            if data.get("benchmark_6040") is None and spec.benchmark_6040 is not None:
                data["benchmark_6040"] = spec.benchmark_6040
        return data

    # ------------------------------------------------------------------------
    # Loaders
    # ------------------------------------------------------------------------
    @classmethod
    def from_dict(cls, d: dict) -> Config:
        return cls.model_validate(d)

    def to_dict(self) -> dict:
        return self.model_dump(mode="json")
