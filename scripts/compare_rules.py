"""Selection-rule comparison harness — one command, one combined table.

Runs the **full portfolio backtest** (signals + allocator + tax-aware
executor) for several signal-rule variants against the *same* price /
risk-free panels, and emits a single Markdown comparison table: variant
rows (net of PFU tax + transaction costs) plus the gross benchmark rows
(buy-and-hold + 60/40 — a listed fund for the US pools, the pool's
synthetic monthly-rebalanced recipe for the EUR pools).

Unlike its xgb-hrp ancestor this harness fetches freely: every loader
hits the Parquet cache when warm and falls through to yfinance otherwise
(there is no walk-forward model cache to protect — the signal rules are
pure functions of the price panel, recomputed per variant).

Usage::

    python scripts/compare_rules.py --pool us_proxy
    python scripts/compare_rules.py --pool eur_ucits --allocator ew
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

# Make the repo root importable regardless of caller cwd.
_SCRIPT_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPT_DIR.parent
for _p in (_SCRIPT_DIR, _REPO_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from bonpere.config import Config  # noqa: E402
from bonpere.data import load_prices, load_risk_free  # noqa: E402
from bonpere.executor import BacktestResult, Executor  # noqa: E402
from bonpere.performance import PerformanceReport, build_report  # noqa: E402
from bonpere.pools import POOLS, get_pool  # noqa: E402
from bonpere.signals import apply_rule  # noqa: E402

logger = logging.getLogger(__name__)

# -----------------------------------------------------------------------------
# Variant definitions — (name, Config field overrides). Row order below is the
# table row order.
# -----------------------------------------------------------------------------
Variant = tuple[str, dict[str, object]]

VARIANTS: list[Variant] = [
    # Pure price-trend rule (the xgb-hrp verdict's baseline).
    ("ma200", {"signal_rule": "ma200"}),
    # Default: ADX-gated MA200 at the SPEC default threshold.
    ("ma200_adx@20", {"signal_rule": "ma200_adx", "adx_threshold": 20.0}),
    # Stricter trend-strength gate.
    ("ma200_adx@25", {"signal_rule": "ma200_adx", "adx_threshold": 25.0}),
    # Default gate + 5-day confirmation dwell.
    ("ma200_adx@20+dwell5",
     {"signal_rule": "ma200_adx", "adx_threshold": 20.0, "dwell_days": 5}),
    # Default gate + Antonacci absolute-momentum backstop vs the cash leg.
    ("ma200_adx@20+momentum",
     {"signal_rule": "ma200_adx", "adx_threshold": 20.0, "momentum_overlay": True}),
]

_METRIC_COLS = [
    "cagr", "sharpe", "sortino", "mdd", "calmar", "ann_vol",
    "turnover_annual", "tax_drag", "tc_drag", "trades_per_year",
]
_PCT_COLS = {"cagr", "ann_vol", "mdd", "turnover_annual", "tax_drag", "tc_drag"}
_COL_LABELS = {
    "cagr": "CAGR", "sharpe": "Sharpe", "sortino": "Sortino", "mdd": "MDD",
    "calmar": "Calmar", "ann_vol": "Ann. Vol", "turnover_annual": "Ann. Turnover",
    "tax_drag": "Tax Drag", "tc_drag": "TC Drag", "trades_per_year": "Trades/yr",
}


@dataclass
class VariantResult:
    """One variant's raw backtest + report output, plus harness-computed extras."""

    name: str
    config: Config
    result: BacktestResult
    report: PerformanceReport
    n_trades: int
    trades_per_year: float


# -----------------------------------------------------------------------------
# Per-variant run
# -----------------------------------------------------------------------------
def _run_variant(
    name: str,
    config: Config,
    prices: pd.DataFrame,
    rf_series: pd.Series,
    prices_with_rf: pd.DataFrame,
) -> VariantResult:
    """Recompute the selection panel for ``config`` and run the full backtest.

    Unlike xgb-hrp (one shared forecast panel across variants) the panel here
    depends on the variant's signal knobs, so it is recomputed per variant —
    a pure pandas pass over the shared price panel, trivially cheap.
    """
    t0 = time.perf_counter()
    panel = apply_rule(prices, config, rf_prices=rf_series)
    result = Executor(
        config=config, prices=prices_with_rf, selection_panel=panel,
    ).run()
    report = build_report(
        config, result,
        prices_with_rf=prices_with_rf,
        initial_capital=config.initial_capital,
    )
    n_trades = len(result.trades)
    trades_per_year = float(report.strategy_metrics.get("trades_per_year", 0.0))
    dt = time.perf_counter() - t0
    logger.info(
        "[%s] nav_final=$%.0f trades=%d elapsed=%.2fs",
        name, result.nav.iloc[-1] if not result.nav.empty else float("nan"),
        n_trades, dt,
    )
    return VariantResult(
        name=name, config=config, result=result, report=report,
        n_trades=n_trades, trades_per_year=trades_per_year,
    )


