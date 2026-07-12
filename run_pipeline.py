"""CLI entry point — the full bonpere sequence.

Subcommands (``--phase``):

    data      : load + clean + cache prices for the configured pool
    signals   : apply the configured selection rule + emit the daily panel
    backtest  : run the tax-aware executor over the selection panel
    report    : compute metrics vs the gross benchmarks + write the markdown report
    all       : run the full data → signals → backtest → report sequence

The markdown report lands under
``{cache_dir}/report_{pool}_{start}_{end}_{feature_version}.md``
(see :func:`bonpere.performance.write_report`); the backtest phase also
persists the NAV and trade blotter as Parquet next to it.

Ported from xgb-hrp's ``run_pipeline.py`` with the regime/forecast/select
phases collapsed into the single ``signals`` phase (no model, no
probabilities — see SPEC.md §1) and the risk monitor / eval gate removed.
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

import pandas as pd

from bonpere.config import Config
from bonpere.data import load_prices, load_risk_free
from bonpere.executor import BacktestResult, Executor
from bonpere.performance import build_report, write_report
from bonpere.pools import POOLS, get_pool
from bonpere.signals import apply_rule

PHASES = ("data", "signals", "backtest", "report", "all")


def _make_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="run_pipeline", description=__doc__)
    p.add_argument("--phase", choices=PHASES, default="all")
    p.add_argument("--pool", choices=sorted(POOLS), default="us_proxy")
    p.add_argument(
        "--start-date", default=None,
        help="Default: the pool's own start_date (us_proxy* 2007-01-01, eur_ucits* 2010-01-01).",
    )
    p.add_argument("--end-date", default=None, help="Default: today (Config semantics).")
    p.add_argument("--cache-dir", type=Path, default=Path("cache"))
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


def _config_from_args(args: argparse.Namespace) -> Config:
    overrides: dict = {
        "pool": args.pool,
        "start_date": args.start_date or get_pool(args.pool).start_date,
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


def _phase_data(cfg: Config, force_refresh: bool) -> pd.DataFrame:
    t0 = time.perf_counter()
    prices = load_prices(cfg, force_refresh=force_refresh)
    dt = time.perf_counter() - t0
    print(
        f"[data] prices shape={prices.shape} "
        f"first={prices.index.min().date()} last={prices.index.max().date()} "
        f"elapsed={dt:.2f}s"
    )
    return prices


def _phase_signals(cfg: Config, prices: pd.DataFrame, force_refresh: bool) -> pd.DataFrame:
    t0 = time.perf_counter()
    rf_prices = (
        load_risk_free(cfg, force_refresh=force_refresh) if cfg.momentum_overlay else None
    )
    panel = apply_rule(prices, cfg, rf_prices=rf_prices)
    dt = time.perf_counter() - t0
    daily_selected = panel.groupby("date")["selected"].sum()
    print(
        f"[signals] rule={cfg.signal_rule} adx_threshold={cfg.adx_threshold} "
        f"dwell_days={cfg.dwell_days} momentum_overlay={cfg.momentum_overlay} "
        f"symbols={panel['symbol'].nunique()} dates={daily_selected.shape[0]} "
        f"avg_selected={daily_selected.mean():.2f} "
        f"empty_dates={(daily_selected == 0).sum()} elapsed={dt:.2f}s"
    )
    return panel


def _phase_backtest(
    cfg: Config, prices: pd.DataFrame, panel: pd.DataFrame, force_refresh: bool
) -> tuple[BacktestResult, pd.DataFrame]:
    rf_series = load_risk_free(cfg, force_refresh=force_refresh)
    prices_with_rf = (
        pd.concat([prices, rf_series.rename(cfg.risk_free_asset)], axis=1)
        .sort_index()
        .ffill()  # pad weekends/holiday mismatches
    )
    t0 = time.perf_counter()
    result = Executor(config=cfg, prices=prices_with_rf, selection_panel=panel).run()
    dt = time.perf_counter() - t0

    out_dir = cfg.cache_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    end_str = cfg.end_date or pd.Timestamp.today().date().isoformat()
    result.nav.to_frame("nav").to_parquet(
        out_dir / f"nav_{cfg.pool}_{cfg.start_date}_{end_str}_{cfg.feature_version}.parquet"
    )
    if not result.trades.empty:
        result.trades.to_parquet(
            out_dir / f"trades_{cfg.pool}_{cfg.start_date}_{end_str}_{cfg.feature_version}.parquet"
        )

    nav = result.nav
    cum_return = nav.iloc[-1] / nav.iloc[0] - 1.0
    daily_ret = nav.pct_change().dropna()
    vol_ann = float(daily_ret.std() * (252 ** 0.5))
    sharpe = (
        float(daily_ret.mean() / daily_ret.std() * (252 ** 0.5))
        if daily_ret.std() > 0 else 0.0
    )
    mdd = float((nav / nav.cummax() - 1.0).min())
    print(
        f"[backtest] nav_final=${nav.iloc[-1]:,.0f} cum_return={cum_return:+.2%} "
        f"vol_ann={vol_ann:.2%} sharpe={sharpe:.2f} mdd={mdd:.2%}"
    )
    print(
        f"           trades={len(result.trades)} total_tc=${result.total_tc:,.0f} "
        f"total_tax=${result.total_tax:,.0f} "
        f"carryforward=${result.final_carryforward:,.0f} elapsed={dt:.2f}s"
    )
    return result, prices_with_rf


def _phase_report(
    cfg: Config,
    result: BacktestResult,
    prices_with_rf: pd.DataFrame | None,
    force_refresh: bool,
) -> Path:
    t0 = time.perf_counter()
    report = build_report(
        cfg, result,
        prices_with_rf=prices_with_rf,
        initial_capital=cfg.initial_capital,
        force_refresh=force_refresh,
    )
    report_path = write_report(report, cfg.cache_dir)
    m = report.strategy_metrics
    dt = time.perf_counter() - t0
    print(
        f"[report] report={report_path} cagr={m['cagr']:+.2%} sharpe={m['sharpe']:+.2f} "
        f"mdd={m['mdd']:+.2%} trades_per_year={m.get('trades_per_year', 0.0):.1f} "
        f"elapsed={dt:.2f}s"
    )
    return report_path


def main(argv: list[str] | None = None) -> int:
    args = _make_parser().parse_args(argv)
    level = logging.WARNING if args.verbose == 0 else (
        logging.INFO if args.verbose == 1 else logging.DEBUG
    )
    logging.basicConfig(
        level=level, format="%(asctime)s %(name)s %(levelname)s %(message)s"
    )
    cfg = _config_from_args(args)
    print(
        f"pool={cfg.pool} window=[{cfg.start_date}, {cfg.end_date or 'today'}] "
        f"cache_dir={cfg.cache_dir} rule={cfg.signal_rule} allocator={cfg.allocator} "
        f"rebalance={cfg.rebalance_frequency} policy={cfg.execution_policy}"
    )

    prices: pd.DataFrame | None = None
    panel: pd.DataFrame | None = None
    result: BacktestResult | None = None
    prices_with_rf: pd.DataFrame | None = None

    if args.phase in ("data", "all"):
        prices = _phase_data(cfg, args.force_refresh)
    if args.phase in ("signals", "backtest", "report", "all"):
        if prices is None:
            prices = load_prices(cfg)  # warm-cache hit
        panel = _phase_signals(cfg, prices, args.force_refresh)
    if args.phase in ("backtest", "report", "all"):
        assert prices is not None and panel is not None
        result, prices_with_rf = _phase_backtest(cfg, prices, panel, args.force_refresh)
    if args.phase in ("report", "all"):
        if result is None:
            print("[report] no backtest result available; run --phase backtest first.")
            return 1
        _phase_report(cfg, result, prices_with_rf, args.force_refresh)
    return 0


if __name__ == "__main__":
    sys.exit(main())
