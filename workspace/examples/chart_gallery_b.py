"""P5b gallery: every Tier B chart on its synthetic sample (not real data), one tab per family, then a visual checklist in the console.
Run it in Qubit and tick the list; anything that looks wrong in the viewer (colours, clipping, empty card) is a bug to report with the chart name."""
import qb
import qb.charts as ch

HEIGHT = {"stem_leaf": 540, "calendar_heatmap": 420, "sparkline_grid": 440, "upset": 480, "surface3d": 480, "scatter3d": 480, "splom": 520, "ternary": 480, "parallel_coordinates": 420, "venn": 440, "alluvial": 440}
CHECK = {
    "renko": "green up / red down bricks, no gaps; a reversal brick starts level with the previous brick's open",
    "kagi": "thick green + thin red lines, horizontal connectors at the turning points",
    "point_figure": "X (green) rise, O (red) fall, columns alternate",
    "calendar_heatmap": "Mon at the top, month names on top, one panel per year, hover shows the date",
    "gantt": "one row per task in data order, legend = phase, row labels fully visible",
    "spiral": "3 turns, Jan at the top, colour spokes show the seasonal bulge",
    "streamgraph": "layers centred around the middle, thickness = volume, hover shows the value",
    "sparkline_grid": "12 panels, no axes, end dot green when up / red when down",
    "frequency_polygon": "3 lines that start and end on 0",
    "strip": "dots jittered inside each group, nothing clipped",
    "beeswarm": "dots do not overlap; if the card is small they may touch (nominal 480 px height)",
    "raincloud": "half violin right, box centre, amber raw points left",
    "stem_leaf": "monospace digits line up in columns; whole text visible (raise the card height if clipped)",
    "pp": "points near the dashed diagonal (t fit on t-like data), square plot",
    "wilkinson_dot": "round dots stacked on the value axis (not ovals)",
    "bullet": "grey bands, cyan value bar, amber target tick per row",
    "nightingale_rose": "24 wedges, radius ticks show data values (area scale)",
    "semi_donut": "half ring over the top, legend = categories, total in the title",
    "marimekko": "column widths differ (share of total), every column reaches 100%",
    "waffle": "10x10 squares, no category overlaps another, caption says what one square is",
    "pyramid": "apex = first row, area of each layer proportional to its value",
    "population_pyramid": "Long left / Short right, axis labels positive on both sides",
    "splom": "lower triangle only, 4 columns, legend = group",
    "ternary": "points inside the triangle, axis titles on the corners, dark background",
    "parallel_coordinates": "4 axes + colour bar, drag on an axis to filter lines",
    "andrews_curves": "three groups of curves from -pi to pi",
    "hexbin": "regular hexagons tiling without gaps, legend = count ranges, hover shows the exact count",
    "surface3d": "smooth surface, rotates with the mouse, axis titles x/y/z",
    "scatter3d": "points coloured by group, rotates, no white scene background",
    "venn": "3 circles, region numbers readable, legend with set sizes",
    "upset": "top bars sorted desc, dot matrix aligned under the bars, set sizes on the left",
    "dendrogram": "16 leaf labels readable, 3 visible clusters",
    "alluvial": "3 columns of categories, ribbons flow left to right",
}
FAM = ("time", "distribution", "comparison", "composition", "relationship", "flow")
b = [c for c in ch.CHARTS.values() if c.tier == "B" and c.name not in ch.P8C]
for fam in FAM:
    for c in (c for c in b if c.family == fam):
        df, kw = c.sample()
        qb.chart(c.name, df, tab=f"B {fam}", id=f"gal_b_{c.name}", height=HEIGHT.get(c.name, 360), **kw)
# aliases resolve to the same builder: the rose again as a plain polar bar chart
df, kw = ch.CHARTS["nightingale_rose"].sample()
qb.chart("polar_bar", df, tab="B comparison", id="gal_b_polar_bar", height=360, **kw)
qb.text("Visual checklist (tick each in the Output panel; theme toggle: both dark and light):\n" + "\n".join(f"{i:>2}. [ ] {c.name:<21} {CHECK.get(c.name, '')}" for i, c in enumerate(b, 1)), title="P5b checklist", tab="B checklist")
print(f"{len(b)} Tier B charts shown; samples are synthetic.")