# -----------------------------------------------------------------------------
# Table + markdown rendering
# -----------------------------------------------------------------------------
def _build_table(variant_results: list[VariantResult]) -> pd.DataFrame:
    """Combined comparison table: one row per variant + one per benchmark.

    Benchmarks are pulled from the *first* variant's report only — every
    variant shares the same price/benchmark data, so recomputing them per
    variant would be pure waste (build_report does recompute internally on
    each call, which is a small accepted waste; we still only take the
    benchmark rows once here).
    """
    rows: dict[str, dict[str, float]] = {}
    for vr in variant_results:
        m = vr.report.strategy_metrics
        rows[vr.name] = {
            **{c: m.get(c, float("nan")) for c in _METRIC_COLS},
            "trades_per_year": vr.trades_per_year,
        }
    if variant_results:
        for bench_name, bm in variant_results[0].report.benchmark_metrics.items():
            rows[bench_name] = {
                **{c: bm.get(c, float("nan")) for c in _METRIC_COLS},
                # Not applicable to a static gross benchmark — 0, not NaN, so
                # the table stays fully finite/renderable.
                "turnover_annual": 0.0,
                "tax_drag": bm.get("tax_drag", 0.0),
                "tc_drag": bm.get("tc_drag", 0.0),
                "trades_per_year": 0.0,
            }
    return pd.DataFrame.from_dict(rows, orient="index", columns=_METRIC_COLS)


def _fmt_cell(col: str, v: float) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "—"  # em dash
    if col in _PCT_COLS:
        return f"{v:+.2%}"
    if col == "trades_per_year":
        return f"{v:.1f}"
    return f"{v:+.2f}"  # sharpe, sortino, calmar


def _render_markdown_table(table: pd.DataFrame) -> str:
    header = ["Series"] + [_COL_LABELS[c] for c in table.columns]
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + "|".join("---" for _ in header) + "|",
    ]
    for label, row in table.iterrows():
        vals = [_fmt_cell(c, row[c]) for c in table.columns]
        lines.append(f"| {label} | " + " | ".join(vals) + " |")
    return "\n".join(lines)


def _render_header(config_base: Config, variant_results: list[VariantResult]) -> str:
    end = config_base.end_date or date.today().isoformat()
    spec = get_pool(config_base.pool)
    bench_6040 = (
        f"listed fund `{config_base.benchmark_6040}`"
        if config_base.benchmark_6040
        else f"synthetic recipe `{spec.synthetic_6040}` (monthly-rebalanced, gross)"
    )
    lines = [
        "# Selection-rule comparison",
        "",
        f"- Pool: `{config_base.pool}`  |  Window: `{config_base.start_date}` → `{end}`",
        f"- Allocator: `{config_base.allocator}`  |  Rebalance frequency: "
        f"`{config_base.rebalance_frequency}`  |  Drift threshold: "
        f"`{config_base.drift_threshold}`  |  Execution policy: "
        f"`{config_base.execution_policy}`",
        f"- Benchmarks: B&H `{config_base.benchmark_bh}`  |  60/40 {bench_6040}",
        "- Strategy rows are **NET** of PFU tax (rate="
        f"{config_base.pfu_rate:.1%}) and transaction costs "
        f"({config_base.transaction_cost_bps:.1f} bps); benchmark rows "
        "(`S&P_BH`, `60_40`) are **GROSS** (no tax/costs).",
        "",
        "Variants:",
    ]
    for vr in variant_results:
        cfg = vr.config
        lines.append(
            f"  - `{vr.name}`: signal_rule=`{cfg.signal_rule}` "
            f"ma_window={cfg.ma_window} adx_threshold={cfg.adx_threshold} "
            f"dwell_days={cfg.dwell_days} momentum_overlay={cfg.momentum_overlay}"
        )
    lines.append("")
    return "\n".join(lines)


