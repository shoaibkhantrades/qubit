"""M0b spike (THROWAWAY research, not part of Qubit): golden strategy G1 on NautilusTrader -> spikes/result_nautilus.json.
Run in the spikes/nautilus uv project: uv run python run_nautilus.py

Timestamps: a Nautilus Bar is processed at ts_init and is meant to be stamped with its CLOSE time; BarDataWrangler copies the frame index
into ts_event unchanged, so the index (bar open) is shifted by +1h here. Fill variants:
  next_open  bar_execution=False + one synthetic QuoteTick per bar (bid = ask = open) at open + 1 ns; signal on_bar, order on that tick;
  close      engine defaults (bar_execution=True), market order submitted in on_bar;
  latency    as 'close' plus a 1 ns LatencyModel."""
import math
import shutil
import sys
import time
import traceback
from collections import deque
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import common  # noqa: E402

import nautilus_trader  # noqa: E402
from nautilus_trader.backtest.engine import BacktestEngine, BacktestEngineConfig  # noqa: E402
from nautilus_trader.backtest.models import LatencyModel  # noqa: E402
from nautilus_trader.config import LoggingConfig  # noqa: E402
from nautilus_trader.core import nautilus_pyo3  # noqa: E402
from nautilus_trader.model.currencies import USDT  # noqa: E402
from nautilus_trader.model.data import BarType, FundingRateUpdate, QuoteTick  # noqa: E402
from nautilus_trader.model.enums import AccountType, OmsType, OrderSide  # noqa: E402
from nautilus_trader.model.identifiers import Venue  # noqa: E402
from nautilus_trader.model.instruments import CryptoPerpetual  # noqa: E402
from nautilus_trader.model.objects import Money, Quantity  # noqa: E402
from nautilus_trader.persistence.catalog import ParquetDataCatalog  # noqa: E402
from nautilus_trader.persistence.wranglers import BarDataWrangler  # noqa: E402
from nautilus_trader.test_kit.providers import TestInstrumentProvider  # noqa: E402
from nautilus_trader.trading.strategy import Strategy  # noqa: E402

VERSION = nautilus_trader.__version__
CATALOG_DIR = HERE / "_catalog"
VENUE = Venue("BINANCE")
HOUR_MS, HOUR_NS, MS_NS = 3_600_000, 3_600_000_000_000, 1_000_000
START_BALANCE = 1_000_000        # USDT: lot rounding is negligible and orders stay far below the instrument's max_quantity (1000 BTC)
TICK_SIZE = 1_000_000_000        # displayed size of the synthetic open quote (never partially filled)
FEE = common.FEE_BPS / 1e4
OHLCV = ["open", "high", "low", "close", "volume"]


def load_data():
    """The M0a parquet -> dict of numpy arrays (ts = bar OPEN, epoch ms)."""
    if not common.DATA_FILE.exists():
        common.fail(f"{common.DATA_FILE} is missing. Create it from the repo root with:  uv run python spikes/export_data.py")
    t = pq.read_table(common.DATA_FILE, columns=["ts", *OHLCV])
    d = {c: t[c].to_numpy().astype(np.int64 if c == "ts" else np.float64) for c in t.column_names}
    if len(d["ts"]) <= common.SLOW + 1 or np.any(np.diff(d["ts"]) <= 0):
        common.fail("data is too short or ts is not strictly increasing")
    return d


def make_instrument():
    """The test kit's Binance BTCUSDT perpetual with both fees replaced by G1's 4 bps."""
    base = CryptoPerpetual.to_dict(TestInstrumentProvider.btcusdt_perp_binance())
    return CryptoPerpetual.from_dict({**base, "maker_fee": f"{FEE:.6f}", "taker_fee": f"{FEE:.6f}"})


def bar_type_of(instrument):
    return BarType.from_str(f"{instrument.id}-1-HOUR-LAST-EXTERNAL")


def folder_mb(path):
    return round(sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) / 2**20, 3)


