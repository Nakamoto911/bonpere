"""Drift-band executor + AVCO ledger — SPEC.md execution layer.

Walks the backtest window day-by-day. At each business day:

1. Mark portfolio to market.
2. If today is a scheduled rebalance, sample the selection panel as-of
   today's close, run the allocator and trade to the target weights
   per ``config.execution_policy``: ``drift_band`` (the band is
   a trigger; any |Δw| ≥ config.drift_threshold trades fully to target)
   or ``flip_only`` (tax-aware — sells only on selection flips or to
   trim an overweight back to target + band; the band is a cap, never a
   trigger for gain realization).
3. At year-end roll-over, settle the annual tax on net realized gains
   against the vintage-aged loss carryforward.

The ledger is **true AVCO**: transaction costs roll into the cost basis
(French PMP convention), partial sells leave avg_cost unchanged, full
sells reset it. Losses are tagged with the year they realized and expire
after ``config.loss_carryforward_years`` (default 10).

Execution timing is same-close: the signal is read at t close, the trade
fills at t close, returns accrue from t+1.
"""
from __future__ import annotations

import logging
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from bonpere.allocator import allocate
from bonpere.config import Config

logger = logging.getLogger(__name__)


# -----------------------------------------------------------------------------
# AVCO ledger
# -----------------------------------------------------------------------------
@dataclass
class AVCOLedger:
    """Average-cost ledger per asset. Cost basis stored as dollar total,
    units stored separately; avg_cost = basis / units.

    On a buy of Δu at price p with transaction cost tc (positive scalar):
        basis  += Δu * p + tc       # TC rolls into PMP (French convention)
        units  += Δu

    On a sell of Δu at price p:
        frac           = Δu / units
        basis_sold     = basis * frac
        realized_gain  = Δu * p - basis_sold
        basis  -= basis_sold
        units  -= Δu
        # avg_cost = basis/units is unchanged for a partial sell ✓
    """

    units: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    basis: dict[str, float] = field(default_factory=lambda: defaultdict(float))

    def buy(self, symbol: str, delta_units: float, price: float, tc: float) -> None:
        if delta_units <= 0:
            raise ValueError(f"buy expects delta_units > 0, got {delta_units}")
        self.units[symbol] += delta_units
        self.basis[symbol] += delta_units * price + tc

    def sell(self, symbol: str, delta_units: float, price: float) -> float:
        """Return the realized gain on the sold portion (gross, before tax/TC)."""
        if delta_units <= 0:
            raise ValueError(f"sell expects delta_units > 0, got {delta_units}")
        held = self.units.get(symbol, 0.0)
        if delta_units > held + 1e-9:
            raise ValueError(f"oversell {symbol}: held={held}, asked={delta_units}")
        frac = min(1.0, delta_units / held) if held > 0 else 1.0
        basis_sold = self.basis.get(symbol, 0.0) * frac
        proceeds = delta_units * price
        realized = proceeds - basis_sold
        self.units[symbol] = held - delta_units
        self.basis[symbol] = self.basis.get(symbol, 0.0) - basis_sold
        if self.units[symbol] <= 1e-9:
            # Full sale: zero out residuals.
            self.units[symbol] = 0.0
            self.basis[symbol] = 0.0
        return realized

    def avg_cost(self, symbol: str) -> float:
        u = self.units.get(symbol, 0.0)
        if u <= 0:
            return float("nan")
        return self.basis[symbol] / u


