"""P8c gallery: every chart added in P8c (quant / classifier / estimate / market structure, Plotly tier B and ECharts tier C) on its synthetic sample
(not real data), one tab per group, then a visual checklist in the Output panel. Run it in Qubit and tick the list in BOTH themes."""
import qb
import qb.charts as ch

CHECK = {
    "drawdown": "red area below 0, 'max -x%' arrow at the deepest point, y axis in %",
    "monthly_returns": "years down, Jan..Dec + Year across, +/- numbers in cells, diverging colours centred on 0",
    "event_fan": "thin grey paths, two cyan bands, amber mean, dotted vertical line at t=0",
    "roc_curve": "square plot, curve above the dotted chance line, AUC in the legend, hover shows the score threshold",
    "pr_curve": "stepped curve, dotted base-rate line, AP in the legend",
    "calibration": "markers close to the dotted diagonal, faint count bars at the bottom, Brier + ECE in the legend",
    "confusion_matrix": "3x3 counts, brighter diagonal, accuracy in the x title, actual on rows",
    "lift_curve": "cyan model curve above the dotted random line, amber perfect line (kind=lift gives lift vs 1x)",
    "residuals": "cloud around 0, amber decile means show the curvature of the sample, dotted +-2 sd",
    "forest": "squares with whiskers, amber = interval misses 0, dotted zero line, rows in data order",
    "error_bar": "one dot per 4-hour bucket with whiskers (95% CI), amber = CI misses the dotted 0 line",
    "tornado": "widest swing on top, red = low case, green = high case, bars start at the base line (1.2)",
    "depth_chart": "green bid staircase left, red ask staircase right, dotted mid line, spread in the x title",
    "volume_profile": "horizontal bars, one amber bar (POC), cyan value area around it, grey elsewhere",
    "heikin_ashi": "smoother candles than the plain candlestick, green up / red down, no range slider",
    "horizon": "4 thin rows labelled left, cyan above / red below zero, darker = further from 0, shared time axis",
    "rolling_stat": "cyan rolling Sharpe with a 95% band, dotted zero line, line starts after the window",
    "seasonal_subseries": "12 month groups left to right, a short line per month across the years, amber cycle mean",
    "spaghetti": "60 thin grey paths, one thick amber median path through them",
    "range_area": "shaded cyan band between lo and hi, amber centre line",
}
TAB = {**dict.fromkeys("drawdown monthly_returns event_fan rolling_stat seasonal_subseries spaghetti range_area horizon".split(), "Performance"), **dict.fromkeys("forest residuals error_bar tornado".split(), "Estimates"), **dict.fromkeys("depth_chart volume_profile heikin_ashi".split(), "Market")}
HEIGHT = {"horizon": 420, "monthly_returns": 300, "roc_curve": 420, "pr_curve": 420, "calibration": 420, "confusion_matrix": 400}
for n in ch.P8C:
    c = ch.CHARTS[n]
    df, kw = c.sample()
    qb.chart(n, df, tab=f"Q {TAB.get(n, 'Classifier' if c.family == 'relationship' else 'Other')}", id=f"gal_q_{n}", height=HEIGHT.get(n, 360), **kw)
qb.text("Visual checklist (both dark and light theme):\n" + "\n".join(f"{i:>2}. [ ] {n:<18} {CHECK.get(n, '')}" for i, n in enumerate(ch.P8C, 1)), title="P8c checklist", tab="Q checklist")
print(f"{len(ch.P8C)} P8c charts shown; samples are synthetic.")