def build_catalog(d, instrument, root=CATALOG_DIR):
    """parquet arrays -> Bars (ts_event = CLOSE) -> ParquetDataCatalog -> read back. Returns (bars, stats)."""
    bt, t0 = bar_type_of(instrument), time.perf_counter()
    index = pd.DatetimeIndex((d["ts"] + HOUR_MS).astype("datetime64[ms]")).as_unit("ns").tz_localize("UTC")
    frame = pd.DataFrame({c: d[c].copy() for c in OHLCV}, index=index)
    bars = BarDataWrangler(bt, instrument).process(frame)
    t1 = time.perf_counter()
    shutil.rmtree(root, ignore_errors=True)
    catalog = ParquetDataCatalog(str(root))
    catalog.write_data([instrument])
    catalog.write_data(bars)
    t2 = time.perf_counter()
    back = read_bars(instrument, root)
    t3 = time.perf_counter()
    if len(back) != len(d["ts"]) or back[0].ts_event != (d["ts"][0] + HOUR_MS) * MS_NS or back[-1].ts_event != (d["ts"][-1] + HOUR_MS) * MS_NS:
        common.fail(f"catalog round trip changed the data: wrote {len(d['ts'])} bars, read {len(back)}")
    return back, {"wrangle_s": round(t1 - t0, 4), "catalog_write_s": round(t2 - t1, 4), "catalog_read_s": round(t3 - t2, 4), "catalog_mb": folder_mb(root)}


def read_bars(instrument, root=CATALOG_DIR):
    return ParquetDataCatalog(str(root)).bars(bar_types=[str(bar_type_of(instrument))])


def open_ticks(bars, instrument):
    """One quote per bar at its open time + 1 ns, i.e. right after the previous bar's close has been processed."""
    size = Quantity(TICK_SIZE, instrument.size_precision)
    return [QuoteTick(instrument.id, b.open, b.open, size, size, ts, ts) for b in bars for ts in (b.ts_event - HOUR_NS + 1,)]


class G1(Strategy):
    def __init__(self, instrument, variant, fast=common.FAST, slow=common.SLOW):
        super().__init__()
        self.instrument, self.variant, self.fast, self.slow = instrument, variant, fast, slow
        self.closes, self.target, self.pending, self.bar_i = deque(maxlen=max(fast, slow)), 0, None, -1
        self.signal_of, self.errors = {}, []      # client_order_id -> index of the signal bar

    def on_start(self):
        self.subscribe_bars(bar_type_of(self.instrument))
        if self.variant == "next_open":
            self.subscribe_quote_ticks(self.instrument.id)

    def on_bar(self, bar):
        self.bar_i += 1
        self.closes.append(bar.close.as_double())
        if len(self.closes) < self.closes.maxlen:
            return
        c = np.fromiter(self.closes, float)
        target = int(np.sign(c[-self.fast:].mean() - c[-self.slow:].mean()))
        if target != self.target:
            self.target = target
            if self.variant == "next_open":
                self.pending = (target, self.bar_i)
            else:
                self.rebalance(target, self.bar_i, c[-1])

    def on_quote_tick(self, tick):
        if self.pending is not None:
            (target, i), self.pending = self.pending, None
            self.rebalance(target, i, tick.bid_price.as_double())

    def rebalance(self, target, signal_i, price):
        """Close, then open. Sizing = common.reference 'hold_units': long N = cash after close / (1 + fee), short N = account value before the fill."""
        positions = self.cache.positions_open(instrument_id=self.instrument.id)
        qty = sum(p.signed_qty for p in positions)
        value = self.portfolio.account(VENUE).balance_total(USDT).as_double() + sum(p.signed_qty * (price - p.avg_px_open) for p in positions)
        if qty:
            self.order(-np.sign(qty), abs(qty), signal_i, reduce_only=True)
        if target:
            notional = (value - FEE * abs(qty) * price) / (1 + FEE) if target > 0 else value
            step = 10 ** self.instrument.size_precision
            self.order(target, math.floor(notional * common.LEVERAGE / price * step) / step, signal_i)

    def order(self, sign, qty, signal_i, reduce_only=False):
        o = self.order_factory.market(self.instrument.id, OrderSide.BUY if sign > 0 else OrderSide.SELL, self.instrument.make_qty(qty), reduce_only=reduce_only)
        self.signal_of[o.client_order_id.value] = signal_i
        self.submit_order(o)

    def on_order_denied(self, event):
        self.errors.append(f"denied: {event.reason}")

    def on_order_rejected(self, event):
        self.errors.append(f"rejected: {event.reason}")