# -----------------------------------------------------------------------------
# Tax book — vintage-aged carryforward + annual settlement
# -----------------------------------------------------------------------------
@dataclass
class TaxBook:
    pfu_rate: float
    carryforward_years: int
    # ordered by vintage year (insertion order). Value is the *positive* loss amount.
    carryforward: OrderedDict[int, float] = field(default_factory=OrderedDict)
    # accumulators for the current calendar year
    year_realized: float = 0.0  # running sum of (gains - losses) for current year
    # historical record
    history: list[dict] = field(default_factory=list)

    def record_realized(self, year: int, amount: float) -> None:
        self.year_realized += amount  # positive=gain, negative=loss

    def settle_year(self, year: int) -> float:
        """Apply this year's net realized P&L to the carryforward and compute tax due.

        Returns the tax due (always >= 0). Side-effects update the carryforward
        ledger and append a row to ``history``.
        """
        net = self.year_realized
        tax_due = 0.0
        applied_carryforward = 0.0

        if net > 0:
            # Drain oldest carryforward first (FIFO across vintages).
            remaining = net
            to_drop: list[int] = []
            for vintage, loss_amt in self.carryforward.items():
                if remaining <= 0:
                    break
                used = min(loss_amt, remaining)
                self.carryforward[vintage] = loss_amt - used
                remaining -= used
                applied_carryforward += used
                if self.carryforward[vintage] <= 1e-9:
                    to_drop.append(vintage)
            for v in to_drop:
                del self.carryforward[v]
            tax_due = max(0.0, remaining) * self.pfu_rate
        elif net < 0:
            # Add this year's loss as a new vintage.
            self.carryforward[year] = self.carryforward.get(year, 0.0) + abs(net)

        # Expire old vintages.
        cutoff = year - self.carryforward_years
        expired: list[int] = [v for v in self.carryforward if v <= cutoff]
        for v in expired:
            del self.carryforward[v]

        self.history.append(
            {
                "year": year,
                "net_realized": net,
                "applied_carryforward": applied_carryforward,
                "tax_due": tax_due,
                "carryforward_outstanding": sum(self.carryforward.values()),
                "expired_vintages": expired,
            }
        )
        self.year_realized = 0.0
        return tax_due


# -----------------------------------------------------------------------------
# Backtest output bundle
# -----------------------------------------------------------------------------
@dataclass
class BacktestResult:
    nav: pd.Series                   # daily NAV (post-tax, post-TC)
    weights: pd.DataFrame            # date × symbol weight matrix at close
    trades: pd.DataFrame             # one row per executed leg
    tax_history: pd.DataFrame        # year-end tax accruals
    total_tc: float
    total_tax: float
    final_carryforward: float


