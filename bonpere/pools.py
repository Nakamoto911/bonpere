"""Asset universes.

Two families, same rules/executor/tax model on both (SPEC §Universe):

us_proxy*   — long-history US-listed ETFs (2007+ incl. the GFC). This is the
              EVIDENCE universe: it exists to validate the *rules* on a full
              crash cycle, not to be traded. Identical to xgb-hrp's `etf` pool
              so results are directly comparable across the two projects.
eur_ucits*  — EUR-quoted UCITS ETFs + XEON (Xtrackers EUR Overnight Rate Swap)
              as the cash leg. This is the LIVE universe a French CTO investor
              actually trades. Yahoo history is short (~2010+) — 2008-crash
              evidence always comes from the proxy pool; say so in any report.

`*_lean` variants hold fewer, broader sleeves — the main lever for cutting
trades/yr (each sleeve flips ~once a year, so book-level trade count scales
with sleeve count).

EUR tickers are Yahoo-verified candidates (see scripts/verify_universe.py,
which fetches each and reports first date / gaps / quote currency). Prefer
EUR-quoted Xetra/Euronext listings throughout — mixing quote currencies would
silently blend FX into the trend signal.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class PoolSpec:
    """One tradable universe: risky sleeves + cash leg + benchmarks."""

    tickers: tuple[str, ...]                      # risky sleeves (excl. cash leg)
    names: dict[str, str]                         # ticker → human-readable sleeve name
    risk_free: str                                # cash-leg ticker (XEON.DE / BIL)
    benchmark_bh: str                             # buy-and-hold benchmark ticker
    benchmark_6040: str | None = None             # listed 60/40 fund, if one exists
    # Synthetic 60/40 recipe (ticker → weight), monthly-rebalanced gross, used
    # when no listed 60/40 fund has enough history (the EUR pools).
    synthetic_6040: dict[str, float] = field(default_factory=dict)
    start_date: str = "2007-01-01"                # earliest sensible backtest start


_US_NAMES = {
    "IVV": "US Large Cap (S&P 500)",
    "IJH": "US Mid Cap",
    "IWM": "US Small Cap (Russell 2000)",
    "EFA": "Intl Developed (EAFE)",
    "EEM": "Emerging Markets",
    "AGG": "US Aggregate Bonds",
    "SPTL": "Long-Term Treasuries",
    "HYG": "High Yield Credit",
    "SPBO": "IG Corporate Bonds",
    "IYR": "US REITs",
    "DBC": "Broad Commodities",
    "GLD": "Gold",
}

_EUR_NAMES = {
    "EUNL.DE": "World Equity (MSCI World)",
    "SXR8.DE": "US Equity (S&P 500)",
    "EXSA.DE": "Europe Equity (STOXX 600)",
    "EUNM.DE": "Emerging Markets Equity",
    "EUNH.DE": "EUR Govt Bonds (all mat.)",
    "IBCL.DE": "EUR Govt Bonds 15-30y",
    "IBCS.DE": "EUR IG Corporate Bonds",
    "4GLD.DE": "Gold (Xetra-Gold ETC)",
    "IQQP.DE": "European Property",
    "EXXY.DE": "Broad Commodities",
}


POOLS: dict[str, PoolSpec] = {
    # ---- Evidence universes (US-listed, long history) ------------------------
    "us_proxy": PoolSpec(
        tickers=("IVV", "IJH", "IWM", "EFA", "EEM", "AGG",
                 "SPTL", "HYG", "SPBO", "IYR", "DBC", "GLD"),
        names=_US_NAMES,
        risk_free="BIL",
        benchmark_bh="^GSPC",  # price index — flatters beats_bh ~2pp/yr; kept for
        benchmark_6040="VSMGX",  # comparability with xgb-hrp tables (see SPEC).
        start_date="2007-01-01",
    ),
    "us_proxy_lean": PoolSpec(
        # 7 broader sleeves: drop redundant US size tilts (IJH/IWM), the
        # AGG/SPTL/SPBO overlap and hybrid-risk HYG; keep one govt + one credit.
        tickers=("IVV", "EFA", "EEM", "SPTL", "SPBO", "IYR", "GLD"),
        names=_US_NAMES,
        risk_free="BIL",
        benchmark_bh="^GSPC",
        benchmark_6040="VSMGX",
        start_date="2007-01-01",
    ),
    # ---- Live universes (EUR UCITS + XEON) -----------------------------------
    "eur_ucits": PoolSpec(
        # Yahoo-verified 2026-07-12: all EUR-quoted; first dates 2008-01 (EXSA,
        # EXXY, IBCS) to 2010-05 (SXR8); XEON.DE cash leg from 2008-01.
        tickers=("EUNL.DE", "SXR8.DE", "EXSA.DE", "EUNM.DE", "EUNH.DE",
                 "IBCL.DE", "IBCS.DE", "4GLD.DE", "IQQP.DE", "EXXY.DE"),
        names=_EUR_NAMES,
        risk_free="XEON.DE",
        benchmark_bh="EUNL.DE",
        benchmark_6040=None,
        synthetic_6040={"EUNL.DE": 0.60, "EUNH.DE": 0.40},
        start_date="2010-01-01",
    ),
    "eur_ucits_lean": PoolSpec(
        tickers=("EUNL.DE", "EUNM.DE", "EUNH.DE", "IBCS.DE", "4GLD.DE", "IQQP.DE"),
        names=_EUR_NAMES,
        risk_free="XEON.DE",
        benchmark_bh="EUNL.DE",
        benchmark_6040=None,
        synthetic_6040={"EUNL.DE": 0.60, "EUNH.DE": 0.40},
        start_date="2010-01-01",
    ),
}


def get_pool(name: str) -> PoolSpec:
    try:
        return POOLS[name]
    except KeyError as exc:
        raise KeyError(f"Unknown pool {name!r}; known: {sorted(POOLS)}") from exc
