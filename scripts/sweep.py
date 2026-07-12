"""Grid-sweep driver over the SPEC §4 axes — signal × cadence × band × sizing,
one combined tidy table + Markdown report.

Runs the **full portfolio backtest** (signals + allocator + tax-aware
executor) for every point in the hard-coded grid of

    ma_window × adx_threshold × dwell_days × momentum_overlay        (signal)
    × rebalance_frequency                                            (cadence)
    × drift_threshold                                                (band)
    × allocator                                                      (sizing)

with ``execution_policy`` fixed to ``flip_only`` and no risk monitor (SPEC §4:
"Fixed: flip_only; no monitor"). Configs run in parallel via
``ProcessPoolExecutor``; a failure in one config is logged and skipped rather
than aborting the sweep.

The driver pre-warms the Parquet price / risk-free / benchmark caches once in
the parent (fetching via yfinance if cold) so the spawned workers only ever
read warm caches — every grid point shares the same price panel; only the
signal/cadence/band/sizing knobs differ.

Usage::

    python scripts/sweep.py --pool us_proxy
    python scripts/sweep.py --dry-run            # list the grid, exit
    python scripts/sweep.py --limit 2            # smoke test
"""
from __future__ import annotations

import argparse
import concurrent.futures
import itertools
import logging
import os
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd

