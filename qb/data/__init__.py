"""qb.data: crypto data layer (Binance Vision -> local Parquet). Heavy modules (polars, network) are imported on first call.
Public API (also qb.load / qb.pull / qb.update / qb.sql): load pull update sql symbols catalog gaps resample verify import_csv synthetic remove."""


def load(symbol, interval="1m", market="spot", start=None, end=None, kind="klines", lazy=False, columns=None, fill="none", provider=None):
    """Stored data -> polars DataFrame (LazyFrame if lazy=True). ts = bar OPEN time, UTC ms; start inclusive, end exclusive
    ('2020-01-01', '2020-01', date or datetime). klines columns: ts open high low close volume quote_volume trades taker_buy_volume
    taker_buy_quote_volume. interval 5m/15m/1h/4h/1d/1w/1M is derived from stored 1m (UTC aligned; a minute without trades has no
    bar; fill='ffill' creates it: OHLC = previous close, volume 0). kind='funding' (market um|cm): ts funding_rate [funding_interval_hours];
    kind='metrics' (um): ts + open-interest / long-short columns. columns=[...] selects (ts always kept)."""
    from . import store
    df = store.load(symbol, interval, market, start, end, kind, lazy, columns, fill, provider)
    from .. import manifest as _m
    _m.frame(df, symbol, interval, market, kind)  # reproducibility manifest (never raises)
    return df


def pull(symbols, interval="1m", market="spot", kinds=("klines",), start=None, end=None, workers=6, dry_run=False, progress=None):
    """Download + store from data.binance.vision (market spot|um|cm; kinds klines|funding|metrics). Resumable, parallel, retried,
    sha256-verified. Month-granular start/end. Only 1m is downloaded. dry_run=True prints file count + MB and downloads nothing.
    Shows a live qb.progress card inside Qubit. Returns a summary dict."""
    from . import fetch as _p
    return _p.pull(symbols, interval, market, kinds, start, end, workers, dry_run, progress)


def update(symbols=None, workers=6, dry_run=False, progress=None):
    """Fetch new months/days for all stored binance datasets (or only `symbols`)."""
    from . import fetch as _p
    return _p.update(symbols, workers, dry_run, progress)


def sql(query, lazy=False, **frames):
    """Polars SQL over keyword frames + stored datasets named <symbol>_<interval> (btcusdt_1m; um_btcusdt_1m for futures). DataFrame out."""
    from . import store
    return store.sql(query, lazy, **frames)


def symbols(market="spot", quote="USDT", include_delisted=True, exclude_leveraged=True, ranges=True, refresh=False):
    """Symbols on data.binance.vision incl. delisted (survivorship bias!): symbol, first_month, last_month, listed. 24h cache.
    ranges=True (default) lists each symbol's months (~1 min first time) so first/last_month/listed are filled;
    ranges=False is fast but listed is null."""
    from . import fetch as _p
    return _p.symbols(market, quote, include_delisted, exclude_leveraged, ranges, refresh)


def catalog():
    """Stored datasets: symbol market kind interval first last rows size_mb partial gaps (missing bars) provider."""
    from . import store
    return store.catalog()


def gaps(symbol, interval="1m", market="spot", start=None, end=None, kind="klines", provider=None):
    """Missing bars: gap_start gap_end missing. Fixed intervals only."""
    from . import store
    return store.gaps(symbol, interval, market, start, end, kind, provider)


def resample(df, interval, fill="none"):
    """Aggregate a klines DataFrame/LazyFrame to a coarser interval (first/max/min/last/sum, UTC aligned)."""
    from . import store
    return store.resample(df, interval, fill)


def verify(symbol=None, market=None, kind=None):
    """Re-check stored files (sha256, rows, sorted unique ts, schema, OHLC invariant): file ok problem."""
    from . import store
    return store.verify(symbol, market, kind)


def import_csv(path, symbol, market="spot", interval="1m", kind="klines", ts=None):
    """Import OHLCV CSV/Parquet from another source (time column + open high low close [volume ...]; naive time = UTC)."""
    from . import store
    return store.import_csv(path, symbol, market, interval, kind, ts)


def remove(symbol, market=None, kind=None, interval=None, provider=None):
    """Delete stored data of a symbol; returns number of datasets removed."""
    from . import store
    return store.remove(symbol, market, kind, interval, provider)


def synthetic(n=10_000, seed=0, freq="1m", start="2020-01-01", price=100.0, vol=0.6, drift=0.0):
    """GBM OHLCV in the klines schema for demos/tests/null experiments. NOT real data."""
    from . import sample
    return sample.synthetic(n, seed, freq, start, price, vol, drift)


def root():
    """Data folder: $QB_DATA_DIR (set by the Qubit runner), else $QUBIT_DATA, else <repo>/data."""
    from . import store
    return store.root()
