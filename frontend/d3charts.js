// Qubit D3 card (kind "d3"): item = {recipe, data, opts}. The recipe NAME picks one of the fixed renderers below (REC); the payload is JSON data, never code.
// d3 (+ d3-cloud, topojson-client, the world-atlas map) load from /vendor on the first card that needs them, with AMD `define` hidden (Monaco's loader would swallow the UMD).
// Every colour comes from the brand tokens through the shared "@token" resolver (tokens.js); user strings reach the DOM only as textContent / attributes of SVG text.
import { resolve, MAP } from '/static/tokens.js';

const URL_ = { d3: '/vendor/d3/dist/d3.min.js', cloud: '/vendor/d3-cloud/build/d3.layout.cloud.js', topo: '/vendor/topojson-client/dist/topojson-client.min.js' };
const GET_ = { d3: () => window.d3, cloud: () => window.d3?.layout?.cloud || window.cloud, topo: () => window.topojson }, ATLAS = '/vendor/world-atlas/countries-110m.json';
const jobs = {};
export const lib = (k) => GET_[k]() ? Promise.resolve(GET_[k]()) : (jobs[k] ||= fetch(URL_[k]).then((r) => { if (!r.ok) throw new Error(`${k} is missing. Run: uv run qubit assets`); return r.text(); }).then((code) => {
  const s = document.createElement('script'); s.text = `(function(define,exports,module){${code}\n}).call(window)`; document.head.append(s); s.remove();
  if (!GET_[k]()) throw new Error(`${k} did not initialise`); return GET_[k]();
}).catch((e) => { delete jobs[k]; throw e; }));
let atlas; const loadAtlas = () => (atlas ||= fetch(ATLAS).then((r) => { if (!r.ok) throw new Error('world-atlas is missing. Run: uv run qubit assets'); return r.json(); }).catch((e) => { atlas = null; throw e; }));
export const RECIPES = ['chord', 'arc_diagram', 'edge_bundling', 'circle_packing', 'voronoi', 'word_cloud', 'chernoff', 'choropleth', 'proportional_symbol', 'dot_density', 'flow_map', 'cartogram', 'isopleth', 'geo_scatter'];
const PROJ = { naturalEarth1: 'geoNaturalEarth1', equalEarth: 'geoEqualEarth', mercator: 'geoMercator', orthographic: 'geoOrthographic' };
const fid = (f) => f.id ?? (f.properties?.name === 'Kosovo' ? 'XK' : null), cut = (s, n) => (s.length > n ? s.slice(0, Math.max(1, n - 1)) + '\u2026' : s);

// ---- shared helpers; X = { d3, s (svg selection), w, h, data, opts, pal, c(token), cat(i), scheme(extent), tip(sel, fn), miss[], font } ----
function legend(X, sc, ext, label) { // gradient bar bottom-left for a sequential / diverging scale
  const { d3, s, h, font } = X, id = 'lg' + Math.random().toString(36).slice(2, 8), g = s.append('g').attr('transform', `translate(14,${h - 34})`), defs = s.append('defs');
  const gr = defs.append('linearGradient').attr('id', id); d3.range(0, 1.01, 0.1).forEach((t) => gr.append('stop').attr('offset', t).attr('stop-color', sc(ext[0] + t * (ext[1] - ext[0]))));
  g.append('rect').attr('width', 130).attr('height', 8).attr('fill', `url(#${id})`).attr('stroke', X.c('grid'));
  [[0, 'start', ext[0]], [130, 'end', ext[1]]].forEach(([x, a, v]) => g.append('text').attr('x', x).attr('y', 21).attr('text-anchor', a).attr('fill', X.c('dim')).attr('font-size', 10).attr('font-family', font.mono).text(d3.format(',.4~g')(v)));
  if (label) g.append('text').attr('y', -4).attr('fill', X.c('dim')).attr('font-size', 10).attr('font-family', font.ui).text(label);
}
function cats(X, names) { // category legend (top-left)
  names.slice(0, 13).forEach((n, i) => { const g = X.s.append('g').attr('transform', `translate(14,${16 + i * 15})`); g.append('circle').attr('r', 4).attr('fill', X.cat(i)); g.append('text').attr('x', 10).attr('y', 3.5).attr('font-size', 10).attr('fill', X.c('dim')).attr('font-family', X.font.ui).text(cut(String(n), 22)); });
}
function note(X, t) { X.s.append('text').attr('x', X.w - 12).attr('y', X.h - 10).attr('text-anchor', 'end').attr('font-size', 10).attr('fill', X.c('dim')).attr('font-family', X.font.ui).text(t); }
const nf = (d3, v) => d3.format(',.4~g')(v);