# Make both this script's directory (for `from compare_rules import ...`) and
# the repo root (for `from bonpere...` regardless of caller cwd) importable.
_SCRIPT_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPT_DIR.parent
for _p in (_SCRIPT_DIR, _REPO_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from compare_rules import _COL_LABELS, _METRIC_COLS, _fmt_cell  # noqa: E402

from bonpere.config import Config  # noqa: E402
from bonpere.data import load_benchmarks, load_prices, load_risk_free  # noqa: E402
from bonpere.executor import Executor  # noqa: E402
from bonpere.performance import build_report  # noqa: E402
from bonpere.pools import POOLS, get_pool  # noqa: E402
from bonpere.signals import apply_rule  # noqa: E402

logger = logging.getLogger(__name__)

# -----------------------------------------------------------------------------
# Grid definitions — SPEC §4 axes ("decide by robustness, not the peak").
# -----------------------------------------------------------------------------
# A grid point is a plain, picklable dict of overrides — deliberately not a
# class, so ProcessPoolExecutor's spawn-based workers can build the Config
# themselves without needing anything more than this module's top-level state.
GridPoint = dict[str, object]

# Signal axes. adx_threshold=0 disables the gate, so the rule stays
# `ma200_adx` throughout — 0 reproduces `ma200` exactly (signals.py contract).
MA_WINDOWS: list[int] = [150, 200]
ADX_THRESHOLDS: list[float] = [0.0, 20.0, 25.0]
DWELL_DAYS: list[int] = [0, 5, 10]
MOMENTUM_OVERLAYS: list[bool] = [False, True]
# Cadence / band / sizing axes.
REBALANCE_FREQUENCIES: list[str] = ["monthly", "quarterly"]
DRIFT_THRESHOLDS: list[float] = [0.10, 0.15, 0.20, 0.25]
ALLOCATORS: list[str] = ["ew", "inverse_vol", "hrp"]

_BENCHMARK_NAMES: tuple[str, ...] = ("S&P_BH", "60_40")
_AXIS_COLS: list[str] = [
    "ma_window", "adx_threshold", "dwell_days", "momentum_overlay",
    "rebalance_frequency", "drift_threshold", "allocator",
]
_TIDY_COLS: list[str] = [*_AXIS_COLS, "series", *_METRIC_COLS]


def _build_grid() -> list[GridPoint]:
    """864 configs: signal (36) × cadence (2) × band (4) × sizing (3).

    Deterministic ``itertools.product`` order (ma_window outermost, allocator
    innermost) — matches the order the fields are listed above.
    """
    return [
        {
            "ma_window": mw,
            "adx_threshold": adx,
            "dwell_days": dw,
            "momentum_overlay": mom,
            "rebalance_frequency": f,
            "drift_threshold": d,
            "allocator": a,
        }
        for mw, adx, dw, mom, f, d, a in itertools.product(
            MA_WINDOWS, ADX_THRESHOLDS, DWELL_DAYS, MOMENTUM_OVERLAYS,
            REBALANCE_FREQUENCIES, DRIFT_THRESHOLDS, ALLOCATORS,
        )
    ]


def _label(point: GridPoint) -> str:
    return (
        f"ma={point['ma_window']}, adx={point['adx_threshold']}, "
        f"dwell={point['dwell_days']}, mom={point['momentum_overlay']}, "
        f"freq={point['rebalance_frequency']}, band={point['drift_threshold']}, "
        f"alloc={point['allocator']}"
    )


# -----------------------------------------------------------------------------
# Worker — module top-level, plain picklable arguments (macOS spawn safe).
# -----------------------------------------------------------------------------
def _worker_init(log_level: int) -> None:
    """Configure logging inside each worker process (spawn doesn't inherit it)."""
    logging.basicConfig(level=log_level, format="%(asctime)s %(name)s %(levelname)s %(message)s")


def _run_grid_point(
    point: GridPoint,
    base_kwargs: dict[str, object],
) -> tuple[GridPoint, list[dict[str, object]]]:
    """Build the Config for one grid point and run the full backtest on it.

    Runs in a separate process — takes only picklable plain data
    (``point``/``base_kwargs`` dicts) and reconstructs everything else
    (config, data, panel) locally from the warm Parquet caches. Returns
    ``(point, records)`` where ``records`` is one ``{"series": ..., metrics}``
    dict for the strategy plus one per gross benchmark, keeping the pickled
    payload simple.
    """
    overrides: dict[str, object] = {
        k: v for k, v in base_kwargs.items() if v is not None
    }
    overrides.update(point)
    overrides["signal_rule"] = "ma200_adx"     # threshold 0 ≡ ma200 (SPEC §1)
    overrides["execution_policy"] = "flip_only"  # fixed by SPEC §4
    cfg = Config.model_validate(overrides)

    prices = load_prices(cfg)
    rf_series = load_risk_free(cfg)
    panel = apply_rule(prices, cfg, rf_prices=rf_series)
    prices_with_rf = (
        pd.concat([prices, rf_series.rename(cfg.risk_free_asset)], axis=1)
        .sort_index()
        .ffill()
    )
    result = Executor(config=cfg, prices=prices_with_rf, selection_panel=panel).run()
    report = build_report(
        cfg, result,
        prices_with_rf=prices_with_rf,
        initial_capital=cfg.initial_capital,
    )

    records: list[dict[str, object]] = []
    m = report.strategy_metrics
    records.append({"series": "strategy", **{c: m.get(c, float("nan")) for c in _METRIC_COLS}})
    for bench_name, bm in report.benchmark_metrics.items():
        records.append({
            "series": bench_name,
            **{c: bm.get(c, float("nan")) for c in _METRIC_COLS},
            # Not applicable to a static gross benchmark — 0, not NaN.
            "turnover_annual": 0.0,
            "tax_drag": bm.get("tax_drag", 0.0),
            "tc_drag": bm.get("tc_drag", 0.0),
            "trades_per_year": 0.0,
        })
    return point, records


# -----------------------------------------------------------------------------
# Sweep driver — importable, no subprocess required.
# -----------------------------------------------------------------------------
def run_sweep(
    grid: list[GridPoint],
    *,
    pool: str,
    start_date: str,
    end_date: str | None,
    cache_dir: Path,
    jobs: int,
    log_level: int = logging.INFO,
) -> tuple[pd.DataFrame, list[GridPoint]]:
    """Run every grid point in parallel and aggregate into one tidy DataFrame.

    Returns ``(tidy, failed)``: ``tidy`` has columns ``_TIDY_COLS`` with the
    benchmark rows once at the top (axis columns = "benchmark" / NaN) followed
    by one strategy row per grid point in grid order. ``failed`` lists the
    grid points whose config raised (already logged) so the caller can report
    a nonzero exit code.
    """
    base_kwargs: dict[str, object] = {
        "pool": pool, "start_date": start_date, "end_date": end_date, "cache_dir": cache_dir,
    }

    # Pre-warm the shared Parquet caches once in the parent, so spawned
    # workers never race each other to fetch the same panel.
    warm_cfg = Config.model_validate({k: v for k, v in base_kwargs.items() if v is not None})
    logger.info("Pre-warming caches (prices, risk-free, benchmarks)…")
    load_prices(warm_cfg)
    load_risk_free(warm_cfg)
    load_benchmarks(warm_cfg)

    n = len(grid)
    t0 = time.perf_counter()
    records_by_idx: dict[int, list[dict[str, object]]] = {}
    failed: list[GridPoint] = []

    with concurrent.futures.ProcessPoolExecutor(
        max_workers=jobs, initializer=_worker_init, initargs=(log_level,)
    ) as executor:
        future_to_idx = {
            executor.submit(_run_grid_point, point, base_kwargs): idx
            for idx, point in enumerate(grid)
        }
        done = 0
        for future in concurrent.futures.as_completed(future_to_idx):
            idx = future_to_idx[future]
            point = grid[idx]
            done += 1
            elapsed = time.perf_counter() - t0
            try:
                _, records = future.result()
            except Exception:
                logger.exception("config failed: %s", _label(point))
                failed.append(point)
                continue
            records_by_idx[idx] = records
            logger.info("config %d/%d done (%s) elapsed=%.1fs", done, n, _label(point), elapsed)

    benchmark_rows: dict[str, dict[str, object]] = {}
    grid_rows: list[dict[str, object]] = []
    for idx, point in enumerate(grid):
        records = records_by_idx.get(idx)
        if records is None:
            continue
        for rec in records:
            series = rec["series"]
            metrics = {c: rec[c] for c in _METRIC_COLS}
            if series in _BENCHMARK_NAMES:
                if series not in benchmark_rows:
                    benchmark_rows[series] = {
                        "ma_window": "benchmark",
                        "adx_threshold": float("nan"),
                        "dwell_days": "benchmark",
                        "momentum_overlay": "benchmark",
                        "rebalance_frequency": "benchmark",
                        "drift_threshold": float("nan"),
                        "allocator": "benchmark",
                        "series": series,
                        **metrics,
                    }
                continue
            grid_rows.append({**{c: point[c] for c in _AXIS_COLS}, "series": series, **metrics})

    bench_list = [benchmark_rows[name] for name in _BENCHMARK_NAMES if name in benchmark_rows]
    tidy = pd.DataFrame(bench_list + grid_rows, columns=_TIDY_COLS)
    return tidy, failed


# -----------------------------------------------------------------------------
# Markdown rendering — label columns rendered locally; metric columns reuse
# compare_rules._fmt_cell so the two reports stay visually consistent.
# -----------------------------------------------------------------------------
_LABEL_COLS: list[str] = [*_AXIS_COLS, "series"]
_LABEL_HEADERS: dict[str, str] = {
    "ma_window": "MA", "adx_threshold": "ADX", "dwell_days": "Dwell",
    "momentum_overlay": "Momentum", "rebalance_frequency": "Rebalance",
    "drift_threshold": "Band", "allocator": "Allocator", "series": "Series",
}


def _fmt_label_cell(col: str, v: object) -> str:
    if col in ("adx_threshold", "drift_threshold"):
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return "—"  # em dash
        return f"{float(v):g}"
    return str(v)


def _render_sweep_table(df: pd.DataFrame) -> str:
    header = [_LABEL_HEADERS[c] for c in _LABEL_COLS] + [_COL_LABELS[c] for c in _METRIC_COLS]
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + "|".join("---" for _ in header) + "|",
    ]
    for _, row in df.iterrows():
        vals = [_fmt_label_cell(c, row[c]) for c in _LABEL_COLS]
        vals += [_fmt_cell(c, row[c]) for c in _METRIC_COLS]
        lines.append("| " + " | ".join(vals) + " |")
    return "\n".join(lines)


