"""Q: which hour of the day has a higher return than the others? Is it stable from year to year?
Tools: qb.study.by (vs="rest": each hour vs all other hours, Welch t, BH q across the 24 hours) and a 2-key heatmap (weekday x hour)."""
import polars as pl

import qb

TZ = "UTC"
h1, src = qb.study.data("BTCUSDT", "1h", start="2021-01-01", end="2025-01-01")
qb.text(f"Source: {src}; {h1.height:,} hourly bars; hours in {TZ}", title="Data", id="src")

h1 = h1.with_columns(qb.ta.returns("close"))  # ret = the bar's own close-to-close return
hours = qb.study.by(h1, "hour", value="ret", tz=TZ, vs="rest")
qb.show(hours, title="Hour of day")
print(hours)

qb.show(qb.study.by(h1, ["weekday", "hour"], value="ret", tz=TZ, vs="rest"), title="Weekday x hour", id="wh")

# Stability of the most significant hour: its mean return per year (an edge from one lucky year is not an edge)
best = hours.table.sort("p")["hour"][0]
yearly = qb.study.by(h1.filter(qb.study.key("hour", TZ) == best), "year", value="ret", tz=TZ)
qb.show(yearly, title=f"Hour {best}: by year", id="best")
print(f"best hour {best}: q={hours.table.sort('p')['q'][0]:.3f} (q >= 0.05 means it does not survive 24-way multiple testing)")