// ---- non-geo recipes ----
const REC = {
  chord(X) {
    const { d3, w, h, s } = X, { names, matrix } = X.data, dir = !!X.opts.directed, R = Math.min(w, h) / 2 - 78, g = s.append('g').attr('transform', `translate(${w / 2},${h / 2})`);
    const ch = (dir ? d3.chordDirected() : d3.chord()).padAngle(0.05).sortSubgroups(d3.descending)(matrix), arc = d3.arc().innerRadius(R - 14).outerRadius(R), rib = (dir ? d3.ribbonArrow() : d3.ribbon()).radius(R - 16);
    const rb = g.append('g').selectAll('path').data(ch).join('path').attr('d', rib).attr('fill', (d) => X.cat(d.source.index)).attr('fill-opacity', 0.6).attr('stroke', X.c('bg')).attr('stroke-width', 0.5);
    X.tip(rb, (d) => `${names[d.source.index]} ${dir ? '\u2192' : '\u2194'} ${names[d.target.index]}: ${nf(d3, d.source.value)}`);
    const gr = g.append('g').selectAll('g').data(ch.groups).join('g');
    gr.append('path').attr('d', arc).attr('fill', (d) => X.cat(d.index)).attr('stroke', X.c('bg'));
    X.tip(gr.select('path'), (d) => `${names[d.index]}: ${nf(d3, d.value)}`);
    gr.on('mouseenter', (e, d) => rb.attr('fill-opacity', (r) => (r.source.index === d.index || r.target.index === d.index ? 0.85 : 0.08))).on('mouseleave', () => rb.attr('fill-opacity', 0.6));
    gr.append('text').each(function (d) { d.a = (d.startAngle + d.endAngle) / 2; }).attr('transform', (d) => `rotate(${d.a * 180 / Math.PI - 90}) translate(${R + 6})${d.a > Math.PI ? 'rotate(180)' : ''}`).attr('text-anchor', (d) => (d.a > Math.PI ? 'end' : 'start')).attr('dy', '0.32em').attr('font-size', 11).attr('fill', X.c('text')).attr('font-family', X.font.ui).text((d) => cut(names[d.index], 18));
  },
  arc_diagram(X) {
    const { d3, w, h, s } = X, { nodes, links } = X.data, m = 30, n = nodes.length, base = h * 0.64, x = (i) => m + (n < 2 ? 0 : i * (w - 2 * m) / (n - 1)), mv = d3.max(links, (l) => l.v) || 1, lw = d3.scaleSqrt([0, mv], [0.6, 6]);
    const rn = d3.scaleSqrt([0, d3.max(nodes, (d) => d.v) || 1], [2, 8]), ar = s.append('g').attr('fill', 'none').selectAll('path').data(links.slice().sort((a, b) => a.v - b.v)).join('path')
      .attr('d', (l) => { const a = x(Math.min(l.s, l.t)), b = x(Math.max(l.s, l.t)); return `M${a},${base}A${(b - a) / 2},${Math.min((b - a) / 2, base - 24)} 0 0 1 ${b},${base}`; }).attr('stroke', X.c('accent')).attr('stroke-opacity', 0.45).attr('stroke-width', (l) => lw(l.v));
    X.tip(ar, (l) => `${nodes[l.s].id} \u2194 ${nodes[l.t].id}: ${nf(d3, l.v)}`);
    const nd = s.append('g').selectAll('g').data(nodes).join('g').attr('transform', (d, i) => `translate(${x(i)},${base})`);
    nd.append('circle').attr('r', (d) => rn(d.v)).attr('fill', X.c('amber')).attr('stroke', X.c('bg'));
    X.tip(nd, (d) => `${d.id}: ${nf(d3, d.v)}`);
    nd.on('mouseenter', (e, d) => ar.attr('stroke-opacity', (l) => (nodes[l.s] === d || nodes[l.t] === d ? 0.9 : 0.06))).on('mouseleave', () => ar.attr('stroke-opacity', 0.45));
    const step = Math.ceil(n / Math.max(4, (w - 2 * m) / 14));
    nd.filter((d, i) => i % step === 0).append('text').attr('transform', 'translate(0,12)rotate(60)').attr('font-size', 10).attr('fill', X.c('text')).attr('font-family', X.font.ui).text((d) => cut(d.id, 16));
  },
  edge_bundling(X) {
    const { d3, w, h, s } = X, root = d3.hierarchy(X.data.tree), R = Math.min(w, h) / 2 - 96, beta = Math.min(1, Math.max(0, X.opts.beta ?? 0.85));
    d3.cluster().size([2 * Math.PI, R])(root);
    const by = new Map(root.leaves().map((n) => [n.data.name, n])), gi = new Map((root.children || []).map((g, i) => [g.data.name, i])), g = s.append('g').attr('transform', `translate(${w / 2},${h / 2})`);
    const ln = d3.lineRadial().curve(d3.curveBundle.beta(beta)).radius((d) => d.y).angle((d) => d.x), mv = d3.max(X.data.links, (l) => l.v) || 1;
    const ps = g.append('g').attr('fill', 'none').selectAll('path').data(X.data.links.filter((l) => by.has(l.s) && by.has(l.t))).join('path').attr('d', (l) => ln(by.get(l.s).path(by.get(l.t)))).attr('stroke', (l) => X.cat(gi.get(by.get(l.s).parent.data.name))).attr('stroke-opacity', 0.4).attr('stroke-width', (l) => 0.6 + 1.6 * l.v / mv);
    X.tip(ps, (l) => `${l.s} \u2192 ${l.t}: ${nf(d3, l.v)}`);
    const lf = g.append('g').selectAll('text').data(root.leaves()).join('text').attr('transform', (d) => `rotate(${d.x * 180 / Math.PI - 90})translate(${d.y + 6})${d.x > Math.PI ? 'rotate(180)' : ''}`).attr('text-anchor', (d) => (d.x > Math.PI ? 'end' : 'start')).attr('dy', '0.32em').attr('font-size', 10).attr('fill', X.c('text')).attr('font-family', X.font.ui).text((d) => cut(d.data.name, 16));
    lf.on('mouseenter', (e, d) => ps.attr('stroke-opacity', (l) => (l.s === d.data.name || l.t === d.data.name ? 0.9 : 0.05))).on('mouseleave', () => ps.attr('stroke-opacity', 0.4));
    cats(X, [...gi.keys()]);
  },
  circle_packing(X) {
    const { d3, w, h, s } = X, root = d3.hierarchy(X.data).sum((d) => (d.children ? 0 : d.value ?? 1)).sort((a, b) => b.value - a.value), top = new Map((root.children || []).map((c, i) => [c, i]));
    d3.pack().size([w - 8, h - 8]).padding(3)(root);
    const g = s.append('g').attr('transform', 'translate(4,4)'), nd = g.selectAll('g').data(root.descendants().slice(1)).join('g').attr('transform', (d) => `translate(${d.x},${d.y})`);
    const ti = (d) => { let a = d; while (a.parent && a.parent !== root) a = a.parent; return top.get(a) ?? 0; };
    nd.append('circle').attr('r', (d) => d.r).attr('fill', (d) => (d.children ? X.c('grid') : X.cat(ti(d)))).attr('fill-opacity', (d) => (d.children ? 0.35 : 0.8)).attr('stroke', (d) => (d.children ? X.c('dim') : X.c('bg'))).attr('stroke-opacity', 0.6);
    X.tip(nd, (d) => `${d.ancestors().reverse().slice(1).map((a) => a.data.name).join(' / ')}: ${nf(d3, d.value)}`);
    if (X.opts.labels !== false) nd.filter((d) => !d.children && d.r > 14).append('text').attr('text-anchor', 'middle').attr('dy', '0.32em').attr('font-size', 10).attr('fill', X.c('bg')).attr('pointer-events', 'none').attr('font-family', X.font.ui).text((d) => cut(d.data.name, Math.floor(d.r / 3.2)));
  },
  voronoi(X) {
    const { d3, w, h, s } = X, { x, y, v } = X.data, m = 34, sx = d3.scaleLinear(d3.extent(x), [m, w - m]).nice(), sy = d3.scaleLinear(d3.extent(y), [h - m, m]).nice(), pts = x.map((_, i) => [sx(x[i]), sy(y[i])]);
    const vor = d3.Delaunay.from(pts).voronoi([m, m, w - m, h - m]), sc = v ? X.scheme(d3.extent(v)) : null;
    const cl = s.append('g').selectAll('path').data(pts).join('path').attr('d', (d, i) => vor.renderCell(i)).attr('fill', (d, i) => (sc ? sc(v[i]) : X.c('grid'))).attr('fill-opacity', sc ? 0.8 : 0.45).attr('stroke', X.c('bg')).attr('stroke-width', 1);
    X.tip(cl, (d, i) => `x ${nf(d3, x[i])}, y ${nf(d3, y[i])}${v ? `, value ${nf(d3, v[i])}` : ''}`);
    s.append('g').selectAll('circle').data(pts).join('circle').attr('cx', (d) => d[0]).attr('cy', (d) => d[1]).attr('r', 1.8).attr('fill', X.c('text')).attr('pointer-events', 'none');
    [[d3.axisBottom(sx).ticks(6), h - m + 4], [d3.axisLeft(sy).ticks(5), 0]].forEach(([ax, ty], i) => s.append('g').attr('transform', i ? `translate(${m - 4},0)` : `translate(0,${ty})`).call(ax).call((a) => { a.select('.domain').attr('stroke', X.c('grid')); a.selectAll('line').attr('stroke', X.c('grid')); a.selectAll('text').attr('fill', X.c('dim')).attr('font-family', X.font.mono).attr('font-size', 10); }));
    if (sc) legend(X, sc, d3.extent(v), 'value');
  },
  async word_cloud(X) {
    const { d3, w, h, s } = X, cloud = await lib('cloud'), ws = X.data.words, mx = d3.max(ws, (d) => d.v) || 1, big = Math.min(w, h) / 6, rnd = d3.randomLcg(X.opts.seed ?? 1);
    const placed = await new Promise((ok) => cloud().size([w, h]).words(ws.map((d) => ({ text: d.t, v: d.v, size: 11 + (big - 11) * Math.sqrt(d.v / mx) }))).padding(2).font(X.font.ui).fontSize((d) => d.size).random(rnd)
      .rotate(() => (X.opts.spin === 'none' ? 0 : rnd() < 0.25 ? 90 : 0)).on('end', ok).start());
    const t = s.append('g').attr('transform', `translate(${w / 2},${h / 2})`).selectAll('text').data(placed).join('text').attr('transform', (d) => `translate(${d.x},${d.y})rotate(${d.rotate})`).attr('text-anchor', 'middle').attr('font-family', X.font.ui).attr('font-size', (d) => d.size).attr('fill', (d, i) => X.cat(i % 5)).text((d) => d.text);
    X.tip(t, (d) => `${d.text}: ${nf(d3, d.v)}`);
    if (placed.length < ws.length) { note(X, `${ws.length - placed.length} of ${ws.length} words did not fit (raise the card height or lower max_words)`); }
  },
  chernoff(X) {
    const { d3, w, h, s } = X, { ids, features, face, v } = X.data, n = ids.length, key = Math.ceil(face.length / 2), H = h - 14 * key - 22;
    const cols = Math.max(1, X.opts.ncols || Math.ceil(Math.sqrt(n * w / Math.max(H, 60)))), rows = Math.ceil(n / cols), cw = w / cols, chh = H / rows, r = Math.min(cw / 2, (chh - 14) / 2) * 0.88;
    const ex = features.map((_, j) => d3.extent(v, (row) => row[j])), f = (row, j) => (j < features.length && ex[j][1] > ex[j][0] ? (row[j] - ex[j][0]) / (ex[j][1] - ex[j][0]) : 0.5), st = (g) => g.attr('fill', 'none').attr('stroke', X.c('accent')).attr('stroke-width', 1.4).attr('stroke-linecap', 'round');
    const fc = s.append('g').selectAll('g').data(v).join('g').attr('transform', (d, i) => `translate(${(i % cols + 0.5) * cw},${Math.floor(i / cols) * chh + chh / 2 - 6})`);
    fc.each(function (row) {
      const g = d3.select(this), F = (j) => f(row, j), rx = r * (0.55 + 0.45 * F(0)), ry = r * (0.7 + 0.3 * F(1)), er = r * (0.06 + 0.09 * F(2)), sp = r * (0.18 + 0.22 * F(3)), pr = er * (0.25 + 0.6 * F(4)), sl = (F(5) - 0.5) * r * 0.3, nl = r * (0.1 + 0.25 * F(6)), mw = r * (0.15 + 0.35 * F(7)), sm = (F(8) - 0.5) * r * 0.55, my = ry * (0.45 + 0.25 * F(9)), ey = -ry * 0.25;
      st(g.append('ellipse').attr('rx', rx).attr('ry', ry));
      [-1, 1].forEach((k) => { st(g.append('circle').attr('cx', k * sp).attr('cy', ey).attr('r', er)); g.append('circle').attr('cx', k * sp).attr('cy', ey).attr('r', pr).attr('fill', X.c('text')); st(g.append('line').attr('x1', k * (sp - er * 1.4)).attr('y1', ey - er * 1.8 - sl).attr('x2', k * (sp + er * 1.4)).attr('y2', ey - er * 1.8 + sl)); });
      st(g.append('line').attr('y1', ey + er * 1.2).attr('y2', ey + er * 1.2 + nl)); st(g.append('path').attr('d', `M${-mw},${my}Q0,${my + sm} ${mw},${my}`));
    });
    fc.append('text').attr('y', r * 1.0 + 11).attr('text-anchor', 'middle').attr('font-size', 10).attr('fill', X.c('dim')).attr('font-family', X.font.ui).text((d, i) => cut(ids[i], Math.max(4, Math.floor(cw / 6.5))));
    X.tip(fc, (d, i) => `${ids[i]}\n${features.map((c, j) => `${c}: ${nf(d3, d[j])}`).join('\n')}`);
    face.forEach((t, j) => s.append('text').attr('x', 12 + (j % 2) * w / 2).attr('y', h - 8 - (key - 1 - Math.floor(j / 2)) * 14).attr('font-size', 10).attr('fill', X.c('dim')).attr('font-family', X.font.ui).text(`${t} = ${cut(features[j], 28)}`));
  },
};