def make_engine(instrument, data_lists, variant, balance=START_BALANCE):
    engine = BacktestEngine(BacktestEngineConfig(logging=LoggingConfig(bypass_logging=True), run_analysis=False))
    engine.add_venue(venue=VENUE, oms_type=OmsType.NETTING, account_type=AccountType.MARGIN, starting_balances=[Money(balance, USDT)],
                     base_currency=USDT, default_leverage=Decimal(int(common.LEVERAGE)), bar_execution=variant != "next_open",
                     latency_model=LatencyModel(base_latency_nanos=1) if variant == "latency" else None)
    engine.add_instrument(instrument)
    for data in data_lists:
        engine.add_data(data)
    return engine


def run_once(engine, instrument, variant, fast=common.FAST, slow=common.SLOW):
    strategy = G1(instrument, variant, fast, slow)
    engine.add_strategy(strategy)
    t0 = time.perf_counter()
    engine.run()
    seconds = time.perf_counter() - t0
    if strategy.errors and variant != "latency":      # latency: orders are still in flight at the next on_bar (reported, not fatal)
        raise RuntimeError(f"{len(strategy.errors)} orders failed, first: {strategy.errors[0]}")
    return strategy, seconds


def extract(engine, strategy, d, variant):
    """Engine fills / positions reports -> common-schema trades, equity and the observed fill convention."""
    fills, positions = engine.trader.generate_fills_report(), engine.trader.generate_positions_report()
    if fills.empty or positions.empty:
        raise RuntimeError("the backtest produced no fills / positions")
    n, close_ns = len(d["ts"]), (d["ts"] + HOUR_MS) * MS_NS
    count = dict.fromkeys(("fills", "px_next_open", "px_signal_close", "px_next_close", "ts_next_open", "ts_signal_close", "ts_next_close"), 0)
    fee_paid, notional, examples = 0.0, 0.0, []
    for order_id, px, qty, ts, commission in zip(fills.index if fills.index.name == "client_order_id" else fills["client_order_id"],
                                                 fills["last_px"], fills["last_qty"], fills["ts_event"], fills["commission"]):
        i, px, ts = strategy.signal_of[str(order_id)], float(px), pd.Timestamp(ts).value
        j = min(i + 1, n - 1)
        count["fills"] += 1
        for key, ref in (("px_next_open", d["open"][j]), ("px_signal_close", d["close"][i]), ("px_next_close", d["close"][j])):
            count[key] += abs(px - ref) <= 0.05 + 1e-9          # half a price tick
        count["ts_next_open"] += ts == close_ns[i] + 1
        count["ts_signal_close"] += ts == close_ns[i]
        count["ts_next_close"] += ts == close_ns[j]
        fee_paid += float(str(commission).split()[0].replace("_", ""))
        notional += px * float(qty)
        if len(examples) < 3:
            examples.append({"signal_bar_ts_ms": int(d["ts"][i]), "fill_ts_ns": ts, "fill_px": px, "signal_close": float(d["close"][i]), "next_open": float(d["open"][j])})
    # Comparable stamp = OPEN time of the bar whose price filled: next_open fills carry open + 1 ns, bar-driven fills carry that bar's close.
    stamp = (lambda ts: pd.Timestamp(ts).value // MS_NS) if variant == "next_open" else (lambda ts: pd.Timestamp(ts).value // MS_NS - HOUR_MS)
    trades, still_open = [], 0
    for r in positions.sort_values("ts_opened").to_dict("records"):
        side = 1 if r["entry"] == "BUY" else -1
        if pd.isna(r["ts_closed"]):                              # open at the end: exit = last bar, marked at its close
            still_open += 1
            trades.append(common.trade(d["ts"][-1], d["ts"][-1], side, r["avg_px_open"], d["close"][-1]) | {"entry_ts_ms": int(stamp(r["ts_opened"]))})
        else:
            trades.append(common.trade(stamp(r["ts_opened"]), stamp(r["ts_closed"]), side, r["avg_px_open"], r["avg_px_close"]))
    balance = engine.cache.account_for_venue(VENUE).balance_total(USDT).as_double()
    open_pos = engine.cache.positions_open()
    mark = lambda px: (balance + sum(p.signed_qty * (px - p.avg_px_open) for p in open_pos)) / START_BALANCE
    return {"trades": trades, "equity_close": mark(d["close"][-1]), "equity_open": mark(d["open"][-1]), "fill_check": {k: int(v) for k, v in count.items()},
            "fill_examples": examples, "fee_bps_effective": fee_paid / notional * 1e4, "fees_usdt": fee_paid, "open_at_end": still_open,
            "orders": len(strategy.signal_of)}


def probe(instrument, bars):
    """Two tiny experiments: does a FundingRateUpdate move the balance, and is a 3x-balance order accepted at leverage 1?"""
    sample = bars[:100]
    price = sample[1].close.as_double()

    class Buy(Strategy):
        def __init__(self, qty):
            super().__init__()
            self.qty, self.seen, self.denied = qty, 0, 0

        def on_start(self):
            self.subscribe_bars(bar_type_of(instrument))
            self.subscribe_funding_rates(instrument.id)

        def on_bar(self, bar):
            self.seen += 1
            if self.seen == 2:
                self.submit_order(self.order_factory.market(instrument.id, OrderSide.BUY, instrument.make_qty(self.qty)))

        def on_order_denied(self, event):
            self.denied += 1

        def on_order_rejected(self, event):
            self.denied += 1

    def run(qty, balance, extra=()):
        engine = make_engine(instrument, [sample, *([list(extra)] if extra else [])], "close", balance)
        s = Buy(qty)
        engine.add_strategy(s)
        engine.run()
        out = engine.cache.account_for_venue(VENUE).balance_total(USDT).as_double(), bool(engine.cache.positions_open()), s.denied
        engine.dispose()
        return out

    notes = []
    try:
        rates = [FundingRateUpdate(instrument.id, Decimal("0.01"), b.ts_event + 1, b.ts_event + 1) for b in sample[2:]]
        a, b = run(1.0, START_BALANCE), run(1.0, START_BALANCE, rates)
        notes.append(f"funding probe: {len(rates)} FundingRateUpdate of 1% on a 1 BTC long changed the balance by {b[0] - a[0]:+.8f} USDT "
                     f"({'NOT applied to the account by the backtest engine' if a[0] == b[0] else 'applied'})")
    except Exception as e:
        notes.append(f"funding probe failed: {e!r}")
    try:
        _, opened, denied = run(math.floor(3000 / price * 1000) / 1000, 1000)
        notes.append(f"leverage probe: order of ~3x the balance at default_leverage=1: {'FILLED' if opened else 'not filled'} (denied/rejected {denied})")
    except Exception as e:
        notes.append(f"leverage probe failed: {e!r}")
    return notes


def main():
    d = load_data()
    instrument = make_instrument()
    bars, cat = build_catalog(d, instrument)
    print(f"catalog: {cat}")
    ticks = open_ticks(bars, instrument)
    results, errors, variants = {}, {}, {}
    for variant in ("next_open", "close", "latency"):
        try:
            engine = make_engine(instrument, [bars, ticks] if variant == "next_open" else [bars], variant)
            strategy, seconds = run_once(engine, instrument, variant)
            r = results[variant] = extract(engine, strategy, d, variant) | {"runtime_s": seconds}
            engine.dispose()
            variants[variant] = {"total_return_close_marked": r["equity_close"] - 1, "n_trades": len(r["trades"]), "runtime_s": round(seconds, 4),
                                 "rejected_orders": len(strategy.errors), **r["fill_check"]}
            print(f"{variant}: total_return(close) {r['equity_close'] - 1:+.6f}, {len(r['trades'])} trades, {seconds:.3f} s, rejected {len(strategy.errors)}, fill check {r['fill_check']}")
        except Exception as e:
            traceback.print_exc()
            errors[variant] = repr(e)
            variants[variant] = {"error": repr(e)}
    if "next_open" not in results:
        common.fail(f"the next_open variant failed: {errors.get('next_open')}")
    r = results["next_open"]
    c = r["fill_check"]
    convention = (f"next_open: {c['px_next_open']}/{c['fills']} fills at open of t+1 (price), {c['ts_next_open']}/{c['fills']} stamped open+1ns; "
                  + "; ".join(f"{k}: {v['fill_check']['px_signal_close']}/{v['fill_check']['fills']} at close of t, "
                              f"{v['fill_check']['px_next_close']}/{v['fill_check']['fills']} at close of t+1" for k, v in results.items() if k != "next_open"))
    rounded = {k: int(np.sum(np.abs(d[k] - np.round(d[k], instrument.price_precision)) > 1e-9)) for k in OHLCV[:4]}
    target = common.g1_target(d["close"])
    notes = [
        f"engine: nautilus_trader {VERSION}, high precision mode {getattr(nautilus_pyo3, 'HIGH_PRECISION', '?')}, FIXED_PRECISION {getattr(nautilus_pyo3, 'FIXED_PRECISION', '?')}",
        f"instrument: TestInstrumentProvider.btcusdt_perp_binance() = {instrument.id}, tick {instrument.price_increment}, lot step {instrument.size_increment}, "
        f"min/max qty {instrument.min_quantity}/{instrument.max_quantity}, min_notional {instrument.min_notional}, margin_init/maint {instrument.margin_init}/{instrument.margin_maint}",
        f"fees: instrument maker_fee = taker_fee = {FEE} (test kit default 0.0002 / 0.00018 replaced), default fee model; effective {r['fee_bps_effective']:.4f} bps, paid {r['fees_usdt']:,.2f} USDT; no slippage model",
        f"account: MARGIN, NETTING, base USDT, start {START_BALANCE:,} USDT, default_leverage=1, margin model left at default. Leverage is not a position cap (see probe)",
        "liquidation: not configured. BacktestVenueConfig declares liquidation_enabled (default False) but BacktestEngine.add_venue has no such argument; effect NOT tested",
        *probe(instrument, bars),
        "bar timestamps: Bar ts_event should be the CLOSE time; BarDataWrangler copies the index unchanged, so the open-time index was shifted +1h",
        f"fill convention: {convention}",
        "next_open needs extra data (synthetic open quotes) and bar_execution=False; no add_venue flag alone was found that fills at the next open",
        "trade stamps: ts_ms = open time of the bar whose price filled (next_open: floor of open+1ns; bar-driven variants: fill ts - 1h)",
        f"marks: total_return = (account balance + open position at the last CLOSE) / start; {r['open_at_end']} position open at the end (exit = last bar, no exit fee)",
        f"prices rounded to the 0.1 tick by the wrangler (values changed per column): {rounded}; lot size rounds order qty down to {instrument.size_increment}",
        f"catalog: {cat['catalog_mb']} MB, wrangle {cat['wrangle_s']} s, write {cat['catalog_write_s']} s, read {cat['catalog_read_s']} s",
        "API surprises: pandas 3 makes BarDataWrangler.process fail ('buffer source array is read-only'), so pandas<3 is pinned; "
        f"default fills use the close of the signal bar; a 1 ns LatencyModel moves them to the close of the next bar and the strategy then sees stale positions "
        f"({variants.get('latency', {}).get('rejected_orders', '?')} reduce_only orders rejected; that variant is diagnostic only); logging is bypassed, so order "
        "denials are only visible through strategy callbacks",
    ]
    common.write_result("nautilus", VERSION, d["ts"], r["trades"], r["equity_close"], r["runtime_s"], notes,
                        marked_at="close", total_return_close_marked=r["equity_close"] - 1, total_return_open_marked=r["equity_open"] - 1,
                        reference={k: v - 1.0 for k, v in common.reference(d["open"], d["close"], target).items()}, **common.first_signal_info(d["ts"], target),
                        fill_convention=convention, variants=variants, fill_examples=r["fill_examples"], catalog=cat)
    for line in notes:
        print(" -", line)
    if errors:
        common.fail(f"some variants failed: {errors}")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        traceback.print_exc()
        common.fail(f"run_nautilus failed: {e!r}")
