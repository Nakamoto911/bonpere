# Selection-rule comparison

- Pool: `eur_ucits_lean`  |  Window: `2010-01-01` → `2026-07-12`
- Allocator: `ew`  |  Rebalance frequency: `quarterly`  |  Drift threshold: `0.2`  |  Execution policy: `flip_only`
- Benchmarks: B&H `EUNL.DE`  |  60/40 synthetic recipe `{'EUNL.DE': 0.6, 'EUNH.DE': 0.4}` (monthly-rebalanced, gross)
- Strategy rows are **NET** of PFU tax (rate=31.4%) and transaction costs (5.0 bps); benchmark rows (`S&P_BH`, `60_40`) are **GROSS** (no tax/costs).

Variants:
  - `ma200`: signal_rule=`ma200` ma_window=200 adx_threshold=20.0 dwell_days=0 momentum_overlay=False
  - `ma200_adx@20`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=20.0 dwell_days=0 momentum_overlay=False
  - `ma200_adx@25`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=25.0 dwell_days=0 momentum_overlay=False
  - `ma200_adx@20+dwell5`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=20.0 dwell_days=5 momentum_overlay=False
  - `ma200_adx@20+momentum`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=20.0 dwell_days=0 momentum_overlay=True

| Series | CAGR | Sharpe | Sortino | MDD | Calmar | Ann. Vol | Ann. Turnover | Tax Drag | TC Drag | Trades/yr |
|---|---|---|---|---|---|---|---|---|---|---|
| ma200 | +5.30% | +0.77 | +0.81 | -19.99% | +0.27 | +6.99% | +190.88% | +34.26% | +2.33% | 11.6 |
| ma200_adx@20 | +5.26% | +0.76 | +0.81 | -18.05% | +0.29 | +7.03% | +191.90% | +33.84% | +2.34% | 11.6 |
| ma200_adx@25 | +4.39% | +0.65 | +0.68 | -20.03% | +0.22 | +7.02% | +197.54% | +24.15% | +2.25% | 12.7 |
| ma200_adx@20+dwell5 | +5.61% | +0.84 | +0.88 | -17.65% | +0.32 | +6.80% | +204.56% | +31.01% | +2.51% | 13.3 |
| ma200_adx@20+momentum | +5.16% | +0.73 | +0.75 | -19.51% | +0.26 | +7.28% | +221.73% | +30.27% | +2.67% | 11.5 |
| S&P_BH | +12.34% | +0.83 | +1.03 | -33.63% | +0.37 | +15.39% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +7.98% | +1.17 | +1.23 | -20.14% | +0.40 | +6.75% | +0.00% | +0.00% | +0.00% | 0.0 |