# -----------------------------------------------------------------------------
# Public entry point — importable, no subprocess required.
# -----------------------------------------------------------------------------
def compare(
    config_base: Config,
    variants: list[Variant] | None = None,
    *,
    write: bool = True,
    print_table: bool = True,
) -> pd.DataFrame:
    """Run every variant against ``config_base``'s window on shared data.

    Loads prices / risk-free **once** — they are identical across every
    variant, since only the signal rule (``signal_rule`` and its knobs)
    changes — then recomputes the selection panel and runs the full backtest
    (allocator + executor + PFU tax) per variant via :class:`Executor`.

    Returns a combined comparison table: one row per variant (net of tax +
    transaction costs) plus one row per benchmark (gross). As a side effect
    (unless ``write=False``), also renders the table + a header block as
    Markdown, prints it (unless ``print_table=False``), and writes it to
    ``{cache_dir}/compare_rules_{pool}_{start}_{end}.md``.

    Loaders hit the Parquet cache when warm and fetch via yfinance otherwise.
    """
    if variants is None:
        variants = VARIANTS

    logger.info("Loading prices + risk-free (cache-or-fetch)…")
    prices = load_prices(config_base)
    rf_series = load_risk_free(config_base)
    prices_with_rf = (
        pd.concat([prices, rf_series.rename(config_base.risk_free_asset)], axis=1)
        .sort_index()
        .ffill()
    )

    variant_results: list[VariantResult] = []
    for name, overrides in variants:
        cfg = config_base.model_copy(update=overrides)
        logger.info("Running variant %r (signal_rule=%s)…", name, cfg.signal_rule)
        variant_results.append(
            _run_variant(name, cfg, prices, rf_series, prices_with_rf)
        )

    table = _build_table(variant_results)
    md = _render_header(config_base, variant_results) + "\n" + _render_markdown_table(table)

    if print_table:
        print(md)
    if write:
        end = config_base.end_date or date.today().isoformat()
        # Non-default policy gets its own file so a drift_band run never
        # clobbers the flip_only baseline table for the same window.
        policy_tag = (
            "" if config_base.execution_policy == "flip_only"
            else f"_{config_base.execution_policy}"
        )
        out_path = (
            config_base.cache_dir
            / f"compare_rules_{config_base.pool}_{config_base.start_date}_{end}{policy_tag}.md"
        )
        config_base.cache_dir.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md)
        logger.info("Wrote %s", out_path)

    return table


# -----------------------------------------------------------------------------
# CLI
# -----------------------------------------------------------------------------
def _make_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="compare_rules",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--pool", choices=sorted(POOLS), default="us_proxy")
    p.add_argument(
        "--start-date", default=None,
        help="Default: the pool's own start_date (Config normalizes the format).",
    )
    p.add_argument("--end-date", default=None, help="Default: today (Config semantics).")
    p.add_argument("--cache-dir", type=Path, default=Path("cache"))
    p.add_argument("--allocator", choices=["ew", "inverse_vol", "hrp"], default=None)
    p.add_argument(
        "--rebalance-frequency",
        choices=["daily", "weekly", "monthly", "quarterly", "semi-annually", "yearly"],
        default=None,
        help="Default: Config's default (monthly).",
    )
    p.add_argument("--drift-threshold", type=float, default=None)
    p.add_argument(
        "--execution-policy", choices=["drift_band", "flip_only"], default=None,
        help="drift_band: band triggers a full re-band to target. "
             "flip_only (default): tax-aware — sell only on selection flips or to "
             "trim back to target+band; band is a cap, not a trigger.",
    )
    p.add_argument("-v", "--verbose", action="count", default=0)
    return p


def _config_from_args(args: argparse.Namespace) -> Config:
    overrides: dict = {
        "pool": args.pool,
        "start_date": args.start_date or get_pool(args.pool).start_date,
        "end_date": args.end_date,
        "cache_dir": args.cache_dir,
        "allocator": args.allocator,
        "rebalance_frequency": args.rebalance_frequency,
        "drift_threshold": args.drift_threshold,
        "execution_policy": args.execution_policy,
    }
    return Config.model_validate({k: v for k, v in overrides.items() if v is not None})


def main(argv: list[str] | None = None) -> int:
    args = _make_parser().parse_args(argv)
    level = logging.WARNING if args.verbose == 0 else (
        logging.INFO if args.verbose == 1 else logging.DEBUG
    )
    logging.basicConfig(level=level, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    config_base = _config_from_args(args)
    compare(config_base)
    return 0


if __name__ == "__main__":
    sys.exit(main())