// ---- map recipes: one shared basemap (world-atlas countries, ids = ISO 3166-1 numeric) ----
async function base(X) {
  const { d3, w, h, s } = X, [topo, tj] = await Promise.all([loadAtlas(), lib('topo')]), merc = X.opts.projection === 'mercator', all = tj.feature(topo, topo.objects.countries).features, feats = merc ? all.filter((f) => f.id !== '010') : all;
  const proj = d3[PROJ[X.opts.projection || 'naturalEarth1']](), sph = { type: 'Sphere' }; if (X.opts.projection === 'orthographic') proj.rotate(X.opts.rotate || [0, -20]).clipAngle(90);
  proj.fitExtent([[10, 10], [w - 10, h - 10]], merc ? { type: 'FeatureCollection', features: feats } : sph);
  const path = d3.geoPath(proj), by = new Map(feats.map((f) => [fid(f), f])), vis = (lon, lat) => X.opts.projection !== 'orthographic' || d3.geoDistance([lon, lat], proj.invert([w / 2, h / 2]) || [0, 0]) < Math.PI / 2;
  s.append('path').attr('d', path(sph)).attr('fill', X.c('bg')).attr('stroke', X.c('grid'));
  s.append('path').attr('d', path(d3.geoGraticule10())).attr('fill', 'none').attr('stroke', X.c('grid')).attr('stroke-opacity', 0.35).attr('stroke-width', 0.5);
  const land = s.append('g').selectAll('path').data(feats).join('path').attr('d', path).attr('fill', X.c('grid')).attr('fill-opacity', 0.55).attr('stroke', X.c('bg')).attr('stroke-width', 0.5);
  return { proj, path, feats, by, land, vis, pt: (lon, lat) => (vis(lon, lat) ? proj([lon, lat]) : null), rnd: d3.randomLcg(7) };
}
const absent = (X, M, ids) => ids.filter((r) => !M.by.has(r.id)).forEach((r) => X.miss.push(`${r.name || r.id} (not on the 110m map)`));
const MAPS = {
  async choropleth(X) {
    const { d3 } = X, M = await base(X), rows = X.data.rows, val = new Map(rows.map((r) => [r.id, r])), ext = d3.extent(rows, (r) => r.v), sc = X.scheme(ext);
    M.land.attr('fill', (f) => (val.has(fid(f)) ? sc(val.get(fid(f)).v) : X.c('grid'))).attr('fill-opacity', (f) => (val.has(fid(f)) ? 0.95 : 0.35));
    X.tip(M.land, (f) => (val.has(fid(f)) ? `${val.get(fid(f)).name}: ${nf(d3, val.get(fid(f)).v)}` : `${f.properties?.name || 'Unknown'}: no data`)); absent(X, M, rows); legend(X, sc, ext, 'value');
  },
  async proportional_symbol(X) {
    const { d3 } = X, M = await base(X), D = X.data, reg = !!D.rows; let pts;
    if (reg) { absent(X, M, D.rows); pts = D.rows.filter((r) => M.by.has(r.id)).map((r) => { const c = d3.geoCentroid(M.by.get(r.id)); return { xy: M.pt(c[0], c[1]), s: r.s, l: r.name }; }).filter((p) => p.xy); }
    else pts = D.lat.map((la, i) => ({ xy: M.pt(D.lon[i], la), s: D.s[i], c: D.c?.[i], l: D.l?.[i] })).filter((p) => p.xy);
    const rs = d3.scaleSqrt([0, d3.max(pts, (p) => p.s) || 1], [0, Math.min(X.w, X.h) / 13]), num = D.c && !D.cats, sc = num ? X.scheme(d3.extent(D.c)) : null;
    const cs = X.s.append('g').selectAll('circle').data(pts).join('circle').attr('cx', (p) => p.xy[0]).attr('cy', (p) => p.xy[1]).attr('r', (p) => rs(p.s)).attr('fill', (p) => (D.cats ? X.cat(p.c) : sc ? sc(p.c) : X.c('accent'))).attr('fill-opacity', 0.6).attr('stroke', X.c('text')).attr('stroke-width', 0.6);
    X.tip(cs, (p) => `${p.l ? p.l + ': ' : ''}${nf(d3, p.s)}`); if (sc) legend(X, sc, d3.extent(D.c), 'colour'); else if (D.cats) cats(X, D.cats); note(X, 'circle area = size');
  },
  async dot_density(X) {
    const { d3 } = X, M = await base(X), D = X.data, per = X.opts.per || 1, dots = []; let lost = 0;
    if (D.rows) { absent(X, M, D.rows); D.rows.forEach((r) => { const f = M.by.get(r.id); if (!f) return; const b = M.path.bounds(f); let got = 0, tries = 0; while (got < r.n && tries++ < r.n * 60 + 200) { const x = b[0][0] + M.rnd() * (b[1][0] - b[0][0]), y = b[0][1] + M.rnd() * (b[1][1] - b[0][1]), p = M.proj.invert([x, y]); if (p && d3.geoContains(f, p)) { dots.push([x, y]); got++; } } lost += r.n - got; });
      X.tip(M.land, (f) => { const r = D.rows.find((q) => q.id === fid(f)); return r ? `${r.name}: ${nf(d3, r.v)} (${r.n} dots)` : `${f.properties?.name || 'Unknown'}: no data`; }); }
    else D.lat.forEach((la, i) => { const p = M.pt(D.lon[i], la); if (p) for (let k = 0; k < D.n[i]; k++) dots.push([p[0] + (M.rnd() - 0.5) * 7, p[1] + (M.rnd() - 0.5) * 7]); });
    X.s.append('path').attr('d', dots.map((d) => `M${d[0].toFixed(1)},${d[1].toFixed(1)}h0`).join('')).attr('stroke', X.c('accent')).attr('stroke-width', 2.4).attr('stroke-linecap', 'round').attr('stroke-opacity', 0.8).attr('pointer-events', 'none');
    if (lost) X.miss.push(`${lost} dot(s) could not be placed inside their country`); note(X, `1 dot = ${nf(d3, per)}`);
  },
  async flow_map(X) {
    const { d3 } = X, M = await base(X), fl = X.data.flows.slice().sort((a, b) => a.v - b.v), lw = d3.scaleSqrt([0, d3.max(fl, (f) => f.v) || 1], [0.6, 6]);
    const ps = X.s.append('g').attr('fill', 'none').selectAll('path').data(fl).join('path').attr('d', (f) => M.path({ type: 'LineString', coordinates: [f.a, f.b] })).attr('stroke', X.c('accent')).attr('stroke-opacity', 0.6).attr('stroke-width', (f) => lw(f.v)).attr('stroke-linecap', 'round');
    X.tip(ps, (f) => `${f.from ?? f.a.join(', ')} \u2192 ${f.to ?? f.b.join(', ')}: ${nf(d3, f.v)}`);
    X.s.append('g').selectAll('circle').data(fl.map((f) => M.pt(...f.b)).filter(Boolean)).join('circle').attr('cx', (p) => p[0]).attr('cy', (p) => p[1]).attr('r', 2.4).attr('fill', X.c('amber')).attr('pointer-events', 'none'); note(X, 'arc width = value, dot = destination');
  },
  async cartogram(X) {
    const { d3 } = X, M = await base(X), rows = X.data.rows; absent(X, M, rows);
    const nd = rows.filter((r) => M.by.has(r.id)).map((r) => { const p = M.proj(d3.geoCentroid(M.by.get(r.id))) || [X.w / 2, X.h / 2]; return { ...r, x0: p[0], x: p[0], y0: p[1], y: p[1] }; }), mx = d3.max(nd, (d) => d.v) || 1, rs = d3.scaleSqrt([0, mx], [0, Math.min(X.w, X.h) / 9]), ext = d3.extent(nd, (d) => d.v), sc = X.scheme(ext);
    M.land.attr('fill-opacity', 0.18); const sim = d3.forceSimulation(nd).force('x', d3.forceX((d) => d.x0).strength(0.12)).force('y', d3.forceY((d) => d.y0).strength(0.12)).force('c', d3.forceCollide((d) => rs(d.v) + 1).iterations(3)).stop(); for (let i = 0; i < 300; i++) sim.tick();
    const g = X.s.append('g').selectAll('g').data(nd).join('g').attr('transform', (d) => `translate(${d.x},${d.y})`);
    g.append('circle').attr('r', (d) => rs(d.v)).attr('fill', (d) => sc(d.v)).attr('fill-opacity', 0.85).attr('stroke', X.c('bg'));
    g.filter((d) => rs(d.v) > 15).append('text').attr('text-anchor', 'middle').attr('dy', '0.32em').attr('font-size', 10).attr('fill', X.c('bg')).attr('pointer-events', 'none').attr('font-family', X.font.ui).text((d) => cut(d.name, Math.floor(rs(d.v) / 3.4)));
    X.tip(g, (d) => `${d.name}: ${nf(d3, d.v)}`); legend(X, sc, ext, 'value'); note(X, 'circle area = value; position = nearest free spot to the country centroid');
  },
  async isopleth(X) {
    const { d3, w, h } = X, M = await base(X), D = X.data, GW = 96, GH = 48, pw = X.opts.power ?? 2, P = D.lat.map((la, i) => ({ xy: M.pt(D.lon[i], la), v: D.v[i] })).filter((p) => p.xy), sph = M.path.bounds({ type: 'Sphere' }), [x0, y0] = sph[0], cw = (sph[1][0] - x0) / GW, chh = (sph[1][1] - y0) / GH;
    if (P.length < 3) throw new Error('isopleth: fewer than 3 points are visible in this projection');
    const val = new Float64Array(GW * GH); for (let j = 0; j < GH; j++) for (let i = 0; i < GW; i++) { const x = x0 + (i + 0.5) * cw, y = y0 + (j + 0.5) * chh; let a = 0, b = 0; for (const p of P) { const d2 = (p.xy[0] - x) ** 2 + (p.xy[1] - y) ** 2 + 1e-6, k = d2 ** (-pw / 2); a += k * p.v; b += k; } val[j * GW + i] = a / b; }
    const ext = d3.extent(P, (p) => p.v), th = d3.ticks(ext[0], ext[1], X.opts.levels || 8), sc = X.scheme(ext), tr = d3.geoPath(d3.geoTransform({ point(x, y) { this.stream.point(x0 + x * cw, y0 + y * chh); } })), id = 'cp' + Math.random().toString(36).slice(2, 8);
    X.s.append('defs').append('clipPath').attr('id', id).append('path').attr('d', M.path({ type: 'Sphere' }));
    X.s.append('g').attr('clip-path', `url(#${id})`).selectAll('path').data(d3.contours().size([GW, GH]).thresholds(th)(Array.from(val))).join('path').attr('d', tr).attr('fill', (d) => sc(d.value)).attr('fill-opacity', 0.7).attr('stroke', X.c('bg')).attr('stroke-width', 0.6);
    M.land.attr('fill', 'none').attr('fill-opacity', 1).attr('stroke', X.c('dim')).attr('stroke-opacity', 0.5).raise();
    X.s.append('g').selectAll('circle').data(P).join('circle').attr('cx', (p) => p.xy[0]).attr('cy', (p) => p.xy[1]).attr('r', 1.8).attr('fill', X.c('text')).attr('pointer-events', 'none'); legend(X, sc, ext, 'interpolated value'); note(X, X.note || 'IDW interpolation');
  },
  async geo_scatter(X) {
    const { d3 } = X, M = await base(X), D = X.data, num = D.c && !D.cats, sc = num ? X.scheme(d3.extent(D.c)) : null, rs = D.s ? d3.scaleSqrt([0, d3.max(D.s) || 1], [1.5, Math.min(X.w, X.h) / 20]) : () => 3;
    const pts = D.lat.map((la, i) => ({ xy: M.pt(D.lon[i], la), i })).filter((p) => p.xy);
    X.s.append('g').selectAll('circle').data(pts).join('circle').attr('cx', (p) => p.xy[0]).attr('cy', (p) => p.xy[1]).attr('r', (p) => rs(D.s?.[p.i])).attr('fill', (p) => (D.cats ? X.cat(D.c[p.i]) : sc ? sc(D.c[p.i]) : X.c('accent'))).attr('fill-opacity', 0.65).attr('pointer-events', 'none');
    const dl = d3.Delaunay.from(pts, (p) => p.xy[0], (p) => p.xy[1]); // one handler + nearest point, so 20k points need no 20k listeners
    X.hit(X.s.append('rect').attr('width', X.w).attr('height', X.h).attr('fill', 'none').attr('pointer-events', 'all'), (e) => { const [mx, my] = d3.pointer(e), k = dl.find(mx, my), p = pts[k]; return p && Math.hypot(p.xy[0] - mx, p.xy[1] - my) < 14 ? `${D.l ? D.l[p.i] + '\n' : ''}${D.lat[p.i].toFixed(3)}, ${D.lon[p.i].toFixed(3)}${D.s ? `\nsize ${nf(d3, D.s[p.i])}` : ''}${D.c ? `\n${D.cats ? D.cats[D.c[p.i]] : 'value ' + nf(d3, D.c[p.i])}` : ''}` : ''; });
    if (sc) legend(X, sc, d3.extent(D.c), 'colour'); else if (D.cats) cats(X, D.cats);
  },
};
Object.assign(REC, MAPS);

