# Prompting Claude (or another AI) to write Qubit research code

1. Upload `docs/CLAUDE.md` (and optionally one file from `workspace/examples/`).
2. Paste the template below, fill the `<...>` parts, and run the answer in the Qubit editor.

## Template

```
Use the attached CLAUDE.md. Write ONE Python script for Qubit (`import qb`) that answers:

QUESTION: <one sentence, e.g. "does the direction of the first 1h candle of the UTC day predict the rest of the day?">
DATA: <symbols, interval, market, date range; or "synthetic, I only want to see it run">
OUTPUT: <e.g. a metrics card, a table, a heatmap of 2 parameters>

Rules: follow the "Checklist for every research script" in CLAUDE.md; use only functions listed in its API index (no invented
names); count every variant/coin/hour you test and report p and q; run qb.check_lookahead on every signal; show results with qb.show / qb.chart with title= and tab=;
finish with 3 lines: what was tested, N trials, what would change the conclusion. Do not claim an edge from one test.
```

## Checklist before you trust the result

- [ ] **Look-ahead**: conditions use only bars closed at t; outcomes are `shift(-h)` columns; `qb.check_lookahead(signal, df).ok` is True for every signal.
- [ ] **N trials**: you know how many variants/coins/hours were tried; the report shows q (BH-FDR), not only p.
- [ ] **Time zone**: UTC unless `tz=` was set on purpose.
- [ ] **Data**: loaded with `qb.load(...)`, range stated; synthetic data is labelled and proves nothing about markets.
- [ ] **Costs**: `fee_bps`/`slippage_bps` not zero, `delay=1`, `price="open"` in `qb.backtest` (the same fill as `qb.sweep`).
- [ ] **Sweeps**: the best variant went through `qb.verify`, and you did not re-sweep after seeing the verdict.
- [ ] **Show**: every result goes through `qb.show` / `qb.chart`.

If the AI invents a function, tell it: "check the API index in CLAUDE.md". Fix the doc if the doc was wrong (open an issue).
