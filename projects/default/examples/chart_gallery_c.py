"""P5c gallery: ECharts charts on synthetic samples (not real data), tab "Network & hierarchy", then a visual checklist in the console.
Needs the vendored ECharts (uv run qubit assets). Tick the list in the viewer, in dark AND light theme; report any failure with the chart name."""
import qb
import qb.charts as ch

CHECK = {
    "graph": "nodes sized by total flow, drag a node and the layout reacts, wheel zoom + pan, hover a node highlights its neighbours, tooltip shows name: value",
    "tree": "collapsible nodes (click), labels left of parents and right of leaves, hover highlights descendants, tooltip shows name: value",
}
c = [x for x in ch.CHARTS.values() if x.lib == "echarts"]
for x in c:
    df, kw = x.sample()
    qb.chart(x.name, df, tab="Network & hierarchy", id=f"gal_c_{x.name}", height=420, **kw)
df, kw = ch.CHARTS["graph"].sample()
qb.chart("graph", df, tab="Network & hierarchy", id="gal_c_graph_circ", title="graph: circular, directed", height=420, layout="circular", directed=True, **kw)
df, kw = ch.CHARTS["tree"].sample()
qb.chart("tree", df, tab="Network & hierarchy", id="gal_c_tree_radial", title="tree: radial", height=420, layout="radial", **kw)
par, pk = ch.net._s_parents()
qb.chart("tree", par, tab="Network & hierarchy", id="gal_c_tree_parent", title="tree: parent + child columns, top to bottom", height=420, orient="TB", **pk)
qb.echarts(ch.net.tree_option({"name": "Entry?", "children": [{"name": "Trend up", "children": [{"name": "Buy"}, {"name": "Skip"}]}, {"name": "Range", "children": [{"name": "Fade"}]}]}),
           "tree from a nested dict (decision tree)", tab="Network & hierarchy", id="gal_c_tree_dict", height=360)
qb.text("Visual checklist (dark and light theme):\n" + "\n".join(f"{i}. [ ] {x.name:<8} {CHECK.get(x.name, '')}" for i, x in enumerate(c, 1)) + "\n"
        "3. [ ] circular graph: arrows visible, labels rotate around the ring\n4. [ ] radial tree: root in the centre\n5. [ ] parent/child tree: vertical (TB), 3 roots under a synthetic 'all'\n6. [ ] nested-dict tree opens fully\n"
        "7. [ ] card menu: PNG, PNG 4K, SVG, PNG light for print, Copy image all work and look right; the pop-out window renders the same cards\n8. [ ] theme toggle redraws without a blank card\n9. [ ] Export run as HTML report: echarts cards appear as static light images",
        title="P5c checklist", tab="Network & hierarchy", id="gal_c_check")
print(f"{len(c)} ECharts types shown; samples are synthetic.")