# -----------------------------------------------------------------------------
# Executor
# -----------------------------------------------------------------------------
@dataclass
class Executor:
    config: Config
    prices: pd.DataFrame            # date × symbol close prices (incl. risk-free)
    selection_panel: pd.DataFrame   # long-form [symbol, date, selected] from signals.apply_rule
    initial_capital: float | None = None  # None → config.initial_capital

    def __post_init__(self) -> None:
        if self.initial_capital is None:
            self.initial_capital = self.config.initial_capital

    def _rebalance_dates(self, index: pd.DatetimeIndex) -> set[pd.Timestamp]:
        freq = self.config.rebalance_frequency
        if freq == "daily":
            return set(index)
        freq_map = {
            "weekly": "W-FRI",
            "monthly": "BME",
            "quarterly": "BQE",
            "yearly": "BYE",
        }
        if freq == "semi-annually":
            # Pandas has no direct semi-annual business-end; take quarterly and keep Q2/Q4.
            anchors = pd.date_range(start=index.min(), end=index.max(), freq="BQE")
            anchors = anchors[anchors.month.isin((6, 12))]
        else:
            anchors = pd.date_range(start=index.min(), end=index.max(), freq=freq_map[freq])
        # Snap each anchor to the closest available business day on or before it.
        snapped: set[pd.Timestamp] = set()
        for a in anchors:
            valid = index[index <= a]
            if len(valid):
                snapped.add(valid[-1])
        return snapped

    def _selected_at(
        self, date: pd.Timestamp, returns: pd.DataFrame
    ) -> tuple[list[str], pd.Series]:
        """Sample the selection panel + run the allocator at ``date``.

        Returns (selected, weights). Selection is as-of: for each symbol the
        last available panel row at-or-before ``date`` decides membership.
        """
        sub = self.selection_panel[self.selection_panel["date"] <= date]
        if sub.empty:
            return [], pd.Series(dtype=float)
        # Last row at-or-before date per symbol; sorted for determinism.
        last = (
            sub.sort_values(["symbol", "date"], kind="mergesort")
            .groupby("symbol", sort=True)
            .tail(1)
        )
        selected = sorted(last.loc[last["selected"].astype(bool), "symbol"])
        # Keep only selected symbols that are tradeable (have a price today)
        tradeable_today = set(self.prices.columns[self.prices.loc[date].notna()])
        selected = [s for s in selected if s in tradeable_today]
        if not selected:
            return [], pd.Series(dtype=float)
        # Use returns up to t-1 to avoid using today's return in the cov.
        returns_up_to_yesterday = returns.loc[: date - pd.Timedelta(days=1)]
        w = allocate(returns_up_to_yesterday, selected, self.config)
        return selected, w

    def _trade_to_target(
        self,
        target_weights: pd.Series,
        prices_today: pd.Series,
        ledger: AVCOLedger,
        cash: float,
        portfolio_value: float,
        gate_drift: bool,
    ) -> tuple[float, list[dict], float, float]:
        """Adjust holdings toward ``target_weights`` (sum=1 over selected symbols).

        With ``gate_drift=False`` every symbol trades fully to target. With
        ``gate_drift=True`` the trade plan follows ``config.execution_policy``:

        * ``drift_band`` — the band is a trigger, applied symmetrically: any
          symbol with |w_target - w_current| >= drift_threshold trades all the
          way to target (including selling winners back down to re-band).
        * ``flip_only`` — tax-aware: a held symbol absent from the target
          selection is always sold in full (the band never blocks a trend
          exit); a continuing holding is sold only down to target + band when
          it drifts above that cap (minimal gain realization, never a re-band
          to target); buys — flip-in entries and underweight top-ups — realize
          no gains and are never band-gated, so freed cash redeploys instead
          of idling.

        Buy fills follow ``config.fill_mode`` when planned buys exceed the cash
        budget: ``sequential`` fills in sorted-symbol order (first-come,
        first-served — the legacy xgb-hrp-fidelity behavior); ``prorata``
        scales every buy leg by the same cash/total factor so fill order never
        decides who gets short-changed.

        Returns (new_cash, trade_rows, total_tc, realized_gains).
        """
        bps = self.config.transaction_cost_bps / 1e4
        gate = self.config.drift_threshold if gate_drift else 0.0
        flip_only = gate_drift and self.config.execution_policy == "flip_only"

        # Build "universe" = symbols I hold today ∪ symbols I'm targeting.
        held_symbols = {s for s, u in ledger.units.items() if u > 0}
        target_symbols = set(target_weights.index)
        universe = held_symbols | target_symbols

        # Two passes: sells first (to raise cash), then buys.
        trade_rows: list[dict] = []
        total_tc = 0.0
        realized_gains = 0.0

        def current_weight(s: str) -> float:
            if portfolio_value <= 0:
                return 0.0
            return ledger.units.get(s, 0.0) * prices_today.get(s, 0.0) / portfolio_value

        plan: list[tuple[str, float, float]] = []  # (symbol, delta_weight, target_weight)
        # sorted: universe is a set (hash order varies per process). In
        # fill_mode="sequential" buys are cash-constrained below, so trade
        # order decides which symbols get short-changed when cash is tight —
        # must be deterministic. fill_mode="prorata" fills order-independently,
        # but the trade log and float-summation order must still be stable.
        for s in sorted(universe):
            w_curr = current_weight(s)
            w_tgt = float(target_weights.get(s, 0.0))
            if flip_only:
                if s not in target_symbols:
                    if not w_curr > 0:  # `not >` also skips NaN (untradeable today)
                        continue
                    dw = -w_curr                    # flip out → full exit
                elif w_curr > w_tgt + gate:
                    dw = (w_tgt + gate) - w_curr    # cap trim, not a re-band
                elif w_tgt > w_curr:
                    # Buys realize no gains, so they are never band-gated:
                    # flip-ins establish, underweights top up. Cash-constrained
                    # below, so these only fire when sells freed cash.
                    dw = w_tgt - w_curr
                else:
                    continue
            else:
                dw = w_tgt - w_curr
                if abs(dw) < gate:
                    continue
            plan.append((s, dw, w_tgt))

        # Execute sells
        for s, dw, _w_tgt in plan:
            if dw >= 0:
                continue
            price = prices_today.get(s, np.nan)
            if not np.isfinite(price) or price <= 0:
                continue
            # Sell enough units to reduce weight by |dw|.
            delta_value = -dw * portfolio_value
            current_units = ledger.units.get(s, 0.0)
            delta_units = min(current_units, delta_value / price)
            if delta_units <= 1e-9:
                continue
            gross_proceeds = delta_units * price
            tc = gross_proceeds * bps
            realized = ledger.sell(s, delta_units, price)
            realized_gains += realized
            cash += gross_proceeds - tc
            total_tc += tc
            trade_rows.append(
                {"symbol": s, "side": "sell", "units": delta_units, "price": price,
                 "tc": tc, "realized_gain": realized}
            )

        # Execute buys (cash-constrained), per config.fill_mode.
        if self.config.fill_mode == "sequential":
            # xgb-hrp-fidelity path, kept byte-identical: fill in sorted-symbol
            # order, first-come-first-served against the cash budget — fill
            # order decides who gets short-changed when cash is tight.
            for s, dw, _w_tgt in plan:
                if dw <= 0:
                    continue
                price = prices_today.get(s, np.nan)
                if not np.isfinite(price) or price <= 0:
                    continue
                desired_value = dw * portfolio_value
                # Solve: gross + tc <= cash; gross = units*price; tc = gross*bps
                #        gross * (1+bps) <= cash → gross <= cash / (1+bps)
                max_gross = cash / (1.0 + bps)
                gross = min(desired_value, max_gross)
                if gross <= 1e-6:
                    continue
                delta_units = gross / price
                tc = gross * bps
                ledger.buy(s, delta_units, price, tc)
                cash -= gross + tc
                total_tc += tc
                trade_rows.append(
                    {"symbol": s, "side": "buy", "units": delta_units, "price": price,
                     "tc": tc, "realized_gain": 0.0}
                )
        else:
            # "prorata" (default, xgb-hrp commit 9aed15b): total planned buy
            # notional incl. TC; if it exceeds cash, scale every buy leg by
            # the same cash/total factor instead of filling in symbol order,
            # so no symbol is short-changed by its position in the iteration
            # (removes the >1pp fill-order artifact xgb-hrp documented).
            buys: list[tuple[str, float, float]] = []  # (symbol, desired_gross, price)
            for s, dw, _w_tgt in plan:
                if dw <= 0:
                    continue
                price = prices_today.get(s, np.nan)
                if not np.isfinite(price) or price <= 0:
                    continue
                desired = dw * portfolio_value
                if desired > 0:
                    buys.append((s, desired, price))
            total_desired = sum(g for _s, g, _p in buys)
            max_affordable = cash / (1.0 + bps)
            scale = min(1.0, max_affordable / total_desired) if total_desired > 0 else 0.0
            for s, desired, price in buys:
                # Per-leg clamp: float drift across legs must never push cash < 0.
                gross = min(desired * scale, cash / (1.0 + bps))
                if gross <= 1e-6:
                    continue
                delta_units = gross / price
                tc = gross * bps
                ledger.buy(s, delta_units, price, tc)
                cash -= gross + tc
                total_tc += tc
                trade_rows.append(
                    {"symbol": s, "side": "buy", "units": delta_units, "price": price,
                     "tc": tc, "realized_gain": 0.0}
                )

        return cash, trade_rows, total_tc, realized_gains

    def run(self) -> BacktestResult:
        cfg = self.config
        rf_symbol = cfg.risk_free_asset
        if rf_symbol not in self.prices.columns:
            raise ValueError(
                f"risk_free_asset {rf_symbol!r} missing from prices panel; "
                f"add it via load_risk_free + concat before running."
            )
        # Restrict to the window where the selection panel has dates.
        oos_dates = sorted(set(self.selection_panel["date"]) & set(self.prices.index))
        if not oos_dates:
            raise ValueError("selection_panel and prices share no dates.")
        oos_index = pd.DatetimeIndex(oos_dates)
        prices = self.prices.loc[oos_index]
        returns = self.prices.pct_change(fill_method=None)

        ledger = AVCOLedger()
        tax = TaxBook(pfu_rate=cfg.pfu_rate, carryforward_years=cfg.loss_carryforward_years)
        rebal_dates = self._rebalance_dates(oos_index)

        cash = float(self.initial_capital)
        nav_records: list[tuple[pd.Timestamp, float]] = []
        weight_records: list[dict] = []
        all_trades: list[dict] = []
        total_tc = 0.0
        total_tax = 0.0
        prev_year = oos_index[0].year

        for t in oos_index:
            prices_today = prices.loc[t]

            # 1) Scheduled rebalance.
            if t in rebal_dates:
                selected, w = self._selected_at(t, returns)
                portfolio_value_now = cash + sum(
                    u * prices_today.get(s, 0.0) for s, u in ledger.units.items() if u > 0
                )
                if selected:
                    cash, trade_rows, tc, realized = self._trade_to_target(
                        w, prices_today, ledger, cash, portfolio_value_now,
                        gate_drift=True,
                    )
                    for r in trade_rows:
                        r["date"] = t
                        r["reason"] = "scheduled_rebalance"
                    all_trades.extend(trade_rows)
                    total_tc += tc
                    tax.record_realized(t.year, realized)
                else:
                    # Empty selection on a scheduled rebalance → route to risk-free.
                    cash, trade_rows, tc, realized = self._trade_to_target(
                        pd.Series({rf_symbol: 1.0}), prices_today, ledger, cash,
                        portfolio_value_now, gate_drift=True,
                    )
                    for r in trade_rows:
                        r["date"] = t
                        r["reason"] = "empty_selection_to_rf"
                    all_trades.extend(trade_rows)
                    total_tc += tc
                    tax.record_realized(t.year, realized)

            # 2) Year-end tax settlement.
            if t.year != prev_year:
                tax_due = tax.settle_year(prev_year)
                if tax_due > 0:
                    cash -= tax_due
                    total_tax += tax_due
                prev_year = t.year

            # 3) Record NAV + weights at close.
            portfolio_value_close = cash + sum(
                u * prices_today.get(s, 0.0) for s, u in ledger.units.items() if u > 0
            )
            nav_records.append((t, portfolio_value_close))
            for s, u in ledger.units.items():
                if u > 0:
                    weight_records.append(
                        {
                            "date": t,
                            "symbol": s,
                            "weight": u * prices_today.get(s, 0.0) / max(portfolio_value_close, 1e-9),
                        }
                    )

        # Final-year settlement (so taxes on the last calendar year actually accrue).
        tax_due = tax.settle_year(prev_year)
        if tax_due > 0:
            cash -= tax_due
            total_tax += tax_due
            # Reflect the final tax in the last NAV point.
            if nav_records:
                last_t, last_nav = nav_records[-1]
                nav_records[-1] = (last_t, last_nav - tax_due)

        nav = pd.Series({d: v for d, v in nav_records}).sort_index()
        weights = (
            pd.DataFrame(weight_records)
            .pivot_table(index="date", columns="symbol", values="weight", fill_value=0.0)
            .sort_index()
            if weight_records else pd.DataFrame()
        )
        trades = pd.DataFrame(all_trades)
        tax_history = pd.DataFrame(tax.history)

        return BacktestResult(
            nav=nav,
            weights=weights,
            trades=trades,
            tax_history=tax_history,
            total_tc=total_tc,
            total_tax=total_tax,
            final_carryforward=sum(tax.carryforward.values()),
        )


__all__ = ["AVCOLedger", "BacktestResult", "Executor", "TaxBook"]
