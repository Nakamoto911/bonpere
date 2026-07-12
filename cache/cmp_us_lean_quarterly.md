# Selection-rule comparison

- Pool: `us_proxy_lean`  |  Window: `2007-01-01` → `2026-07-12`
- Allocator: `ew`  |  Rebalance frequency: `quarterly`  |  Drift threshold: `0.2`  |  Execution policy: `flip_only`
- Benchmarks: B&H `^GSPC`  |  60/40 listed fund `VSMGX`
- Strategy rows are **NET** of PFU tax (rate=31.4%) and transaction costs (5.0 bps); benchmark rows (`S&P_BH`, `60_40`) are **GROSS** (no tax/costs).

Variants:
  - `ma200`: signal_rule=`ma200` ma_window=200 adx_threshold=20.0 dwell_days=0 momentum_overlay=False
  - `ma200_adx@20`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=20.0 dwell_days=0 momentum_overlay=False
  - `ma200_adx@25`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=25.0 dwell_days=0 momentum_overlay=False
  - `ma200_adx@20+dwell5`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=20.0 dwell_days=5 momentum_overlay=False
  - `ma200_adx@20+momentum`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=20.0 dwell_days=0 momentum_overlay=True

| Series | CAGR | Sharpe | Sortino | MDD | Calmar | Ann. Vol | Ann. Turnover | Tax Drag | TC Drag | Trades/yr |
|---|---|---|---|---|---|---|---|---|---|---|
| ma200 | +6.42% | +0.71 | +0.77 | -26.27% | +0.24 | +9.38% | +194.09% | +86.07% | +3.54% | 9.9 |
| ma200_adx@20 | +6.56% | +0.74 | +0.79 | -21.08% | +0.31 | +9.21% | +181.07% | +86.39% | +3.30% | 9.4 |
| ma200_adx@25 | +6.48% | +0.69 | +0.75 | -24.97% | +0.26 | +9.74% | +195.07% | +83.97% | +3.39% | 11.1 |
| ma200_adx@20+dwell5 | +6.25% | +0.69 | +0.76 | -25.97% | +0.24 | +9.39% | +191.72% | +76.07% | +3.28% | 9.8 |
| ma200_adx@20+momentum | +5.12% | +0.58 | +0.61 | -24.67% | +0.21 | +9.30% | +215.32% | +53.47% | +3.19% | 9.6 |
| S&P_BH | +8.99% | +0.54 | +0.65 | -56.78% | +0.16 | +19.73% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +6.57% | +0.59 | +0.70 | -41.12% | +0.16 | +12.13% | +0.00% | +0.00% | +0.00% | 0.0 |