// ---- scene: payload + palette -> svg (also used offscreen for exports) ----
export async function scene(d3, svgNode, pay, w, h, p, env, tipFn) {
  if (!RECIPES.includes(pay?.recipe)) throw new Error(`unknown d3 recipe ${JSON.stringify(pay?.recipe)}`); // whitelist, defence in depth (qb.show checks too)
  const { C, palette, fx } = env, pal = palette(p), read = (n) => C(MAP[p][n]), c = (n) => resolve('@' + n, read), s = d3.select(svgNode), way = [c('accent'), c('amber'), c('violet'), C(`${p}-cb1`), C(`${p}-cb2`), c('gain'), c('loss')];
  s.attr('viewBox', `0 0 ${w} ${h}`).attr('width', w).attr('height', h).attr('xmlns', 'http://www.w3.org/2000/svg').selectAll('*').remove();
  s.append('rect').attr('width', w).attr('height', h).attr('fill', fx?.bgc ? fx.bgc() : pal.bg);
  const S = { seq: [c('grid'), c('accent')], amber: [c('grid'), c('amber')], violet: [c('grid'), c('violet')], div: [C(`${p}-cb1`), c('grid'), C(`${p}-cb2`)] };
  const X = { d3, s, w, h, data: pay.data, opts: pay.opts || {}, note: pay.note, pal, c, font: { ui: C('ui'), mono: C('mono') }, miss: [], cat: (i) => way[Math.abs(i | 0) % way.length],
    scheme(ext) { const k = this.opts.scheme || 'seq', cols = S[k] || S.seq, lo = ext[0], hi = ext[1] > ext[0] ? ext[1] : ext[0] + 1; if (k !== 'div') return d3.scaleSequential([lo, hi], d3.interpolateRgbBasis(cols)); const m = lo < 0 && hi > 0 ? 0 : (lo + hi) / 2; return d3.scaleDiverging([lo, m, hi], d3.interpolateRgbBasis(cols)); },
    hit: (sel, fn) => tipFn && sel.on('mousemove', (e) => tipFn(e, fn(e))).on('mouseleave', () => tipFn(null)) };
  X.tip = (sel, fn) => { if (tipFn) sel.on('mousemove.tip', function (e, d) { tipFn(e, fn(d, Array.prototype.indexOf.call(this.parentNode.children, this))); }).on('mouseleave.tip', () => tipFn(null)); };
  await REC[pay.recipe](X);
  const un = pay.unmatched, own = X.miss.length; X.miss = [...(un?.names || []), ...X.miss]; X.unmatched = (un?.n || 0) + own;
  return X;
}

