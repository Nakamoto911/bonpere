# bonpere

Tax-first multi-asset trend system for a French private investor (CTO):
MA200(+ADX) trend signals over a broad ETF book, risk-off into **XEON**,
tax-aware `flip_only` execution with AVCO/PMP cost basis and PFU. Built on the
empirical verdicts of the `xgb-hrp` project (trend beats regime; tax churn is
the binding constraint; no daily risk monitor).

See [SPEC.md](SPEC.md) for the strategy definition and acceptance criteria,
and [docs/PORTING.md](docs/PORTING.md) for the xgb-hrp → bonpere port contract.

## Quick start

```bash
python3.11 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest                      # unit tests (offline)
.venv/bin/python scripts/verify_universe.py     # check EUR UCITS ticker data
.venv/bin/python run_pipeline.py --pool us_proxy    # fetch data + backtest + report
.venv/bin/python scripts/compare_rules.py --pool us_proxy   # rule comparison table
```

Layout: `bonpere/` (config, pools, data, signals, allocator, executor,
performance) · `scripts/` (compare_rules, sweep, verify_universe) · `tests/` ·
`cache/` (parquet price caches + reports).

Research artifacts and run logs accumulate in `MEMORY.md` (same convention as
xgb-hrp: newest first, tables link to `cache/`).