def _render_sweep_markdown(
    tidy: pd.DataFrame,
    *,
    pool: str,
    start_date: str,
    end: str,
    n_configs: int,
    failed: list[GridPoint],
) -> str:
    ref = Config()  # only used for the (unswept) tax/cost defaults below
    lines = [
        "# Signal / cadence / band / sizing grid sweep (SPEC §4)",
        "",
        f"- Pool: `{pool}`  |  Window: `{start_date}` → `{end}`",
        f"- Grid ({n_configs} configs): ma_window=`{MA_WINDOWS}` × "
        f"adx_threshold=`{ADX_THRESHOLDS}` × dwell_days=`{DWELL_DAYS}` × "
        f"momentum_overlay=`{MOMENTUM_OVERLAYS}` × "
        f"rebalance_frequency=`{REBALANCE_FREQUENCIES}` × "
        f"drift_threshold=`{DRIFT_THRESHOLDS}` × allocator=`{ALLOCATORS}`",
        "- Fixed: execution_policy=`flip_only`; signal_rule=`ma200_adx` "
        "(adx_threshold=0 ≡ `ma200`); no risk monitor.",
        f"- Strategy rows are **NET** of PFU tax (rate={ref.pfu_rate:.1%}) and transaction "
        f"costs ({ref.transaction_cost_bps:.1f} bps); benchmark rows (`S&P_BH`, `60_40`) are "
        "**GROSS** (no tax/costs) and listed once — they don't vary by grid point.",
    ]
    if failed:
        lines.append(
            f"- **{len(failed)} config(s) failed** and are omitted below: "
            + "; ".join(_label(p) for p in failed)
        )
    lines.append("")

    sorted_tidy = tidy.sort_values("cagr", ascending=False, na_position="last")
    lines.append(_render_sweep_table(sorted_tidy))
    return "\n".join(lines)