export function d3Renderer({ h, ic, C, palette, J, save, slug, toast, copyText }) {
  const blobOf = (u) => fetch(u).then((r) => r.blob());
  async function svgText(pay, p, w, hh, fx) { // offscreen svg string: exports never depend on the card size or the live theme
    const d3 = await lib('d3'), n = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), sc = fx ? fx.s(w) : 1, vw = w / sc, vh = hh / sc, X = await scene(d3, n, pay, vw, vh, p, { C, palette, fx }); // Studio: a virtual canvas 1280/k px wide, scaled up like the ECharts renderer
    if (fx?.bake) bake(d3, n, fx, vw, vh, C); if (fx) { n.setAttribute('width', w); n.setAttribute('height', hh); }
    return { text: new XMLSerializer().serializeToString(n), miss: X.miss };
  }
  function bake(d3, n, fx, w, hh, C) { // Studio export: title, subtitle, note and watermark as svg text (so SVG keeps them)
    const s = d3.select(n), pal = fx.pal(), t = (x, y, txt, size, col, a = 'start') => txt && s.append('text').attr('x', x).attr('y', y).attr('text-anchor', a).attr('font-size', size).attr('fill', col).attr('font-family', C('head')).text(txt);
    t(28, 44, fx.title, 28, pal.fg); t(28, 70, fx.sub, 15, pal.text); t(28, hh - 14, fx.note, 13, pal.text); const r = fx.pos[1] === 'r'; t(r ? w - 24 : 24, fx.pos[0] === 't' ? 22 : hh - 14, fx.wm, 13, pal.text, r ? 'end' : 'start');
  }
  async function image(pay, p, fmt, w, hh, ratio = 1, fx) {
    const { text } = await svgText(pay, p, w, hh, fx), url = URL.createObjectURL(new Blob([text], { type: 'image/svg+xml' }));
    if (fmt === 'svg') return url;
    try { const im = new Image(); im.src = url; await im.decode(); const cv = document.createElement('canvas'); cv.width = Math.round(w * ratio); cv.height = Math.round(hh * ratio); cv.getContext('2d').drawImage(im, 0, 0, cv.width, cv.height); return cv.toDataURL('image/png'); } finally { URL.revokeObjectURL(url); }
  }
  return (it, body, card) => {
    const gd = h('div', { className: 'rplot', tabIndex: 0, role: 'img', ariaLabel: `${it.title || 'Chart'}. Press M for the menu, R to redraw.`, style: 'overflow:hidden' }), tip = h('div', { role: 'presentation', style: 'position:absolute;display:none;pointer-events:none;z-index:5;max-width:280px;padding:4px 8px;white-space:pre;font:12px var(--mono);color:var(--text);background:var(--raised);border:1px solid var(--line2);border-radius:3px' });
    body.append(gd, tip); const ac = new AbortController(); let pay, ro, io, raf, d3, gen = 0; const mk = () => { const n = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); n.setAttribute('style', 'display:block;width:100%;height:100%'); return n; }; let svg = mk(); gd.append(svg);
    const tipFn = (e, t) => { if (!e || !t) return void (tip.style.display = 'none'); const r = body.getBoundingClientRect(); tip.textContent = t; tip.style.display = 'block'; tip.style.left = Math.min(e.clientX - r.left + 12, r.width - 140) + 'px'; tip.style.top = Math.max(0, e.clientY - r.top + 12) + 'px'; };
    const badge = (txt, title) => h('small', { className: 'ck', textContent: txt, title }), un = h('small', { className: 'ck', hidden: true, style: 'color:var(--amber)' }), tools = [un];
    const draw = async () => { if (!pay || !gd.clientWidth) return; const w = gd.clientWidth, hh = gd.clientHeight, pp = (card.fx?.p || 'ch'), me = ++gen, n = mk(); try { const X = await scene(d3, n, pay, w, hh, pp, { C, palette, fx: card.fx }, tipFn); if (me !== gen) return; svg.replaceWith(n); svg = n; un.hidden = !X.unmatched; un.textContent = `${X.unmatched} unmatched`; un.title = X.miss.join('\n') || ''; gd.querySelectorAll('.rerr').forEach((x) => x.remove()); } catch (e) { gd.append(h('p', { className: 'rerr', textContent: e.message })); } };
    const later = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(draw); };
    const boot = async () => { try { d3 = await lib('d3'); pay = it.payload || await J(`${card.base}/item/${it.n}/data`, ac.signal); ro = new ResizeObserver(later); ro.observe(gd); await draw(); } catch (e) { if (e.name !== 'AbortError') body.append(h('p', { className: 'rerr', textContent: e.message })); } };
    if ('IntersectionObserver' in window) { io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) { io.disconnect(); boot(); } }); io.observe(body); } else boot();
    const samp = it.opts?.sampled || null; if (Array.isArray(samp)) tools.push(badge(`sampled ${samp[0].toLocaleString()}>${samp[1].toLocaleString()}`, 'The input was reduced to stay readable (node / point cap or sampling)'));
    gd.onkeydown = (e) => { const k = e.key.toLowerCase(); if (e.ctrlKey || e.metaKey || e.altKey) return; if (k === 'r') later(); else if (k === 'm' || k === 'contextmenu' || (e.shiftKey && k === 'f10')) { e.preventDefault(); const r = gd.getBoundingClientRect(); card.openMenu(r.left + 24, r.top + 24); } };
    const get = async () => pay || (pay = it.payload || await J(`${card.base}/item/${it.n}/data`, ac.signal));
    const exp = (name, p, fmt, w, hh, ratio) => async () => { try { await get(); save(await blobOf(await image(pay, p, fmt, w || gd.clientWidth, hh || gd.clientHeight, ratio)), `${slug(it.title)}${name}.${fmt}`); } catch (e) { toast('Export failed: ' + e.message); } };
    return { tools: [h('button', { className: 'ib', ariaLabel: 'Redraw (R)', title: 'Redraw (R)', onclick: later }, ic('refresh')), ...tools],
      destroy: () => { ac.abort(); io?.disconnect(); ro?.disconnect(); cancelAnimationFrame(raf); }, theme: later, spec: () => pay,
      shot: async (fmt, w, hh, x, ratio = 1) => { await get(); return image(pay, x.p, fmt, w, hh, ratio, x); }, png: async (p, w, hh, ratio) => { await get(); return image(pay, p, 'png', w, hh, ratio); },
      menu: [['download', 'PNG (as shown)', '', exp('', 'ch', 'png', 0, 0, 2)], ['download', 'PNG 4K (3840x2160)', '', exp('-4k', 'ch', 'png', 3840, 2160, 1)], ['download', 'SVG', '', exp('', 'ch', 'svg', 0, 0, 1)], ['download', 'PNG light, for print', '', exp('-print', 'chl', 'png', 1600, 900, 1)],
        ['copy', 'Copy image', '', async () => { try { await get(); await navigator.clipboard.write([new ClipboardItem({ 'image/png': await blobOf(await image(pay, 'ch', 'png', gd.clientWidth, gd.clientHeight, 2)) })]); toast('Image copied', 'ok'); } catch (e) { toast('Copy failed: ' + e.message); } }],
        ['copy', 'Copy data JSON', '', async () => { await get(); copyText(JSON.stringify(pay)); }]] };
  };
}
