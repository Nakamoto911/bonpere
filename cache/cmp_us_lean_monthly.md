# Selection-rule comparison

- Pool: `us_proxy_lean`  |  Window: `2007-01-01` → `2026-07-12`
- Allocator: `ew`  |  Rebalance frequency: `monthly`  |  Drift threshold: `0.2`  |  Execution policy: `flip_only`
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
| ma200 | +6.79% | +0.76 | +0.81 | -22.09% | +0.31 | +9.20% | +302.27% | +89.29% | +5.56% | 17.5 |
| ma200_adx@20 | +6.74% | +0.76 | +0.80 | -22.63% | +0.30 | +9.20% | +299.90% | +89.69% | +5.51% | 17.3 |
| ma200_adx@25 | +6.92% | +0.76 | +0.81 | -21.37% | +0.32 | +9.38% | +282.70% | +94.85% | +5.17% | 18.8 |
| ma200_adx@20+dwell5 | +6.98% | +0.76 | +0.83 | -21.36% | +0.33 | +9.41% | +277.01% | +94.88% | +5.05% | 16.9 |
| ma200_adx@20+momentum | +5.63% | +0.65 | +0.68 | -28.95% | +0.19 | +9.07% | +370.59% | +63.79% | +5.97% | 17.3 |
| S&P_BH | +8.99% | +0.54 | +0.65 | -56.78% | +0.16 | +19.73% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +6.57% | +0.59 | +0.70 | -41.12% | +0.16 | +12.13% | +0.00% | +0.00% | +0.00% | 0.0 |