# -----------------------------------------------------------------------------
# CLI
# -----------------------------------------------------------------------------
def _default_jobs() -> int:
    cpu = os.cpu_count() or 4
    return max(1, min(6, cpu - 2))


def _make_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sweep",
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
    p.add_argument(
        "--jobs", type=int, default=_default_jobs(),
        help="Parallel worker processes (default: min(6, cpu_count - 2), floored at 1).",
    )
    p.add_argument(
        "--limit", type=int, default=None,
        help="Run only the first N grid configs (smoke test).",
    )
    p.add_argument(
        "--dry-run", action="store_true",
        help="Print the grid and exit without running anything.",
    )
    p.add_argument("-v", "--verbose", action="count", default=0)
    return p


def _print_dry_run(grid: list[GridPoint]) -> None:
    print(f"Sweep grid ({len(grid)} configs):")
    for i, point in enumerate(grid, start=1):
        print(f"  {i:3d}. {_label(point)}")


def main(argv: list[str] | None = None) -> int:
    args = _make_parser().parse_args(argv)
    # Long-running batch tool: INFO by default so progress is always visible.
    level = logging.INFO if args.verbose == 0 else logging.DEBUG
    logging.basicConfig(level=level, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    grid = _build_grid()
    if args.limit is not None:
        grid = grid[: max(args.limit, 0)]

    if args.dry_run:
        _print_dry_run(grid)
        return 0

    jobs = max(1, args.jobs)
    start_date = args.start_date or get_pool(args.pool).start_date
    end = args.end_date or date.today().isoformat()
    logger.info(
        "Starting sweep: pool=%s window=%s→%s configs=%d jobs=%d cache_dir=%s",
        args.pool, start_date, end, len(grid), jobs, args.cache_dir,
    )

    tidy, failed = run_sweep(
        grid,
        pool=args.pool, start_date=start_date, end_date=args.end_date,
        cache_dir=args.cache_dir, jobs=jobs, log_level=level,
    )

    args.cache_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.cache_dir / f"sweep_{args.pool}_{start_date}_{end}.csv"
    md_path = args.cache_dir / f"sweep_{args.pool}_{start_date}_{end}.md"

    tidy.to_csv(csv_path, index=False)
    logger.info("Wrote %s", csv_path)

    md = _render_sweep_markdown(
        tidy, pool=args.pool, start_date=start_date, end=end,
        n_configs=len(grid), failed=failed,
    )
    md_path.write_text(md)
    logger.info("Wrote %s", md_path)

    print(md)

    if failed:
        logger.error("%d/%d configs failed: %s", len(failed), len(grid), [_label(p) for p in failed])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
