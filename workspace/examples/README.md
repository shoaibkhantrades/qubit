# Examples

Open one in the editor and press Run (or Ctrl+Enter). Scripts that need market data fall back to synthetic data when none is
stored, and say so. Pull real data first with `qb.pull("BTCUSDT", start="2024-01")`.

| file | shows |
|---|---|
| `hello.py` | print, colours, a long loop to test Stop |
| `results_demo.py` | every Output kind: text, metrics, tables, plots, HTML, images |
| `session_demo.py` | `# %%` cells, variables survive between cells |
| `data_demo.py` | `qb.pull` / `qb.load`, candles, gaps (synthetic fallback offline) |
| `research_demo.py` | day closes in the direction of the first candle: `qb.study`, `qb.stats` |
| `cookbook/01_first_candle_direction.py` | first-candle direction vs rest of day |
| `cookbook/02_hour_of_day.py` | hour-of-day seasonality with FDR |
| `cookbook/03_rsi_event_study.py` | event study with matched baseline |
| `cookbook/04_volatility_regime_split.py` | behaviour by volatility regime |
| `cookbook/05_funding_vs_forward_return.py` | funding rate vs forward return |
| `cookbook/06_many_coins_same_test.py` | `qb.across` on many coins + BH-FDR |
| `sweep/01_sma_cross.py` | numba sweep, ~45k variants, live progress |
| `sweep/02_rsi_meanrev_risk.py` | swept stop-loss / take-profit / trailing / max hold |
| `sweep/03_first_candle.py` | an idea written as a sweep kernel |
| `sweep/04_random_space.py` | seeded random search, 200k variants |
| `verify/01_null_test.py` | edge verification on pure noise: the honesty demo |
| `verify/02_btc_sweep_verify.py` | real sweep, then `qb.verify`, then replay |
| `chart_gallery_b.py` | Plotly tier B charts on synthetic samples |
| `chart_gallery_c.py` | ECharts network and hierarchy charts |
| `chart_gallery_d.py` | D3 recipes and maps |
| `chart_gallery_q.py` | quant, classifier, estimate and market-structure charts |
