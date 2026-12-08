"""M0a spike (THROWAWAY): export BTCUSDT um 1h (last 3 years) from qb.load to spikes/_data/btcusdt_1h.parquet.
Run in the Qubit env from the repo root: uv run python spikes/export_data.py"""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_DIR, DATA_FILE, INTERVAL, MARKET, SYMBOL, fail, load_frame  # noqa: E402


def main():
    try:
        df = load_frame()
    except Exception as e:
        fail(f"qb.load failed: {type(e).__name__}: {e}")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    df.write_parquet(DATA_FILE)
    iso = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    steps = df["ts"].diff().drop_nulls()
    print(f"{SYMBOL} {MARKET} {INTERVAL}: rows {df.height:,}  first {iso(df['ts'][0])}  last {iso(df['ts'][-1])}  "
          f"bar gaps (step != 1h): {int((steps != 3_600_000).sum())}")
    print(f"wrote {DATA_FILE}")


if __name__ == "__main__":
    main()
