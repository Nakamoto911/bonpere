"""Universe verification — fetch every ticker of every pool and audit it.

For each ticker of each pool (risky sleeves + cash legs + benchmarks +
synthetic-60/40 recipe tickers) this script fetches the full Yahoo history
and reports:

    first date / last date  — available history window
    rows                    — number of daily bars
    currency                — quote currency (fast_info first, info fallback,
                              both guarded; "?" when neither responds)
    longest gap             — longest calendar-day gap between consecutive bars

It prints one table per pool and exits **nonzero if any `eur_ucits*` ticker
is missing (no data) or quotes in a non-EUR currency** — mixing quote
currencies would silently blend FX into the trend signal (see
``bonpere/pools.py``). An unknown currency ("?") is reported but does not
fail the run (the lookup endpoints are flaky); missing data always fails.

Network-bound by design (this is the one script whose whole job is the
fetch). Usage::

    python scripts/verify_universe.py                 # all pools
    python scripts/verify_universe.py --pool eur_ucits
"""
from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

# Make the repo root importable regardless of caller cwd.
_SCRIPT_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPT_DIR.parent
for _p in (_SCRIPT_DIR, _REPO_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from bonpere.pools import POOLS, PoolSpec  # noqa: E402

logger = logging.getLogger(__name__)

_FETCH_START = "1990-01-01"  # far past → full available history


@dataclass
class TickerAudit:
    """One ticker's fetch audit row."""

    ticker: str
    role: str            # sleeve / cash / benchmark_bh / benchmark_6040 / synthetic_6040
    first: str           # ISO date or "—"
    last: str            # ISO date or "—"
    rows: int
    currency: str        # ISO code, or "?" when the lookup failed
    longest_gap_days: int

    @property
    def missing(self) -> bool:
        return self.rows == 0


# -----------------------------------------------------------------------------
# Per-ticker fetch + audits
# -----------------------------------------------------------------------------
def _fetch_series(ticker: str) -> pd.Series:
    """Full-history Adj Close for one ticker; empty Series on error (logged).

    Mirrors ``bonpere.data._fetch_one_ticker`` (Adj Close with Close
    fallback, MultiIndex squeeze) but fetches the whole history.
    """
    import yfinance as yf

    try:
        df = yf.download(
            ticker,
            start=_FETCH_START,
            progress=False,
            auto_adjust=False,
            threads=False,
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
    return series.dropna()


def _quote_currency(ticker: str) -> str:
    """Quote currency via ``Ticker.fast_info``, ``info`` fallback — guarded.

    Both endpoints are flaky (rate limits, schema drift); any failure or
    empty answer yields "?" rather than raising.
    """
    import yfinance as yf

    t = yf.Ticker(ticker)
    try:
        cur = t.fast_info["currency"]
        if cur:
            return str(cur)
    except Exception:  # noqa: BLE001 — fast_info raises on any missing key
        pass
    try:
        cur = t.info.get("currency")
        if cur:
            return str(cur)
    except Exception:  # noqa: BLE001 — .info scrapes; treat any failure as unknown
        pass
    return "?"


def _longest_gap_days(index: pd.DatetimeIndex) -> int:
    """Longest calendar-day gap between consecutive bars (0 with < 2 bars).

    An ordinary weekend shows up as 3; anything much larger flags a listing
    halt, a delisting window, or a Yahoo data hole.
    """
    if len(index) < 2:
        return 0
    return int(index.to_series().diff().dt.days.max())


def _audit_ticker(ticker: str, role: str) -> TickerAudit:
    s = _fetch_series(ticker)
    if s.empty:
        return TickerAudit(
            ticker=ticker, role=role, first="—", last="—", rows=0,
            currency=_quote_currency(ticker), longest_gap_days=0,
        )
    return TickerAudit(
        ticker=ticker,
        role=role,
        first=s.index.min().date().isoformat(),
        last=s.index.max().date().isoformat(),
        rows=len(s),
        currency=_quote_currency(ticker),
        longest_gap_days=_longest_gap_days(s.index),
    )


# -----------------------------------------------------------------------------
# Per-pool audit
# -----------------------------------------------------------------------------
def _pool_ticker_roles(spec: PoolSpec) -> list[tuple[str, str]]:
    """(ticker, role) pairs for one pool, deduplicated, deterministic order.

    A ticker appearing in several roles (e.g. EUNL.DE: sleeve + benchmark_bh
    + synthetic recipe) keeps the first role in sleeve → cash → benchmark →
    synthetic priority order and is fetched once.
    """
    roles: dict[str, str] = {}
    for t in spec.tickers:
        roles.setdefault(t, "sleeve")
    roles.setdefault(spec.risk_free, "cash")
    roles.setdefault(spec.benchmark_bh, "benchmark_bh")
    if spec.benchmark_6040:
        roles.setdefault(spec.benchmark_6040, "benchmark_6040")
    for t in sorted(spec.synthetic_6040):  # determinism guard over dict iteration
        roles.setdefault(t, "synthetic_6040")
    return sorted(roles.items())


def _render_table(audits: list[TickerAudit]) -> str:
    header = ("ticker", "role", "first", "last", "rows", "currency", "longest_gap_d")
    widths = (10, 15, 12, 12, 7, 9, 13)
    lines = [
        "  ".join(h.ljust(w) for h, w in zip(header, widths)),
        "  ".join("-" * w for w in widths),
    ]
    for a in audits:
        cells = (
            a.ticker, a.role, a.first, a.last,
            str(a.rows), a.currency, str(a.longest_gap_days),
        )
        lines.append("  ".join(c.ljust(w) for c, w in zip(cells, widths)))
    return "\n".join(lines)


def verify_pool(name: str) -> tuple[list[TickerAudit], list[str]]:
    """Audit one pool. Returns ``(audits, problems)``.

    ``problems`` is non-empty only for the EUR pools (``eur_ucits*``), where
    a missing ticker or a confirmed non-EUR quote currency is a hard failure.
    """
    spec = POOLS[name]
    audits = [_audit_ticker(t, role) for t, role in _pool_ticker_roles(spec)]
    problems: list[str] = []
    if name.startswith("eur_"):
        for a in audits:
            if a.missing:
                problems.append(f"{name}: {a.ticker} ({a.role}) — no data returned")
            elif a.currency not in ("EUR", "?"):
                problems.append(
                    f"{name}: {a.ticker} ({a.role}) — quotes in {a.currency}, not EUR"
                )
    return audits, problems


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="verify_universe",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--pool", choices=sorted(POOLS), default=None,
        help="Verify a single pool (default: all pools).",
    )
    p.add_argument("-v", "--verbose", action="count", default=0)
    args = p.parse_args(argv)
    level = logging.WARNING if args.verbose == 0 else (
        logging.INFO if args.verbose == 1 else logging.DEBUG
    )
    logging.basicConfig(level=level, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    pool_names = [args.pool] if args.pool else sorted(POOLS)
    all_problems: list[str] = []
    for name in pool_names:
        print(f"\n== pool: {name} ==")
        audits, problems = verify_pool(name)
        print(_render_table(audits))
        all_problems.extend(problems)

    if all_problems:
        print("\nFAIL — EUR-pool problems:", file=sys.stderr)
        for prob in all_problems:
            print(f"  {prob}", file=sys.stderr)
        return 1
    print("\nOK — no EUR-pool problems detected.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
