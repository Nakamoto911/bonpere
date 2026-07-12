"""HTML dashboard builder — runs the pipeline per pool and embeds a JSON payload.

Runs the full ``data -> signals -> backtest -> report`` sequence (same
sequence as ``run_pipeline.py``) for one or more pools, packs the results
into a single strict-JSON payload (see the payload contract in this module's
top-level docstring for consumers) and embeds it into
``dashboard_template.html`` (read from this script's own directory) at the
single ``__PAYLOAD_JSON__`` marker, then writes the result to ``--out``.

The JSON-building logic is split into two pure functions so it can be
exercised offline with synthetic frames, no I/O:

    build_pool_payload(cfg, result, benchmark_navs, selection_panel) -> dict
        Everything under ``payload["pools"][<pool>]``.
    render_dashboard(payload, template) -> str
        Marker substitution + ``</script>``-safe escaping.

``main()`` is the thin I/O shell: parses args, drives ``load_prices`` /
``apply_rule`` / ``Executor`` / ``build_benchmark_navs`` per pool exactly like
``run_pipeline.py``, assembles the top-level payload, renders, and writes.

Usage::

    python scripts/build_dashboard.py                      # all 4 pools
    python scripts/build_dashboard.py --pool us_proxy_lean  # one pool
    python scripts/build_dashboard.py --out cache/dash.html --force-refresh
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd

# Make the repo root importable regardless of caller cwd (matches the other
# scripts/ harnesses — compare_rules.py, sweep.py).
_SCRIPT_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPT_DIR.parent
for _p in (_SCRIPT_DIR, _REPO_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from bonpere.config import Config  # noqa: E402
from bonpere.data import load_prices, load_risk_free  # noqa: E402
from bonpere.executor import BacktestResult, Executor  # noqa: E402
from bonpere.performance import (  # noqa: E402
    build_benchmark_navs,
    compute_metrics,
    compute_trades_per_year,
    compute_turnover_annual,
    sub_period_metrics,
)
from bonpere.pools import POOLS, get_pool  # noqa: E402
from bonpere.signals import apply_rule  # noqa: E402

logger = logging.getLogger(__name__)

DEFAULT_POOL_ORDER: tuple[str, ...] = (
    "us_proxy_lean", "us_proxy", "eur_ucits_lean", "eur_ucits",
)

# Human-readable description for the buy-and-hold benchmark ticker, used to
# build meta.bh_label. Only the tickers actually used as benchmark_bh across
# POOLS need an entry; unknown tickers fall back to the ticker itself.
_BH_DESCRIPTIONS: dict[str, str] = {
    "^GSPC": "S&P 500 price index",
    "EUNL.DE": "MSCI World",
}

_GROSS_BENCHMARK_CAVEAT = (
    "Benchmarks are gross (no tax, no transaction costs); the strategy NAV "
    "is net of PFU tax and transaction costs."
)


# -----------------------------------------------------------------------------
# JSON sanitization helpers — strict JSON forbids NaN/Infinity (contract).
# -----------------------------------------------------------------------------
def _finite(x: object) -> float | None:
    try:
        xf = float(x)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return xf if math.isfinite(xf) else None


def _round_or_none(x: object, ndigits: int) -> float | None:
    xf = _finite(x)
    return round(xf, ndigits) if xf is not None else None


def _sanitize_metrics(m: dict, ndigits: int = 6) -> dict:
    """Round every float in a compute_metrics-shaped dict; keep ints as ints."""
    out: dict = {}
    for k, v in m.items():
        if isinstance(v, (bool, int)):
            out[k] = v
        else:
            out[k] = _round_or_none(v, ndigits)
    return out


# -----------------------------------------------------------------------------
# Meta (universe caveats + labels)
# -----------------------------------------------------------------------------
def _pool_role(pool: str) -> str:
    return "evidence" if pool.startswith("us_proxy") else "live"


def _caveats(pool: str) -> list[str]:
    if pool.startswith("us_proxy"):
        return [
            "Evidence universe (US-listed, 2007+ incl. the GFC) - validates the rules, "
            "never traded live.",
            "B&H benchmark ^GSPC is a PRICE index - flatters buy & hold by roughly "
            "2pp/yr (kept for xgb-hrp comparability).",
            _GROSS_BENCHMARK_CAVEAT,
        ]
    return [
        "Live universe (EUR UCITS + XEON cash leg), history 2010+ - NO GFC-era data; "
        "2008 crash evidence lives in the us_proxy pools only.",
        _GROSS_BENCHMARK_CAVEAT,
    ]


def _bh_label(cfg: Config) -> str | None:
    ticker = cfg.benchmark_bh
    if not ticker:
        return None
    desc = _BH_DESCRIPTIONS.get(ticker, ticker)
    return f"Buy & hold - {ticker} ({desc}, gross)"


def _s6040_label(cfg: Config) -> str | None:
    if cfg.benchmark_6040:
        return f"60/40 - {cfg.benchmark_6040} (gross)"
    recipe = get_pool(cfg.pool).synthetic_6040
    if recipe:
        # Insertion order here is the recipe's own literal order in pools.py
        # (e.g. 60% equity / 40% bonds) — a fixed, deterministic dict, not the
        # kind of runtime set/dict iteration the repo's sorted()-convention
        # targets; iterate as-is for a readable "60% X / 40% Y" label.
        parts = [f"{w:.0%} {t}" for t, w in recipe.items()]
        return "60/40 - synthetic " + " / ".join(parts) + ", monthly rebalanced (gross)"
    return None


def _names(cfg: Config) -> dict[str, str]:
    spec = get_pool(cfg.pool)
    names = dict(spec.names)
    rf = cfg.risk_free_asset
    if rf and rf not in names:
        names[rf] = f"Cash / risk-free leg ({rf})"
    return names


# -----------------------------------------------------------------------------
# NAV + benchmark series
# -----------------------------------------------------------------------------
def _nav_block(
    nav: pd.Series, benchmark_navs: dict[str, pd.Series]
) -> dict:
    nav = nav.sort_index()
    dates = [d.date().isoformat() for d in nav.index]
    strategy = [_round_or_none(v, 2) for v in nav.to_numpy()]

    def _bench(key: str) -> list[float | None] | None:
        s = benchmark_navs.get(key)
        if s is None or s.empty:
            return None
        s = s.reindex(nav.index)
        return [_round_or_none(v, 2) for v in s.to_numpy()]

    return {
        "dates": dates,
        "strategy": strategy,
        "bh": _bench("S&P_BH"),
        "s6040": _bench("60_40"),
    }


# -----------------------------------------------------------------------------
# Weekly-sampled weights
# -----------------------------------------------------------------------------
def _weekly_weights(weights: pd.DataFrame) -> dict:
    if weights is None or weights.empty:
        return {"dates": [], "symbols": [], "rows": [], "residual_cash": []}
    df = weights.sort_index()
    symbols = sorted(df.columns)
    df = df[symbols]

    iso = df.index.isocalendar()
    year_week = list(zip(iso["year"].to_numpy(), iso["week"].to_numpy(), strict=True))
    n = len(year_week)
    # Last row of each (iso_year, iso_week) group; the final row of the whole
    # series is always the last row of its own week group, so this already
    # guarantees the final daily row is included without a special case.
    is_last = [i == n - 1 or year_week[i] != year_week[i + 1] for i in range(n)]
    weekly = df.loc[is_last]

    row_sums = weekly.sum(axis=1)
    residual = (1.0 - row_sums).clip(lower=0.0, upper=1.0)

    rows = [
        [_round_or_none(v, 4) for v in row]
        for row in weekly.to_numpy()
    ]
    return {
        "dates": [d.date().isoformat() for d in weekly.index],
        "symbols": symbols,
        "rows": rows,
        "residual_cash": [_round_or_none(v, 4) for v in residual.to_numpy()],
    }


# -----------------------------------------------------------------------------
# Selection intervals
# -----------------------------------------------------------------------------
def _selection_block(panel: pd.DataFrame) -> dict:
    if panel is None or panel.empty:
        return {"symbols": [], "intervals": {}}
    symbols = sorted(panel["symbol"].unique().tolist())
    intervals: dict[str, list[list[str]]] = {}
    for symbol in symbols:
        g = panel.loc[panel["symbol"] == symbol].sort_values("date")
        dates = pd.DatetimeIndex(g["date"]).normalize()
        selected = g["selected"].to_numpy()
        runs: list[list[str]] = []
        start = None
        prev = None
        for is_sel, d in zip(selected, dates, strict=True):
            if is_sel:
                if start is None:
                    start = d
                prev = d
            elif start is not None:
                runs.append([start.date().isoformat(), prev.date().isoformat()])
                start = None
        if start is not None:
            runs.append([start.date().isoformat(), prev.date().isoformat()])
        intervals[symbol] = runs
    return {"symbols": symbols, "intervals": intervals}


# -----------------------------------------------------------------------------
# Yearly returns
# -----------------------------------------------------------------------------
def _year_end_map(series: pd.Series, years: list[int]) -> dict[int, float | None]:
    out: dict[int, float | None] = dict.fromkeys(years)
    if series is None or series.empty:
        return out
    s = series.sort_index().dropna()
    if s.empty:
        return out
    prev = float(s.iloc[0])
    for y in years:
        window = s[s.index.year == y]
        if window.empty:
            continue
        end_val = float(window.iloc[-1])
        out[y] = _round_or_none(end_val / prev - 1.0, 6) if prev != 0 else None
        prev = end_val
    return out


def _yearly_returns_block(
    nav: pd.Series, bh: pd.Series | None, s6040: pd.Series | None
) -> dict:
    idx = nav.sort_index().index
    if idx.empty:
        return {"years": [], "strategy": [], "bh": [], "s6040": [], "partial_years": []}
    first_date, last_date = idx[0], idx[-1]
    first_year, last_year = int(first_date.year), int(last_date.year)
    years = list(range(first_year, last_year + 1))

    strategy_map = _year_end_map(nav, years)
    bh_map = _year_end_map(bh, years) if bh is not None else dict.fromkeys(years)
    s6040_map = _year_end_map(s6040, years) if s6040 is not None else dict.fromkeys(years)

    partial_years: list[int] = []
    if not (first_date.month == 1 and first_date.day <= 5):
        partial_years.append(first_year)
    if not (last_date.month == 12 and last_date.day >= 28):
        partial_years.append(last_year)
    partial_years = sorted(set(partial_years))

    return {
        "years": years,
        "strategy": [strategy_map[y] for y in years],
        "bh": [bh_map[y] for y in years],
        "s6040": [s6040_map[y] for y in years],
        "partial_years": partial_years,
    }


# -----------------------------------------------------------------------------
# Tax history + trades
# -----------------------------------------------------------------------------
def _tax_history_block(tax_history: pd.DataFrame) -> list[dict]:
    if tax_history is None or tax_history.empty:
        return []
    out = []
    for _, r in tax_history.sort_values("year").iterrows():
        out.append({
            "year": int(r["year"]),
            "net_realized": _round_or_none(r["net_realized"], 2),
            "applied_carryforward": _round_or_none(r["applied_carryforward"], 2),
            "tax_due": _round_or_none(r["tax_due"], 2),
            "carryforward_outstanding": _round_or_none(r["carryforward_outstanding"], 2),
        })
    return out


def _trades_block(trades: pd.DataFrame) -> list[dict]:
    if trades is None or trades.empty:
        return []
    df = trades.copy()
    df["date"] = pd.to_datetime(df["date"])
    # Defensive stable sort — the executor already emits trades in
    # chronological (day-by-day) order; re-sort by (date, symbol, side) so
    # the blotter is deterministic even if a future change reorders legs
    # within a rebalance day (repo-wide sorted()-determinism convention).
    df = df.sort_values(["date", "symbol", "side"], kind="mergesort")
    out = []
    for _, r in df.iterrows():
        units = float(r["units"])
        price = float(r["price"])
        out.append({
            "date": r["date"].date().isoformat(),
            "symbol": str(r["symbol"]),
            "side": str(r["side"]),
            "units": _round_or_none(units, 6),
            "price": _round_or_none(price, 2),
            "notional": _round_or_none(units * price, 2),
            "tc": _round_or_none(r["tc"], 2),
            "realized_gain": _round_or_none(r["realized_gain"], 2),
        })
    return out


# -----------------------------------------------------------------------------
# Public: build_pool_payload
# -----------------------------------------------------------------------------
def build_pool_payload(
    cfg: Config,
    result: BacktestResult,
    benchmark_navs: dict[str, pd.Series],
    selection_panel: pd.DataFrame,
) -> dict:
    """Pure function: everything under ``payload["pools"][<pool>]``.

    No I/O — safe to drive with synthetic in-memory frames in tests.
    """
    nav = result.nav.sort_index()
    end_date = nav.index.max().date().isoformat() if not nav.empty else cfg.end_date

    config_block = {
        "pool": cfg.pool,
        "signal_rule": cfg.signal_rule,
        "ma_window": cfg.ma_window,
        "adx_threshold": _finite(cfg.adx_threshold),
        "dwell_days": cfg.dwell_days,
        "momentum_overlay": cfg.momentum_overlay,
        "allocator": cfg.allocator,
        "rebalance_frequency": cfg.rebalance_frequency,
        "drift_threshold": _finite(cfg.drift_threshold),
        "execution_policy": cfg.execution_policy,
        "fill_mode": cfg.fill_mode,
        "transaction_cost_bps": _finite(cfg.transaction_cost_bps),
        "pfu_rate": _finite(cfg.pfu_rate),
        "loss_carryforward_years": cfg.loss_carryforward_years,
        "initial_capital": _finite(cfg.initial_capital),
        "start_date": cfg.start_date,
        "end_date": end_date,
    }

    meta_block = {
        "role": _pool_role(cfg.pool),
        "caveats": _caveats(cfg.pool),
        "risk_free": cfg.risk_free_asset,
        "bh_label": _bh_label(cfg),
        "s6040_label": _s6040_label(cfg),
        "names": _names(cfg),
    }

    bh_series = benchmark_navs.get("S&P_BH")
    s6040_series = benchmark_navs.get("60_40")

    turnover = compute_turnover_annual(result.trades, nav)
    strategy_metrics = compute_metrics(
        nav, total_tc=result.total_tc, total_tax=result.total_tax, turnover_annual=turnover,
    )
    strategy_metrics["trades_per_year"] = compute_trades_per_year(result.trades, nav)
    metrics_block = {
        "strategy": _sanitize_metrics(strategy_metrics),
        "bh": _sanitize_metrics(compute_metrics(bh_series)) if bh_series is not None and not bh_series.empty else None,
        "s6040": _sanitize_metrics(compute_metrics(s6040_series)) if s6040_series is not None and not s6040_series.empty else None,
    }

    strategy_sub = {k: _sanitize_metrics(v) for k, v in sub_period_metrics(nav).items()}
    bh_sub = (
        {k: _sanitize_metrics(v) for k, v in sub_period_metrics(bh_series).items()}
        if bh_series is not None and not bh_series.empty else None
    )
    s6040_sub = (
        {k: _sanitize_metrics(v) for k, v in sub_period_metrics(s6040_series).items()}
        if s6040_series is not None and not s6040_series.empty else None
    )
    sub_periods_block = {"strategy": strategy_sub, "bh": bh_sub, "s6040": s6040_sub}

    n_trades = len(result.trades)
    summary_block = {
        "nav_final": _round_or_none(nav.iloc[-1], 2) if not nav.empty else None,
        "total_tc": _round_or_none(result.total_tc, 2),
        "total_tax": _round_or_none(result.total_tax, 2),
        "final_carryforward": _round_or_none(result.final_carryforward, 2),
        "n_trades": n_trades,
        "trades_per_year": _round_or_none(
            compute_trades_per_year(result.trades, nav), 6
        ),
    }

    return {
        "config": config_block,
        "meta": meta_block,
        "nav": _nav_block(nav, benchmark_navs),
        "weights": _weekly_weights(result.weights),
        "selection": _selection_block(selection_panel),
        "metrics": metrics_block,
        "sub_periods": sub_periods_block,
        "yearly_returns": _yearly_returns_block(nav, bh_series, s6040_series),
        "tax_history": _tax_history_block(result.tax_history),
        "trades": _trades_block(result.trades),
        "summary": summary_block,
    }


# -----------------------------------------------------------------------------
# Public: render_dashboard
# -----------------------------------------------------------------------------
def render_dashboard(payload: dict, template: str) -> str:
    """Embed ``payload`` into ``template`` at the ``__PAYLOAD_JSON__`` marker.

    Strict JSON (``allow_nan=False`` — NaN/Infinity must already have been
    converted to null by the caller) with sorted keys for determinism, then
    ``</`` is escaped so an embedded ``</script>``-like sequence can never
    terminate the surrounding ``<script>`` tag early.
    """
    marker = "__PAYLOAD_JSON__"
    count = template.count(marker)
    if count != 1:
        raise ValueError(
            f"Template must contain exactly one {marker!r} marker; found {count}."
        )
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    blob = blob.replace("</", "<\\/")
    return template.replace(marker, blob)


# -----------------------------------------------------------------------------
# CLI / main
# -----------------------------------------------------------------------------
def _make_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="build_dashboard", description=__doc__)
    p.add_argument(
        "--pool", choices=sorted(POOLS), action="append", dest="pools", default=None,
        help="Repeatable. Default: all four pools in order " + ", ".join(DEFAULT_POOL_ORDER) + ".",
    )
    p.add_argument("--out", type=Path, default=Path("cache/dashboard.html"))
    p.add_argument("--cache-dir", type=Path, default=Path("cache"))
    p.add_argument(
        "--start-date", default=None,
        help="Default: each pool's own start_date (us_proxy* 2007-01-01, eur_ucits* 2010-01-01).",
    )
    p.add_argument("--end-date", default=None, help="Default: today (Config semantics).")
    p.add_argument("--signal-rule", choices=["ma200", "ma200_adx"], default=None)
    p.add_argument("--ma-window", type=int, default=None)
    p.add_argument(
        "--adx-threshold", type=float, default=None,
        help="ma200_adx only: an MA200 flip needs ADX >= threshold; 0 degenerates to ma200.",
    )
    p.add_argument(
        "--dwell-days", type=int, default=None,
        help="Confirmation dwell: a flip must persist N consecutive days; 0 = act immediately.",
    )
    p.add_argument(
        "--momentum-overlay", action=argparse.BooleanOptionalAction, default=None,
        help="Dual-momentum backstop: trailing return must beat the cash leg's to stay on.",
    )
    p.add_argument("--allocator", choices=["ew", "inverse_vol", "hrp"], default=None)
    p.add_argument(
        "--rebalance-frequency",
        choices=["daily", "weekly", "monthly", "quarterly", "semi-annually", "yearly"],
        default=None,
    )
    p.add_argument("--drift-threshold", type=float, default=None)
    p.add_argument(
        "--execution-policy", choices=["drift_band", "flip_only"], default=None,
        help="drift_band: band triggers a full re-band to target. "
             "flip_only (default): tax-aware — sell only on selection flips or to trim "
             "back to target+band; band is a cap, not a trigger.",
    )
    p.add_argument("--force-refresh", action="store_true")
    p.add_argument("-v", "--verbose", action="count", default=0)
    return p


def _resolve_pools(pools_arg: list[str] | None) -> list[str]:
    if not pools_arg:
        return list(DEFAULT_POOL_ORDER)
    seen: list[str] = []
    for p in pools_arg:
        if p not in seen:
            seen.append(p)
    return seen


def _config_from_args(pool: str, args: argparse.Namespace) -> Config:
    """Mirror run_pipeline._config_from_args, parameterized by pool."""
    overrides: dict = {
        "pool": pool,
        "start_date": args.start_date or get_pool(pool).start_date,
        "end_date": args.end_date,
        "cache_dir": args.cache_dir,
        "signal_rule": args.signal_rule,
        "ma_window": args.ma_window,
        "adx_threshold": args.adx_threshold,
        "dwell_days": args.dwell_days,
        "momentum_overlay": args.momentum_overlay,
        "allocator": args.allocator,
        "rebalance_frequency": args.rebalance_frequency,
        "drift_threshold": args.drift_threshold,
        "execution_policy": args.execution_policy,
    }
    return Config.model_validate({k: v for k, v in overrides.items() if v is not None})


def _build_one_pool(pool: str, args: argparse.Namespace) -> dict:
    cfg = _config_from_args(pool, args)
    prices = load_prices(cfg, force_refresh=args.force_refresh)
    rf_series = load_risk_free(cfg, force_refresh=args.force_refresh)
    rf_for_signal = rf_series if cfg.momentum_overlay else None
    panel = apply_rule(prices, cfg, rf_prices=rf_for_signal)
    prices_with_rf = (
        pd.concat([prices, rf_series.rename(cfg.risk_free_asset)], axis=1)
        .sort_index()
        .ffill()  # pad weekends/holiday mismatches, same as run_pipeline._phase_backtest
    )
    result = Executor(config=cfg, prices=prices_with_rf, selection_panel=panel).run()
    benchmark_navs = build_benchmark_navs(
        config=cfg,
        nav=result.nav,
        initial_capital=cfg.initial_capital,
        force_refresh=args.force_refresh,
        prices=prices_with_rf,
    )
    return build_pool_payload(cfg, result, benchmark_navs, panel)


def main(argv: list[str] | None = None) -> int:
    args = _make_parser().parse_args(argv)
    level = logging.WARNING if args.verbose == 0 else (
        logging.INFO if args.verbose == 1 else logging.DEBUG
    )
    logging.basicConfig(level=level, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    template_path = _SCRIPT_DIR / "dashboard_template.html"
    if not template_path.exists():
        print(
            f"[dashboard] template not found: {template_path} — create "
            f"dashboard_template.html (containing a single __PAYLOAD_JSON__ "
            f"<script> marker) before running this script.",
            file=sys.stderr,
        )
        return 1
    template = template_path.read_text()

    pool_order = _resolve_pools(args.pools)
    pools_payload: dict[str, dict] = {}
    for pool in pool_order:
        t0 = time.perf_counter()
        pool_payload = _build_one_pool(pool, args)
        pools_payload[pool] = pool_payload
        dt = time.perf_counter() - t0
        m = pool_payload["metrics"]["strategy"]
        s = pool_payload["summary"]
        print(
            f"[dashboard] pool={pool} cagr={m['cagr']:+.2%} mdd={m['mdd']:+.2%} "
            f"trades_per_year={m.get('trades_per_year', 0.0):.1f} n_trades={s['n_trades']} "
            f"elapsed={dt:.2f}s"
        )

    default_pool = "us_proxy_lean" if "us_proxy_lean" in pool_order else pool_order[0]
    payload = {
        "generated_on": date.today().isoformat(),
        "default_pool": default_pool,
        "pool_order": pool_order,
        "pools": pools_payload,
    }
    html = render_dashboard(payload, template)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(html)
    size_kb = args.out.stat().st_size / 1024
    print(f"[dashboard] wrote {args.out} ({size_kb:.1f} KiB) pools={pool_order}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
