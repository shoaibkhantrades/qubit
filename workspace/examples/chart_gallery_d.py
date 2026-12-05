"""P8b gallery: D3 recipes and maps on synthetic samples (not real data), three tabs, then a visual checklist in the Output panel.
Needs the vendored d3, d3-cloud, topojson-client and world-atlas (uv run qubit assets). Tick the list in dark AND light theme; report failures by chart name."""
import qb
import qb.charts as ch

TABS = {"chord": "Flow & hierarchy", "arc_diagram": "Flow & hierarchy", "edge_bundling": "Flow & hierarchy", "circle_packing": "Flow & hierarchy",
        "voronoi": "Points & text", "word_cloud": "Points & text", "chernoff": "Points & text"}
d3s = [c for c in ch.CHARTS.values() if c.lib == "d3"]
for c in d3s:
    df, kw = c.sample()
    qb.chart(c.name, df, tab=TABS.get(c.name, "Maps"), id=f"gal_d_{c.name}", height=460, **kw)
df, kw = ch.CHARTS["choropleth"].sample()
qb.chart("choropleth", df, tab="Maps", id="gal_d_choro_orth", title="choropleth: orthographic, diverging", height=460, projection="orthographic", scheme="div", **kw)
qb.chart("choropleth", df, tab="Maps", id="gal_d_choro_merc", title="choropleth: mercator, amber", height=460, projection="mercator", scheme="amber", **kw)
df, kw = ch.CHARTS["chord"].sample()
qb.chart("chord", df, tab="Flow & hierarchy", id="gal_d_chord_dir", title="chord: directed", height=460, directed=True, **kw)
qb.text("Visual checklist (dark and light theme):\n"
        "Flow & hierarchy\n 1. [ ] chord: arcs sized by flow, ribbons coloured by source, hover an arc fades the other ribbons, directed version has arrowheads\n"
        " 2. [ ] arc_diagram: arcs above one line, width = weight, hover a node highlights its arcs, labels readable\n"
        " 3. [ ] edge_bundling: leaves on a circle grouped by group, links bundled, hover a label highlights its links, group legend top-left\n"
        " 4. [ ] circle_packing: nested circles, leaf area = value, labels only in big circles, tooltip shows the path\n"
        "Points & text\n 5. [ ] voronoi: cells coloured by value with a legend, points visible, axes readable\n"
        " 6. [ ] word_cloud: words do not overlap, some vertical, tooltip = value (needs d3-cloud: if the card shows an error, tell me its text)\n"
        " 7. [ ] chernoff: 12 faces differ visibly, the key under the faces names the columns\n"
        "Maps\n 8. [ ] choropleth: countries coloured, badge 'N unmatched' (the sample contains 'Narnia' on purpose), hover the badge lists names, orthographic shows a globe, mercator has no Antarctica\n"
        " 9. [ ] cartogram: circles near their countries, no overlap, area = value\n10. [ ] proportional_symbol: circles at cities, colour legend\n11. [ ] geo_scatter: points, hover shows the nearest point's label\n"
        "12. [ ] dot_density: dots only inside the countries, '1 dot = N' note\n13. [ ] flow_map: arcs follow great circles, wider = more\n14. [ ] isopleth: smooth bands clipped to the map outline, note says IDW\n"
        "15. [ ] card menu: PNG, PNG 4K, SVG, PNG light for print, Copy image; the SVG opens in a browser (brand fonts are not embedded)\n16. [ ] theme toggle, resize, fullscreen, pop-out and Studio all redraw without a blank card\n17. [ ] Export run as HTML report: d3 cards appear as static light images",
        title="P8b checklist", tab="Maps", id="gal_d_check")
print(f"{len(d3s)} D3 types shown; samples are synthetic.")
