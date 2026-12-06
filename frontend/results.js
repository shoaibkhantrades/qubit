// Qubit results viewer: cards, tabs, run history, virtual table, Plotly, ECharts (echarts.js), sandboxed HTML. Mountable: mount(container, deps).
// deps = { token, C (token reader), ic (icon), menu, toast, runsel?, colsBtn? }. Nothing here hard-codes a colour; all text via textContent.
import { resolve, MAP } from '/static/tokens.js';
import { echartsRenderer } from '/static/echarts.js';
import { d3Renderer } from '/static/d3charts.js';
import { chartDialog, toItem } from '/static/chartdlg.js';
import { api, getActive, getUi, hasUi } from '/static/projects.js';
const h = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const OPS = { contains: 'contains', '=': '=', '!=': '!=', '>': '>', '>=': '>=', '<': '<', '<=': '<=', between: 'between', isnull: 'is null' };
const TONE = { gain: 'var(--gain)', loss: 'var(--loss)', accent: 'var(--accent)', amber: 'var(--amber)', violet: 'var(--violet)' };
const RM = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const slug = (s) => String(s || 'qubit').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'qubit';
const nf = new Intl.NumberFormat(undefined, { maximumFractionDigits: 4, signDisplay: 'negative' }), ni = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0, signDisplay: 'negative' }); // signDisplay:'negative' => -0 and -0.00001 never print a minus
const isTime = (d) => /^(Date|Datetime|Time)/.test(d);
const csvCell = (s) => (/[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s);
const TA = { i1: Int8Array, u1: Uint8Array, i2: Int16Array, u2: Uint16Array, i4: Int32Array, u4: Uint32Array, f4: Float32Array, f8: Float64Array };
const arr = (a) => { if (a && a.bdata) { const bin = atob(a.bdata), u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); return Array.from(new TA[a.dtype](u.buffer)); } return Array.isArray(a) ? a : null; }; // Plotly typed arrays -> plain
const kfmt = (n) => (n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1e3 ? Math.round(n / 1e3) + 'k' : String(n));
const opsFor = (d) => (isNum(d) ? ['=', '!=', '>', '>=', '<', '<=', 'between', 'isnull'] : isTime(d) ? ['=', '>', '>=', '<', '<=', 'between', 'contains', 'isnull'] : d === 'Boolean' ? ['=', '!=', 'isnull'] : ['contains', '=', '!=', 'isnull']);
function mkfmt(c, spec) { // qb.table(formats={col: {decimals, percent, thousands, prefix, suffix, datetime}}) -> fn(value) | null
  if (!spec) return null;
  if (isTime(c.dtype)) { if (!spec.datetime) return null; const f = String(spec.datetime); return (v) => { const m = /^(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d):(\d\d)(?::(\d\d))?)?/.exec(String(v)); if (!m) return String(v); const t = { Y: m[1], m: m[2], d: m[3], H: m[4] || '00', M: m[5] || '00', S: m[6] || '00' }; return f.replace(/%([YmdHMS])/g, (_, k) => t[k]); }; }
  if (!isNum(c.dtype)) return null;
  const pct = spec.percent != null, d = pct ? spec.percent : spec.decimals, o = { signDisplay: 'negative', useGrouping: spec.thousands !== false };
  if (d != null) o.minimumFractionDigits = o.maximumFractionDigits = Math.min(10, Math.max(0, d | 0)); else o.maximumFractionDigits = 4;
  const n = new Intl.NumberFormat(undefined, o), pre = String(spec.prefix || ''), suf = String(spec.suffix || '');
  return (v) => pre + n.format(pct ? v * 100 : v) + (pct ? '%' : '') + suf;
}
const parseSort = (s, cols) => (s == null ? [] : [].concat(s)).map((e) => (Array.isArray(e) ? { col: String(e[0]), desc: !!e[1] } : { col: String(e).replace(/^-/, ''), desc: String(e).startsWith('-') })).filter((e) => cols.some((c) => c.name === e.col));
const PK = 'qubit.cardprefs'; let prefs = {}; try { prefs = JSON.parse(localStorage.getItem(PK) || '{}'); } catch { /* storage blocked */ }
const savePrefs = () => { try { const k = Object.keys(prefs); k.slice(0, Math.max(0, k.length - 200)).forEach((x) => delete prefs[x]); localStorage.setItem(PK, JSON.stringify(prefs)); } catch { /* ignore */ } };
const isNum = (d) => /^(Int|UInt|Float|Decimal)/.test(d), isFloat = (d) => /^(Float|Decimal)/.test(d);

export function mount(container, deps) {
  const { token, C, ic, menu, toast } = deps;
  const empty = [...container.childNodes];
  const rv = h('div', { className: 'rv' }), tabbar = h('div', { className: 'rtabs', role: 'tablist', hidden: true, ariaLabel: 'Output tabs' }), stack = h('div', { className: 'rstack' });
  rv.append(tabbar, stack);
  let cards = [], tab = null, cols = 1, viewRun = null, liveRun = null, runPath = '', drag = null;
  let viewPid = getActive(), sw = 0, rScroll = null; // viewPid: the project whose runs the panel shows; sw: switch token (bumped on every project switch, stale responses are dropped)
  const stale = (pid, my) => pid !== viewPid || my !== sw;
  const live = h('div', { className: 'sr', ariaLive: 'polite', role: 'status' }); rv.append(live); const links = new Map();
  const GET = (path, signal, method, pid = viewPid) => api(path, { method, signal, headers: { 'X-Qubit-Token': token } }, pid).then((r) => { if (!r.ok) return r.json().catch(() => ({})).then((j) => { throw new Error(j.detail || j.error || r.statusText); }); return r; });
  const J = (path, signal, pid) => GET(path, signal, undefined, pid).then((r) => r.json());
  const save = (blob, name) => { const a = h('a', { href: URL.createObjectURL(blob), download: name }); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1e4); };
  let localN = 0; // local-only cards (table -> chart, summary): never script items, not saved with the run
  const POSTJ = (path, body, pid = viewPid) => api(path, { method: 'POST', headers: { 'X-Qubit-Token': token, 'Content-Type': 'application/json' }, body: JSON.stringify(body) }, pid).then((r) => r.json().catch(() => ({})).then((j) => { if (!r.ok) throw new Error(typeof j.detail === 'string' ? j.detail : j.error || 'Request failed'); return j; }));
  const copyText = (t) => navigator.clipboard.writeText(t).then(() => toast('Copied', 'ok'), () => toast('Clipboard blocked by the browser'));

  // ---- plot ----
  const palette = (p) => { const g = (n) => C(`${p}-${n}`); return { bg: g('bg'), grid: g('grid'), text: g('text'), up: g('up'), down: g('down'), way: [g('fast'), g('slow'), g('sup'), g('cb1'), g('cb2'), g('up'), g('down')] }; };
  function template(p, narrow) {
    const c = palette(p), ax = { gridcolor: c.grid, zerolinecolor: c.grid, linecolor: c.grid, tickcolor: c.grid, automargin: true }, nx = narrow ? { tickangle: -45, tickfont: { size: 10 } } : {}; // narrow card: fixed 45deg, never auto-vertical
    return { layout: { paper_bgcolor: c.bg, plot_bgcolor: c.bg, font: { color: c.text, family: C('ui'), size: 12 }, colorway: c.way, xaxis: { ...ax, ...nx }, yaxis: { ...ax, ...(narrow ? { tickfont: { size: 10 } } : {}) },
      title: { font: { family: C('head'), color: c.text } }, legend: { bgcolor: 'rgba(0,0,0,0)' }, hoverlabel: { font: { family: C('mono') } },
      colorscale: { sequential: [[0, c.bg], [1, c.way[0]]], diverging: [[0, c.down], [0.5, c.grid], [1, c.up]] } },
      data: { candlestick: [{ increasing: { line: { color: c.up } }, decreasing: { line: { color: c.down } } }], ohlc: [{ increasing: { line: { color: c.up } }, decreasing: { line: { color: c.down } } }] } };
  }
  const figure = (spec, p, size, narrow) => { // the ONE place a spec becomes a Plotly figure (card, theme toggle, PNG/4K/SVG/clipboard, report, pop-out): "@token" colours are resolved here, on a clone
    const f = { data: structuredClone(spec.data || []), layout: structuredClone(spec.layout || {}) }; resolve(f, (n) => C(MAP[p][n]));
    const out = { data: f.data, layout: { margin: { l: narrow ? 44 : 56, r: narrow ? 12 : 24, t: 40, b: 44 }, ...f.layout, template: template(p, narrow), ...(size ? { width: size[0], height: size[1], autosize: false } : { autosize: true }) } };
    return out;
  };
  async function toImage(spec, p, fmt, w, hgt) { // renders offscreen so export size/palette do not depend on the card
    const d = h('div', { style: `position:fixed;left:-99999px;top:0;width:${w}px;height:${hgt}px` }); document.body.append(d);
    try { const f = figure(spec, p, [w, hgt], false); await Plotly.newPlot(d, f.data, f.layout, { staticPlot: true }); return await Plotly.toImage(d, { format: fmt, width: w, height: hgt }); } finally { Plotly.purge(d); d.remove(); }
  }
  const dataURLBlob = (u) => fetch(u).then((r) => r.blob());

  // ---- renderers: (item, body, card) => { menu?, destroy?, theme? } ----
  const R = {
    text(it, body) { body.append(h('pre', { className: 'rtext', textContent: it.text })); return { menu: [['copy', 'Copy text', '', () => copyText(it.text)]] }; },
    metrics(it, body) {
      const g = h('div', { className: 'mgrid' });
      for (const m of it.metrics) {
        const v = typeof m.value === 'number' ? nf.format(m.value) : String(m.value ?? ''), d = typeof m.delta === 'number' && m.delta === 0 ? 0 : m.delta;
        const dc = typeof d === 'number' ? (d > 0 ? 'var(--gain)' : d < 0 ? 'var(--loss)' : '') : '';
        const c = h('div', { className: 'metric' }, h('small', { textContent: m.label }), h('b', { textContent: v }));
        if (TONE[m.color]) c.querySelector('b').style.color = TONE[m.color];
        if (d != null) { const e = h('span', { textContent: typeof d === 'number' ? (d > 0 ? '+' : '') + nf.format(d) : String(d) }); if (dc) e.style.color = dc; c.append(e); }
        g.append(c);
      }
      if (typeof it.opts?.progress === 'number') body.prepend(h('div', { className: 'pbar', role: 'progressbar', ariaLabel: it.title || 'Progress', ariaValueMin: '0', ariaValueMax: '100', ariaValueNow: String(Math.round(it.opts.progress * 100)) }, h('i', { style: `width:${Math.min(100, Math.max(0, it.opts.progress * 100))}%` })));
      body.append(g); return { menu: [['copy', 'Copy as JSON', '', () => copyText(JSON.stringify(Object.fromEntries(it.metrics.map((m) => [m.label, m.value])), null, 2))]] };
    },
    image(it, body, card) {
      const img = h('img', { alt: it.title || 'image', className: 'rimg' }); body.append(img); let url;
      GET(`${card.base}/item/${it.n}/data`).then((r) => r.blob()).then((b) => { url = URL.createObjectURL(b); img.src = url; }).catch((e) => body.append(h('p', { className: 'rerr', textContent: e.message })));
      return { destroy: () => url && URL.revokeObjectURL(url), menu: [['download', 'Download', '', async () => save(await (await GET(`${card.base}/item/${it.n}/data`)).blob(), `${slug(it.title)}.${it.file.split('.').pop()}`)]] };
    },
    html(it, body, card) {
      const f = h('iframe', { className: 'rhtml', title: it.title || 'HTML output' }); f.setAttribute('sandbox', 'allow-scripts'); // opaque origin: cannot read the token or call the API
      body.append(f); GET(`${card.base}/item/${it.n}/data`).then((r) => r.text()).then((t) => { f.srcdoc = t; }).catch((e) => body.append(h('p', { className: 'rerr', textContent: e.message })));
      return {};
    },
    plot(it, body, card) {
      if (!window.Plotly) { body.append(h('p', { className: 'rerr', textContent: 'Plotly is missing. Run: uv run qubit assets' })); return {}; }
      const gd = h('div', { className: 'rplot', tabIndex: 0, role: 'img', ariaLabel: `${it.title || 'Plot'}. Press M for the menu, R reset, L log axis, S range slider.` }); body.append(gd);
      const ac = new AbortController(), view = { log: false, slider: false }; let spec, ro, io, narrow = false, key = null;
      const isTS = () => spec?.layout?.xaxis?.type === 'date' || spec?.data?.some((t) => typeof t.x?.[0] === 'string' && /^\d{4}-\d\d-\d\d/.test(t.x[0]));
      const draw = () => {
        narrow = gd.clientWidth < 560; const f = figure(spec, 'ch', null, narrow);
        if (view.log) f.layout.yaxis = { ...f.layout.yaxis, type: 'log' };
        if (view.slider) f.layout.xaxis = { ...f.layout.xaxis, rangeslider: { visible: true } };
        return Plotly.react(gd, f.data, f.layout, { responsive: false, displaylogo: false, displayModeBar: 'hover', scrollZoom: true });
      };
      const peers = () => [...(links.get(key) || [])].filter((g) => g !== gd);
      const linkUp = () => { // opt-in qb.plot(..., link="group"): crosshair follows across plots of the same tab + group
        if (!it.opts?.link) return; key = `${it.tab || ''}|${it.opts.link}`; (links.get(key) || links.set(key, new Set()).get(key)).add(gd);
        let busy = false; const ms = (x) => (typeof x === 'string' ? Date.parse(x.replace(' ', 'T') + 'Z') : x);
        gd.on('plotly_hover', (e) => { if (busy) return; const x = e.points?.[0]?.x; if (x == null) return; busy = true; try { peers().forEach((g) => Plotly.Fx.hover(g, { xval: ms(x) })); } catch { /* peer not ready */ } finally { busy = false; } });
        gd.on('plotly_unhover', () => { if (!busy) peers().forEach((g) => { try { Plotly.Fx.unhover(g); } catch { /* ignore */ } }); });
      };
      const lodKeys = Object.keys(it.opts?.lod || {}).map(Number); let lodTimer = 0, lodCtl = null, lodOn = false, badge = null; // zoom LOD: opts.lod = traces whose full data lives on the server
      const tms = (v) => (typeof v === 'string' ? Date.parse(v.replace(' ', 'T') + 'Z') : +v);
      const lodRestore = () => { lodCtl?.abort(); if (!lodOn) return; lodOn = false; Plotly.restyle(gd, { x: lodKeys.map((k) => spec.data[k].x), y: lodKeys.map((k) => spec.data[k].y) }, lodKeys); if (badge) badge.textContent = `LTTB ${kfmt(it.opts.downsampled[0])}>${kfmt(it.opts.downsampled[1])}`; };
      const lodNow = async () => { // visible x-range -> server re-samples that range from the full-resolution trace (LTTB), only those traces are restyled
        const xa = gd._fullLayout?.xaxis; if (!lodKeys.length || !spec || !xa) return; if (xa.autorange || !xa.range) return lodRestore();
        const [a, b] = xa.range.map(tms); if (!(a < b)) return; lodCtl?.abort(); const ctl = lodCtl = new AbortController(), pts = Math.min(20000, Math.max(2000, gd.clientWidth * 4));
        try { const rs = await Promise.all(lodKeys.map((k) => J(`${card.base}/item/${it.n}/lod?trace=${k}&x0=${a}&x1=${b}&points=${pts}`, ctl.signal))); if (ctl.signal.aborted) return;
          lodOn = true; Plotly.restyle(gd, { x: rs.map((r) => r.x), y: rs.map((r) => r.y) }, lodKeys); if (badge) badge.textContent = `LOD ${kfmt(rs.reduce((n, r) => n + r.x.length, 0))}/${kfmt(rs.reduce((n, r) => n + r.n, 0))}`;
        } catch (e) { if (e.name !== 'AbortError') toast('Zoom detail failed: ' + e.message); }
      };
      const lodUp = () => { if (lodKeys.length) gd.on('plotly_relayout', () => { clearTimeout(lodTimer); lodTimer = setTimeout(lodNow, 250); }); };
      const boot = () => (it.spec ? Promise.resolve(it.spec) : J(`${card.base}/item/${it.n}/data`, ac.signal)).then((sp) => { spec = sp; return draw(); }).then(() => {
        ro = new ResizeObserver(() => { if (!gd.clientWidth) return; if ((gd.clientWidth < 560) !== narrow) draw(); else Plotly.Plots.resize(gd); }); ro.observe(gd); tools.sl.disabled = !isTS(); linkUp(); lodUp();
      }).catch((e) => { if (e.name !== 'AbortError') body.append(h('p', { className: 'rerr', textContent: e.message })); });
      if ('IntersectionObserver' in window) { io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) { io.disconnect(); boot(); } }); io.observe(body); } else boot(); // lazy: hidden tabs / off-screen cards cost nothing until seen
      const tb = (icon, label, fn) => h('button', { className: 'ib', ariaLabel: label, title: label, ariaPressed: 'false', onclick: fn }, ic(icon));
      const reset = () => spec && Plotly.relayout(gd, { 'xaxis.autorange': true, 'yaxis.autorange': true });
      const tools = { rs: tb('refresh', 'Reset zoom (R)', reset), lg: tb('log', 'Log Y axis (L)', () => togg('log')), sl: tb('slider', 'Range slider, time series only (S)', () => togg('slider')) };
      tools.sl.disabled = true;
      function togg(k) { if (!spec) return; view[k] = !view[k]; (k === 'log' ? tools.lg : tools.sl).ariaPressed = String(view[k]);
        Plotly.relayout(gd, k === 'log' ? { 'yaxis.type': view.log ? 'log' : (spec.layout?.yaxis?.type === 'log' ? 'linear' : spec.layout?.yaxis?.type ?? '-'), 'yaxis.autorange': true } : { 'xaxis.rangeslider.visible': view.slider }); }
      gd.onkeydown = (e) => { const k = e.key.toLowerCase(); if (e.ctrlKey || e.metaKey || e.altKey) return;
        if (k === 'r') reset(); else if (k === 'l') togg('log'); else if (k === 's' && !tools.sl.disabled) togg('slider'); else if (k === 'm' || k === 'contextmenu' || (e.shiftKey && k === 'f10')) { e.preventDefault(); const r = gd.getBoundingClientRect(); card.openMenu(r.left + 24, r.top + 24); } };
      const exp = (name, p, fmt, w, hh, ext) => async () => { try { const u = await toImage(spec, p, fmt, w || gd.clientWidth, hh || gd.clientHeight); save(await dataURLBlob(u), `${slug(it.title)}${name}.${ext || fmt}`); } catch (e) { toast('Export failed: ' + e.message); } };
      const traceCsv = (t, i) => () => { const y = arr(t.y), x = arr(t.x) || (y && y.map((_, k) => k)); if (!y) return toast('This trace has no y data'); save(new Blob([['x,y', ...y.map((v, k) => `${csvCell(String(x[k] ?? ''))},${v ?? ''}`)].join('\n')], { type: 'text/csv' }), `${slug(it.title)}-${slug(t.name || 'trace' + (i + 1))}.csv`); };
      return { tools: [...Object.values(tools), ...(it.opts?.downsampled ? [badge = h('small', { className: 'ck', textContent: `LTTB ${kfmt(it.opts.downsampled[0])}>${kfmt(it.opts.downsampled[1])}`, title: lodKeys.length ? 'Line downsampled with LTTB; zooming re-samples the visible range from the full data (LOD)' : 'Line downsampled with LTTB before display (x was not sorted, so zoom cannot add detail; use max_points=0)' })] : [])],
        destroy: () => { ac.abort(); lodCtl?.abort(); clearTimeout(lodTimer); io?.disconnect(); ro?.disconnect(); links.get(key)?.delete(gd); window.Plotly && Plotly.purge(gd); }, theme: () => spec && draw().then(() => { lodOn = false; lodNow(); }), spec: () => spec,
        get menu() { return [['download', 'PNG (as shown)', '', exp('', 'ch', 'png')], ['download', 'PNG 4K (3840x2160)', '', exp('-4k', 'ch', 'png', 3840, 2160)], ['download', 'SVG', '', exp('', 'ch', 'svg')],
          ['download', 'PNG light, for print', '', exp('-print', 'chl', 'png', 1600, 900)],
          ['copy', 'Copy image', '', async () => { try { const u = await toImage(spec, 'ch', 'png', gd.clientWidth, gd.clientHeight); await navigator.clipboard.write([new ClipboardItem({ 'image/png': await dataURLBlob(u) })]); toast('Image copied', 'ok'); } catch (e) { toast('Copy failed: ' + e.message); } }],
          ...(spec?.data || []).slice(0, 8).filter((t) => t.y != null).map((t, i) => ['download', `Trace CSV: ${String(t.name || 'trace ' + (i + 1)).slice(0, 24)}`, '', traceCsv(t, i)])]; } };
    },
    table(it, body, card) { return table(it, body, card); },
  };
  R.echarts = echartsRenderer({ h, ic, C, palette, J, save, slug, toast, copyText }); // kind "echarts": frontend/echarts.js (lazy-loads the vendored ECharts on the first card)
  R.d3 = d3Renderer({ h, ic, C, palette, J, save, slug, toast, copyText }); // kind "d3": frontend/d3charts.js (fixed named recipes; lazy-loads the vendored d3 on the first card)
  // chart dialog (chartdlg.js): its live preview reuses the card renderers on a detached card, so preview == what the card will show
  const cdenv = { h, ic, J, toast, render: (host, it) => { try { return R[it.kind](it, host, { it, base: `/api/run/${viewRun}`, body: host, key: 'preview', openMenu() {} }) || {}; } catch (e) { host.append(h('p', { className: 'rerr', textContent: e.message })); return {}; } } };

  // ---- table: virtual grid, every page/sort/filter is a server request (polars scan_parquet) ----
  function table(it, body, card) {
    const RH = 24, PS = 200, OB = 6, url = `${card.base}/item/${it.n}`;
    const T = { cols: it.columns, total: it.rows, sort: [], filters: [], q: '', hidden: new Set(), w: new Map(it.columns.map((c) => [c.name, isNum(c.dtype) ? 110 : 160])), pages: new Map(), busy: new Set(), ver: 0, cur: { r: 0, c: 0 }, anchor: 0, neg: new Set(), ctl: new AbortController(), range: new Map(), frz: !!it.opts?.freeze, hc: 0 };
    T.sort = parseSort(it.opts?.sort, it.columns); const FM = new Map(it.columns.map((c) => [c.name, mkfmt(c, it.opts?.formats?.[c.name])])), CS = it.opts?.colors || {};
    const bar = h('div', { className: 'tbar' }), info = h('span', { className: 'tinfo', ariaLive: 'polite' });
    const search = h('input', { type: 'search', placeholder: 'Search all columns', ariaLabel: 'Search table', className: 'tsearch', spellcheck: false });
    const bcols = h('button', { className: 'ib', ariaLabel: 'Show or hide columns', title: 'Columns' }, ic('cols')), bcsv = h('button', { className: 'ib', ariaLabel: 'Export CSV', title: 'Export CSV (filter and sort applied)' }, ic('download'));
    const bfz = h('button', { className: 'ib', ariaLabel: 'Freeze first column', title: 'Freeze first column', ariaPressed: String(T.frz) }, ic('pin'));
    const bplot = h('button', { className: 'ib', ariaLabel: 'Plot from table', title: 'Plot: pick a chart type, columns and options (current filter + sort)' }, ic('chart')), bsum = h('button', { className: 'ib', ariaLabel: 'Summary (group by)', title: 'Summary: group by + aggregates' }, ic('sigma'));
    bar.append(search, info, bplot, bsum, bfz, bcols, bcsv); bfz.onclick = () => { T.frz = !T.frz; bfz.ariaPressed = String(T.frz); head(); draw(); };
    const sc = h('div', { className: 'tscroll', tabIndex: 0, role: 'grid', ariaLabel: it.title || 'Table' }), hd = h('div', { className: 'thead', role: 'row' }), sizer = h('div', { className: 'tsizer' }), rows = h('div', { className: 'trows' });
    sizer.append(rows); sc.append(hd, sizer); body.append(bar, sc);
    const vis = () => T.cols.map((c, i) => ({ ...c, i })).filter((c) => !T.hidden.has(c.name)), W = (c) => T.w.get(c.name);
    const qs = () => `sort=${encodeURIComponent(JSON.stringify(T.sort))}&filter=${encodeURIComponent(JSON.stringify(T.filters))}&q=${encodeURIComponent(T.q)}`;
    const fmt = (c, v) => v == null ? null : FM.get(c.name) ? FM.get(c.name)(v) : typeof v === 'number' ? (isFloat(c.dtype) ? nf.format(v) : ni.format(v)) : String(v);
    function head() {
      hd.replaceChildren(); let x = 0; const v = vis(); T.hc = Math.min(T.hc, v.length - 1);
      v.forEach((c, k) => {
        const s = T.sort.findIndex((e) => e.col === c.name), f = T.filters.some((e) => e.col === c.name);
        const cell = h('div', { className: 'th' + (isNum(c.dtype) ? ' num' : '') + (T.frz && k === 0 ? ' frz' : ''), role: 'columnheader', tabIndex: k === T.hc ? 0 : -1, style: `width:${W(c)}px` }); // one tab stop for the whole header row (arrows move)
        cell.setAttribute('aria-sort', s < 0 ? 'none' : T.sort[s].desc ? 'descending' : 'ascending');
        const lab = h('span', { className: 'tl', textContent: c.name, title: `${c.name} (${c.dtype})` });
        const ind = h('i', { className: 'tsort' + (s < 0 ? '' : T.sort[s].desc ? ' desc' : ' asc'), textContent: s >= 0 && T.sort.length > 1 ? s + 1 : '' });
        const fb = h('button', { className: 'tf' + (f ? ' on' : ''), tabIndex: -1, ariaLabel: `Filter and stats for ${c.name} (F)`, title: 'Filter / stats (F)' }, ic('filter'));
        const rz = h('span', { className: 'trz', role: 'separator', ariaLabel: `Resize ${c.name}` });
        lab.onclick = ind.onclick = (e) => sortBy(c.name, e.shiftKey);
        fb.onclick = (e) => { e.stopPropagation(); pop(c, cell); };
        cell.onfocus = () => { T.hc = k; hd.querySelectorAll('.th').forEach((t, i) => { t.tabIndex = i === k ? 0 : -1; }); };
        cell.onkeydown = (e) => { const ths = [...hd.children], d = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
          if (d && ths[k + d]) { e.preventDefault(); ths[k + d].focus(); } else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sortBy(c.name, e.shiftKey); } else if (e.key.toLowerCase() === 'f' || e.key === 'ContextMenu' || (e.altKey && e.key === 'ArrowDown')) { e.preventDefault(); pop(c, cell); } };
        rz.onpointerdown = (e) => { e.preventDefault(); e.stopPropagation(); rz.setPointerCapture(e.pointerId); const x0 = e.clientX, w0 = W(c); rz.onpointermove = (m) => { T.w.set(c.name, Math.max(50, w0 + m.clientX - x0)); cell.style.width = W(c) + 'px'; layout(); draw(); }; rz.onpointerup = () => { rz.onpointermove = null; }; };
        cell.append(lab, ind, fb, rz); hd.append(cell); x += W(c);
      });
      hd.style.width = x + 'px';
    }
    const layout = () => { const w = vis().reduce((a, c) => a + W(c), 0); sizer.style.width = w + 'px'; sizer.style.height = T.total * RH + 'px'; hd.style.width = w + 'px'; };
    function sortBy(col, multi) {
      const i = T.sort.findIndex((e) => e.col === col), cur = i < 0 ? null : T.sort[i];
      const nxt = !cur ? { col, desc: false } : !cur.desc ? { col, desc: true } : null;
      T.sort = multi ? (nxt ? (cur ? T.sort.map((e) => (e === cur ? nxt : e)) : [...T.sort, nxt]) : T.sort.filter((e) => e !== cur)) : (nxt ? [nxt] : []);
      reload();
    }
    async function page(p, ver) {
      if (T.pages.has(p) || T.busy.has(p)) return; T.busy.add(p);
      try {
        const r = await J(`${url}/rows?offset=${p * PS}&limit=${PS}&${qs()}`, T.ctl.signal);
        if (ver !== T.ver) return;
        T.pages.set(p, r.rows); if (T.total !== r.total) { T.total = r.total; layout(); }
        r.rows.forEach((row) => row.forEach((v, i) => { if (typeof v === 'number' && v < 0) T.neg.add(T.cols[i].name); })); draw(); info.textContent = `${ni.format(T.total)} of ${ni.format(it.rows)} rows`;
      } catch (e) { if (ver === T.ver && e.name !== 'AbortError') toast(e.message); } finally { T.busy.delete(p); }
    }
    function reload() { T.ctl.abort(); T.ctl = new AbortController(); T.ver++; T.pages.clear(); T.busy.clear(); sc.scrollTop = 0; head(); page(0, T.ver); draw(); }
    const rowAt = (r) => T.pages.get(Math.floor(r / PS))?.[r % PS];
    function draw() {
      const first = Math.max(0, Math.floor(sc.scrollTop / RH) - OB), last = Math.min(T.total - 1, Math.ceil((sc.scrollTop + sc.clientHeight) / RH) + OB), v = vis();
      for (let p = Math.floor(first / PS); p <= Math.floor(Math.max(last, 0) / PS); p++) page(p, T.ver);
      rows.style.transform = `translateY(${first * RH}px)`; const frag = document.createDocumentFragment();
      for (let r = first; r <= last; r++) {
        const d = rowAt(r), tr = h('div', { className: 'tr' + (r % 2 ? ' odd' : '') + (inSel(r) ? ' sel' : ''), role: 'row' });
        tr.setAttribute('aria-rowindex', r + 2); tr.dataset.r = r;
        v.forEach((c, k) => {
          const val = d ? d[c.i] : undefined, s = d ? fmt(c, val) : '', td = h('div', { className: 'td' + (isNum(c.dtype) ? ' num' : '') + (val == null && d ? ' nul' : '') + (r === T.cur.r && k === T.cur.c ? ' cur' : ''), role: 'gridcell', style: `width:${W(c)}px`, textContent: val == null && d ? 'null' : s });
          td.dataset.c = k; if (T.frz && k === 0) td.classList.add('frz'); if (T.q && d && val != null && s) { td.textContent = ''; hl(td, s); }
          if (CS[c.name] && typeof val === 'number') shade(c, val, td); else if (isFloat(c.dtype) && T.neg.has(c.name) && typeof val === 'number' && val !== 0) td.style.color = val > 0 ? 'var(--gain)' : 'var(--loss)';
          tr.append(td);
        });
        frag.append(tr);
      }
      rows.replaceChildren(frag);
    }
    const hl = (td, s) => { const q = T.q.toLowerCase(), i = s.toLowerCase().indexOf(q); if (i < 0) td.textContent = s; else td.append(s.slice(0, i), h('mark', { textContent: s.slice(i, i + q.length) }), s.slice(i + q.length)); };
    function shade(c, v, td) { // conditional formatting from --gain/--loss/--accent tokens: colors={"col": "diverging" | "bar"}
      const r = T.range.get(c.name); if (!r) { if (!T.range.has(c.name)) { T.range.set(c.name, null); J(`${url}/stats?col=${encodeURIComponent(c.name)}`, T.ctl.signal).then((s) => { T.range.set(c.name, { lo: +s.min || 0, hi: +s.max || 0 }); draw(); }).catch(() => {}); } return; }
      const m = Math.max(Math.abs(r.lo), Math.abs(r.hi)) || 1, tone = v < 0 ? 'var(--loss)' : 'var(--gain)';
      if (CS[c.name] === 'bar') { const w = r.lo >= 0 ? [0, (v - r.lo) / ((r.hi - r.lo) || 1) * 100] : v < 0 ? [50 - Math.abs(v) / m * 50, 50] : [50, 50 + v / m * 50], t = r.lo >= 0 ? 'var(--accent)' : tone; td.style.background = `linear-gradient(90deg,transparent ${w[0]}%,color-mix(in srgb,${t} 45%,transparent) ${w[0]}%,color-mix(in srgb,${t} 45%,transparent) ${w[1]}%,transparent ${w[1]}%)`; }
      else td.style.background = `color-mix(in srgb,${tone} ${Math.round(Math.abs(v) / m * 55)}%,transparent)`;
    }
    const inSel = (r) => r >= Math.min(T.anchor, T.cur.r) && r <= Math.max(T.anchor, T.cur.r) && T.anchor !== T.cur.r;
    const cellText = (r, k) => { const c = vis()[k], v = rowAt(r)?.[c.i]; return v == null ? '' : String(v); };
    const rowText = (r) => vis().map((_, k) => cellText(r, k)).join('\t');
    const selText = () => { const a = Math.min(T.anchor, T.cur.r), b = Math.max(T.anchor, T.cur.r); return a === b ? cellText(T.cur.r, T.cur.c) : Array.from({ length: b - a + 1 }, (_, i) => rowText(a + i)).join('\n'); };
    const asGrid = () => { const a = Math.min(T.anchor, T.cur.r), b = Math.max(T.anchor, T.cur.r), v = vis(); return [v.map((c) => c.name), Array.from({ length: b - a + 1 }, (_, i) => v.map((_, k) => cellText(a + i, k)))]; };
    const asFmt = (f) => { const [hh, bd] = asGrid(), all = [hh, ...bd], e = (x) => x.replace(/\|/g, '\\|').replace(/\n/g, ' ');
      return f === 'csv' ? all.map((r) => r.map(csvCell).join(',')).join('\n') : f === 'md' ? ['| ' + hh.map(e).join(' | ') + ' |', '| ' + hh.map(() => '---').join(' | ') + ' |', ...bd.map((r) => '| ' + r.map(e).join(' | ') + ' |')].join('\n') : all.map((r) => r.join('\t')).join('\n'); };
    const copyAs = [['copy', 'Copy as TSV (with header)', '', () => copyText(asFmt('tsv'))], ['copy', 'Copy as CSV (with header)', '', () => copyText(asFmt('csv'))], ['copy', 'Copy as Markdown', '', () => copyText(asFmt('md'))]];
    const getParquet = async () => { try { save(await (await GET(`${url}/data`)).blob(), `${slug(it.title)}.parquet`); } catch (e) { toast('Download failed: ' + e.message); } };
    function move(r, k, ext) {
      T.cur = { r: Math.min(Math.max(r, 0), T.total - 1), c: Math.min(Math.max(k, 0), vis().length - 1) }; if (!ext) T.anchor = T.cur.r;
      const top = T.cur.r * RH; if (top < sc.scrollTop) sc.scrollTop = top; else if (top + RH > sc.scrollTop + sc.clientHeight - RH) sc.scrollTop = top + 2 * RH - sc.clientHeight; draw();
    }
    sc.onscroll = () => requestAnimationFrame(draw);
    sc.onclick = (e) => { const td = e.target.closest('.td'); if (!td) return; const r = +td.parentNode.dataset.r; move(r, +td.dataset.c, e.shiftKey); sc.focus(); };
    sc.onkeydown = (e) => {
      const pg = Math.floor(sc.clientHeight / RH) - 1, { r, c } = T.cur, k = { ArrowDown: [r + 1, c], ArrowUp: [r - 1, c], ArrowRight: [r, c + 1], ArrowLeft: [r, c - 1], PageDown: [r + pg, c], PageUp: [r - pg, c], Home: [e.ctrlKey ? 0 : r, 0], End: [e.ctrlKey ? T.total - 1 : r, 1e9] }[e.key];
      if (k) { e.preventDefault(); move(k[0], k[1], e.shiftKey && !/Right|Left|Home|End/.test(e.key)); } else if ((e.ctrlKey || e.metaKey) && e.key === 'c') { e.preventDefault(); copyText(selText()); }
    };
    sc.oncontextmenu = (e) => {
      const td = e.target.closest('.td'); if (!td) return; e.preventDefault(); const r = +td.parentNode.dataset.r, k = +td.dataset.c; if (!inSel(r)) move(r, k); const c = vis()[k], v = rowAt(r)?.[c.i];
      menu(e.clientX, e.clientY, [['copy', 'Copy cell', '', () => copyText(cellText(r, k))], ['copy', 'Copy row', '', () => copyText(rowText(r))], ['copy', 'Copy selection', 'Mod+C', () => copyText(selText())], ...copyAs, null,
        ['filter', 'Filter to this value', '', () => { T.filters = [...T.filters.filter((f) => f.col !== c.name), v == null ? { col: c.name, op: 'isnull', value: null } : { col: c.name, op: '=', value: isNum(c.dtype) ? v : String(v) }]; reload(); }],
        ['x', 'Hide column', '', () => { T.hidden.add(c.name); head(); layout(); draw(); }]]);
    };
    let st; search.oninput = () => { clearTimeout(st); st = setTimeout(() => { T.q = search.value.trim(); reload(); }, 250); };
    bcols.onclick = () => { const r = bcols.getBoundingClientRect(); menu(r.left, r.bottom + 2, T.cols.map((c) => [T.hidden.has(c.name) ? 'x' : 'check', c.name, '', () => { T.hidden.has(c.name) ? T.hidden.delete(c.name) : T.hidden.add(c.name); head(); layout(); draw(); }])); };
    bcsv.onclick = async () => { try { save(await (await GET(`${url}/csv?${qs()}`)).blob(), `${slug(it.title)}.csv`); } catch (e) { toast('CSV export failed: ' + e.message); } };
    // ---- analysis (Phase 2.6): Plot / Summary are structured server requests over the CURRENT filter + sort view; results open as local cards ----
    const panel = (title, kids, run) => {
      body.querySelector('.tpop')?.remove(); const done = () => { p.remove(); sc.focus(); };
      const p = h('div', { className: 'tpop wide', role: 'dialog', ariaLabel: title }, h('b', { textContent: title }), ...kids, h('div', { className: 'btns' }, h('button', { className: 'btn', textContent: 'Cancel', onclick: done }), h('button', { className: 'btn', textContent: 'Run', onclick: async () => { try { await run(); done(); } catch (e) { toast(e.message); } } })));
      p.onkeydown = (e) => { if (e.key === 'Escape') done(); }; body.append(p); p.style.left = '8px'; p.querySelector('select,input')?.focus();
    };
    const sel = (label, cols, none) => { const s = h('select', { ariaLabel: label }); if (none) s.append(h('option', { value: '', textContent: none })); cols.forEach((c) => s.append(h('option', { value: c.name, textContent: c.name }))); return s; };
    const local = (o) => add({ ...o, id: `local:${++localN}`, n: o.n ?? -1e6 - localN, tab: it.tab, opts: { local: true, ...o.opts } });
    bplot.onclick = () => { // chart dialog over the CURRENT filter + sort view; the result is a local card that remembers its source, so it can be edited again
      const src = { url, qs: qs() };
      chartDialog(cdenv, { title: 'Plot from table', ok: 'Add as card', url, qs, cols: T.cols, onApply: (res, req) => local({ ...toItem(res, { height: 360, chart: req, src }) }) });
    };
    bsum.onclick = () => {
      const gb = new Set(), chips = h('div', { className: 'tchips' }), aggs = h('div', { className: 'tgrid' });
      T.cols.forEach((c) => { const cb = h('input', { type: 'checkbox', ariaLabel: `Group by ${c.name}`, onchange: () => (cb.checked ? gb.add(c.name) : gb.delete(c.name)) }); chips.append(h('label', { className: 'tchip' }, cb, c.name)); });
      const addAgg = (col = '*', fn = 'count') => { const c = sel('Aggregate column', T.cols), f = h('select', { ariaLabel: 'Aggregate function' }, ...['count', 'sum', 'mean', 'min', 'max', 'median', 'std'].map((k) => h('option', { value: k, textContent: k }))); c.prepend(h('option', { value: '*', textContent: '* (rows)' })); c.value = col; f.value = fn;
        const r = h('div', { className: 'tagg' }, f, c, h('button', { className: 'ib', ariaLabel: 'Remove aggregate', title: 'Remove', onclick: () => r.remove() }, ic('x'))); r.f = f; r.c = c; aggs.append(r); };
      addAgg(); const more = h('button', { className: 'btn', textContent: 'Add aggregate', onclick: () => addAgg(T.cols.find((c) => isNum(c.dtype))?.name || '*', 'mean') });
      panel('Summary', [h('small', { textContent: 'Group by (none = whole table)' }), chips, h('small', { textContent: 'Aggregates' }), aggs, more], async () => {
        const list = [...aggs.children].map((r) => ({ col: r.c.value, fn: r.f.value })), r = await POSTJ(`${url}/summary`, { group_by: [...gb], aggs: list, filter: T.filters, q: T.q });
        local({ kind: 'table', n: r.n, file: r.file, rows: r.rows, columns: r.columns, title: `Summary${gb.size ? ': ' + [...gb].join(', ') : ''}`, opts: {} }); if (r.truncated) toast('Summary truncated to the first rows', 'info');
      });
    };
    function pop(c, anchor) { // filter + stats popover
      body.querySelector('.tpop')?.remove(); const cur = T.filters.find((f) => f.col === c.name);
      const op = h('select', { ariaLabel: 'Filter operator' }), v1 = h('input', { ariaLabel: 'Filter value', spellcheck: false }), v2 = h('input', { ariaLabel: 'Upper value', spellcheck: false }), stat = h('div', { className: 'tstat', textContent: 'Loading stats...' });
      for (const k of opsFor(c.dtype)) op.append(h('option', { value: k, textContent: OPS[k] }));
      v1.placeholder = v2.placeholder = isNum(c.dtype) ? 'number' : isTime(c.dtype) ? 'YYYY-MM-DD[ HH:MM]' : 'text'; if (isNum(c.dtype)) v1.inputMode = v2.inputMode = 'decimal';
      if (cur) { op.value = cur.op; if (cur.op === 'between') [v1.value, v2.value] = cur.value; else v1.value = cur.value ?? ''; }
      const sync = () => { v2.hidden = op.value !== 'between'; v1.hidden = op.value === 'isnull'; }; op.onchange = sync; sync();
      const apply = () => { const o = op.value, n = isNum(c.dtype), cast = (x) => (n && x !== '' && !isNaN(+x) ? +x : x); T.filters = T.filters.filter((f) => f.col !== c.name); if (o === 'isnull') T.filters.push({ col: c.name, op: o, value: null }); else if (v1.value !== '') T.filters.push({ col: c.name, op: o, value: o === 'between' ? [cast(v1.value), cast(v2.value)] : cast(v1.value) }); p.remove(); reload(); };
      const spark = h('div', { className: 'spark' }), p = h('div', { className: 'tpop', role: 'dialog', ariaLabel: `Filter ${c.name}` }, h('b', { textContent: c.name }), stat, spark, op, v1, v2,
        h('div', { className: 'btns' }, h('button', { className: 'btn', textContent: 'Clear', onclick: () => { T.filters = T.filters.filter((f) => f.col !== c.name); p.remove(); reload(); } }), h('button', { className: 'btn', textContent: 'Hide', onclick: () => { T.hidden.add(c.name); p.remove(); head(); layout(); draw(); } }), h('button', { className: 'btn', textContent: 'Apply', onclick: apply })));
      p.onkeydown = (e) => { if (e.key === 'Enter') apply(); if (e.key === 'Escape') { p.remove(); sc.focus(); } };
      body.append(p); p.style.left = Math.max(0, Math.min(anchor.getBoundingClientRect().left - body.getBoundingClientRect().left, body.clientWidth - 232)) + 'px'; v1.focus();
      J(`${url}/stats?col=${encodeURIComponent(c.name)}&filter=${encodeURIComponent(JSON.stringify(T.filters.filter((f) => f.col !== c.name)))}&q=${encodeURIComponent(T.q)}`)        .then((s) => { // hist = 24 equal-width bins (numeric), top = most frequent values (text); drawn with DOM nodes only
        if (s.hist) { const mx = Math.max(...s.hist, 1); spark.setAttribute('role', 'img'); spark.setAttribute('aria-label', 'Value distribution'); spark.replaceChildren(...s.hist.map((v) => h('i', { style: `height:${Math.max(v ? 6 : 1, v / mx * 100)}%`, title: String(v) }))); }
        else if (s.top) { spark.className = 'tstat'; spark.replaceChildren(...s.top.map(([v, k]) => h('span', {}, h('small', { textContent: v ?? 'null' }), h('code', { textContent: ni.format(k) })))); }
        stat.replaceChildren(...Object.entries(s).filter(([k, x]) => x != null && k !== 'hist' && k !== 'top').map(([k, x]) => h('span', {}, h('small', { textContent: k }), h('code', { textContent: typeof x === 'number' ? nf.format(x) : String(x) })))); }).catch((e) => { stat.textContent = e.message; });
    }
    new ResizeObserver(draw).observe(sc); head(); layout(); page(0, T.ver); info.textContent = `${ni.format(it.rows)} rows`;
    return { destroy: () => T.ctl.abort(), menu: [['download', 'Export CSV (filter + sort)', '', () => bcsv.click()], ['download', 'Download Parquet (original)', '', getParquet], ['copy', 'Copy selection', 'Mod+C', () => copyText(selText())], ...copyAs] };
  }

  // ---- cards, tabs, run state ----
  const tabOf = (it) => it.tab || 'Main', pkey = (it) => `${runPath}|${it.id ?? it.title ?? it.kind + it.n}`;
  const pref = (c, k, v) => { prefs[c.key] = { ...prefs[c.key], [k]: v }; savePrefs(); };
  function card(it) {
    const body = h('div', { className: 'cb' }), c = { it, base: `/api/run/${viewRun}`, body, key: it._key || pkey(it) }, pf = prefs[c.key] || {};
    c.label = pf.title || it.title || '';
    const ib = (icon, label, extra) => h('button', { className: 'ib', ariaLabel: label, title: label, ...extra }, ic(icon));
    const pin = ib('pin', 'Pin card (shown on every tab)', { ariaPressed: 'false' }), exp = ib('expand', 'Fullscreen card', { ariaPressed: 'false' }), col = ib('collapse', 'Collapse', { ariaExpanded: 'true' }), mn = ib('dots', 'Card menu');
    const ttl = h('span', { className: 'ct', textContent: c.label, tabIndex: 0, title: 'Alt+Up/Down moves the card, F2 renames' });
    const head = h('header', { className: 'ch', draggable: true }, ttl, h('small', { className: 'ck', textContent: it.kind }));
    const rz = h('div', { className: 'crz', role: 'separator', ariaOrientation: 'horizontal', ariaLabel: 'Resize card height (drag, or Up/Down keys)', tabIndex: 0 });
    c.el = h('section', { className: 'card k-' + it.kind + (it.opts?.error ? ' err' : '') + (['2', 'full'].includes(String(it.opts?.span)) ? ' span' : ''), ariaLabel: c.label || it.kind }, head, body, rz); // opts.span=2|"full": full width in 2-column mode
    const setH = (px) => c.el.style.setProperty('--h', Math.min(2000, Math.max(120, px | 0)) + 'px');
    if (it.opts?.height) setH(+it.opts.height); if (pf.h) setH(pf.h);
    rz.onpointerdown = (e) => { e.preventDefault(); rz.setPointerCapture(e.pointerId); const y0 = e.clientY, h0 = body.offsetHeight; rz.onpointermove = (m) => setH(h0 + m.clientY - y0); rz.onpointerup = () => { rz.onpointermove = null; pref(c, 'h', body.offsetHeight); }; };
    rz.onkeydown = (e) => { const d = { ArrowUp: -24, ArrowDown: 24 }[e.key]; if (d) { e.preventDefault(); setH(body.offsetHeight + d); pref(c, 'h', body.offsetHeight); } };
    const setPin = (on) => { c.pin = on; c.el.classList.toggle('pinned', on); pin.ariaPressed = String(on); pin.title = pin.ariaLabel = on ? 'Unpin card' : 'Pin card (shown on every tab)'; };
    pin.onclick = () => { setPin(!c.pin); pref(c, 'pin', c.pin); if (c.pin) place(c, 0); render(); }; if (pf.pin) setPin(true);
    col.onclick = () => { const o = c.el.classList.toggle('collapsed'); col.ariaExpanded = String(!o); col.title = col.ariaLabel = o ? 'Expand' : 'Collapse'; };
    exp.onclick = () => { const f = c.el.classList.toggle('cfull'); exp.replaceChildren(ic(f ? 'shrink' : 'expand')); exp.ariaPressed = String(f); };
    function rename() {
      const inp = h('input', { className: 'ct rin', value: c.label, ariaLabel: 'Card title', spellcheck: false }); ttl.replaceWith(inp); inp.focus(); inp.select(); let done = false;
      const end = (ok) => { if (done) return; done = true; const v = inp.value.trim(); if (ok) { c.label = v || it.title || ''; pref(c, 'title', v && v !== it.title ? v : undefined); } ttl.textContent = c.label; c.el.ariaLabel = c.label || it.kind; inp.replaceWith(ttl); ttl.focus(); };
      inp.onkeydown = (e) => { e.stopPropagation(); if (e.key === 'Enter') end(true); if (e.key === 'Escape') end(false); }; inp.onblur = () => end(true);
    }
    ttl.ondblclick = rename;
    ttl.onkeydown = (e) => { if (e.key === 'F2') { e.preventDefault(); rename(); } else if (e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) { e.preventDefault(); place(c, cards.indexOf(c) + (e.key === 'ArrowUp' ? -1 : 1)); ttl.focus(); } };
    head.ondragstart = (e) => { if (e.target.closest('button,input')) return e.preventDefault(); drag = c; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', ''); }; head.ondragend = () => { drag = null; };
    const src = !['plot', 'echarts', 'd3'].includes(it.kind) || !it.opts?.chart ? null : it.opts.src || (it.n >= 0 && !it.opts.local ? { url: `${c.base}/item/${it.n}`, qs: '' } : null); // Edit chart: script plot made by qb.chart(editable=True) (src.parquet) or a local chart card
    if (src) c.edit = () => chartDialog(cdenv, { title: 'Edit chart', ok: 'Apply', url: src.url, qs: src.qs ? () => src.qs : null, init: it.opts.chart, onApply: (res, req) => { replace(c, { ...toItem(res, { height: it.opts.height, span: it.opts.span, chart: req, src }), id: it.id, n: it.n, tab: it.tab, _key: c.key }, it); toast('Chart updated. Card menu: Undo chart edit', 'ok'); } });
    c.undo = () => c.prev && replace(c, c.prev, null);
    c.api = {};
    try { c.api = R[it.kind]?.(it, body, c) || {}; } catch (e) { body.append(h('p', { className: 'rerr', textContent: `Cannot render ${it.kind}: ${e.message}` })); }
    head.append(...(c.edit ? [ib('pencil', 'Edit chart', { onclick: c.edit })] : []), ...(c.api.tools || []), pin, col, exp, mn);
    const items = () => [['pencil', 'Rename card', 'F2', rename], ...(c.edit ? [['pencil', 'Edit chart', '', c.edit]] : []), ...(c.prev ? [['undo', 'Undo chart edit', '', c.undo]] : []), ...(c.api.menu || []), ...(it.opts?.local ? [['trash', 'Remove card', '', () => drop(c)]] : []), null, ['copy', 'Copy item JSON', '', () => copyText(JSON.stringify(it, null, 2))]];
    c.openMenu = (x, y) => menu(x, y, items());
    mn.onclick = () => { const r = mn.getBoundingClientRect(); c.openMenu(r.right - 190, r.bottom + 2); };
    return c;
  }
  function replace(c, nit, prev) { // Edit chart / undo: rebuild the card in place (same slot, tab, pin, title and height prefs); `prev` = the single item Undo returns to
    const i = cards.indexOf(c); if (i < 0) return; const nc = card(nit); nc.prev = prev; c.api.destroy?.(); c.el.replaceWith(nc.el); if (c.el.classList.contains('collapsed')) nc.el.classList.add('collapsed');
    cards[i] = nc; render(); nc.el.querySelector('.ct')?.focus(); live.textContent = `${nc.label || nc.it.kind}: ${prev ? 'chart updated' : 'chart edit undone'}`;
  }
  function drop(c) { c.api.destroy?.(); cards = cards.filter((x) => x !== c); c.el.remove(); render(); }
  function place(c, i) { const at = Math.min(Math.max(i, 0), cards.length - 1); cards.splice(cards.indexOf(c), 1); cards.splice(at, 0, c); stack.replaceChildren(...cards.map((x) => x.el)); }
  stack.ondragover = (e) => { if (drag) e.preventDefault(); };
  stack.ondrop = (e) => { if (!drag) return; e.preventDefault(); const to = cards.find((x) => x.el === e.target.closest('.card')); if (to && to !== drag) place(drag, cards.indexOf(to)); drag = null; };
  function render() {
    const names = [...new Set(cards.map((c) => tabOf(c.it)))], multi = names.length > 1 || cards.some((c) => c.it.tab);
    if (!names.includes(tab)) tab = names[0] ?? null;
    tabbar.hidden = !multi; tabbar.replaceChildren(...(multi ? names.map((n) => { const b = h('button', { className: 'rtab', role: 'tab', textContent: n, ariaSelected: String(n === tab) }); b.onclick = () => { tab = n; render(); }; return b; }) : []));
    for (const c of cards) c.el.hidden = multi && !c.pin && tabOf(c.it) !== tab;
  }
  // items are queued and applied once per animation frame (<= ~12 ms of work per frame): a run that emits thousands of items, or a 10 Hz live card, never freezes the UI
  const q = new Map(); let qraf = 0;
  function put(it) {
    if (rv.parentNode !== container) container.replaceChildren(rv);
    let i = it.id != null ? cards.findIndex((c) => c.it.id === it.id) : -1; const nc = card(it);
    if (i < 0 && it.id == null) { const j = cards.findIndex((c) => c.it.id == null && c.it.n === it.n); if (j >= 0) i = j; } // same item twice (REST restore + live stream): replace, never duplicate
    if (i >= 0) { const old = cards[i], was = old.el.classList.contains('collapsed'); old.api.destroy?.(); old.el.replaceWith(nc.el); if (was) nc.el.classList.add('collapsed'); cards[i] = nc; return null; }
    cards.push(nc); stack.append(nc.el); return nc;
  }
  function flush() {
    qraf = 0; const t0 = performance.now(); let fresh = null;
    for (const [k, it] of q) { q.delete(k); fresh = put(it) || fresh; if (performance.now() - t0 > 12) break; }
    const last = fresh; if (last?.it.opts?.error) tab = tabOf(last.it);
    render(); if (last) { last.el.scrollIntoView({ block: 'nearest', behavior: 'auto' }); live.textContent = `${last.it.opts?.error ? 'Error: ' : 'New result: '}${last.label || last.it.kind}`; }
    if (q.size) qraf = requestAnimationFrame(flush);
    else if (rScroll != null) { const y = rScroll; rScroll = null; scrollEl().scrollTop = y; }
  }
  function add(it) {
    if (it.kind === 'clear') return clear();
    q.set(it.id != null ? 'id:' + it.id : 'n:' + it.n, it); qraf ||= requestAnimationFrame(flush);
  }
  function clear() { q.clear(); cancelAnimationFrame(qraf); qraf = 0; cards.forEach((c) => c.api.destroy?.()); cards = []; stack.replaceChildren(); tab = null; tabbar.hidden = true; container.replaceChildren(...empty); }
  const setCols = (n) => { cols = n; stack.style.setProperty('--cols', n); if (deps.colsBtn) deps.colsBtn.ariaPressed = String(n === 2); };
  if (deps.colsBtn) deps.colsBtn.onclick = () => setCols(cols === 1 ? 2 : 1);
  setCols(1);

  // ---- run history, restore, delete, export. Every call names its project (pid) and switch token (my): an answer that arrives after another switch is dropped ----
  const scrollEl = () => (stack.scrollHeight > stack.clientHeight + 1 ? stack : container);
  async function refreshRuns(pid = viewPid, my = sw) {
    const sel = deps.runsel; if (!sel) return [];
    try {
      const runs = await J('/api/runs', undefined, pid); if (hasUi(pid)) getUi(pid).out.runs = runs; if (stale(pid, my)) return runs;
      sel.hidden = !runs.length; sel.replaceChildren(...runs.map((m) => h('option', { value: m.id, textContent: `#${m.id} ${m.path.split('/').pop()} ${(m.started || '').slice(11, 16)}${m.code ? ' (failed)' : ''}` }))); if (viewRun) sel.value = viewRun; return runs;
    } catch { return []; /* history is optional */ }
  }
  async function load(id, pid = viewPid, my = sw) {
    const r = await J(`/api/run/${id}/items`, undefined, pid); if (stale(pid, my)) return false;
    viewRun = id; runPath = r.meta.path || ''; clear(); r.items.forEach(add); if (deps.runsel) deps.runsel.value = id; if (hasUi(pid)) getUi(pid).out.sel = id; return true;
  }
  async function restore(pid = viewPid) { // page reload / WebSocket reconnect: the newest run is rebuilt from the run store over REST (a background project is rebuilt when it is switched to)
    const my = sw; if (pid !== viewPid) return;
    const runs = await refreshRuns(pid, my); if (stale(pid, my)) return; if (runs.length) await load(runs[0].id, pid, my); else if (!viewRun) clear();
  }
  const DEL = (path, pid = viewPid) => GET(path, undefined, 'DELETE', pid).then((r) => r.json());
  async function afterDelete(pid = viewPid, my = sw) { const runs = await refreshRuns(pid, my); if (stale(pid, my)) return; if (!runs.some((m) => String(m.id) === String(viewRun))) { viewRun = null; runs.length ? await load(runs[0].id, pid, my) : clear(); } }
  const confirm = (o) => (deps.ask ? deps.ask(o) : Promise.resolve(true));
  async function delRun() { const pid = viewPid, my = sw, id = viewRun; if (!id || !(await confirm({ title: 'Delete run', msg: `Delete run #${id} and its results?`, ok: 'Delete', danger: true }))) return; try { await DEL(`/api/run/${id}`, pid); await afterDelete(pid, my); } catch (e) { toast(e.message); } }
  async function clearRuns() { const pid = viewPid, my = sw; if (!(await confirm({ title: 'Clear history', msg: 'Delete all runs (a running one is kept)?', ok: 'Clear', danger: true }))) return; try { await DEL('/api/runs', pid); await afterDelete(pid, my); } catch (e) { toast(e.message); } }
  async function exportReport() { // one standalone .html: data inlined as JSON (no network), Plotly inlined, light print palette (--chl-*)
    const pid = viewPid, run = viewRun, Jp = (p) => J(p, undefined, pid), Gp = (p) => GET(p, undefined, undefined, pid); // the run's own project, even if another project becomes active while the report is built
    try {
      const pal = palette('chl'), tpl = template('chl', false), data = [];
      for (const c of [...cards]) {
        const it = c.it, e = { kind: it.kind, title: c.label, tab: tabOf(it) };
        if (it.kind === 'text') e.text = it.text; else if (it.kind === 'metrics') e.metrics = it.metrics;
        else if (it.kind === 'plot') { const f = figure(it.spec || await Jp(`${c.base}/item/${it.n}/data`), 'chl'); e.fig = { data: f.data, layout: { ...f.layout, autosize: true, template: tpl } }; }
        else if (it.kind === 'table') { const r = await Jp(`${c.base}/item/${it.n}/rows?offset=0&limit=2000&sort=${encodeURIComponent(JSON.stringify(parseSort(it.opts?.sort, it.columns)))}&filter=[]&q=`); Object.assign(e, { cols: it.columns, rows: r.rows, total: it.rows, formats: it.opts?.formats || {} }); }
        else if (it.kind === 'echarts' || it.kind === 'd3') { try { e.img = await c.api.png('chl', 1280, 720, 2); } catch (x) { e.text = 'Chart not exported: ' + x.message; } } // static light-palette image: force layouts are not reproducible
        else if (it.kind === 'html') e.html = await (await Gp(`${c.base}/item/${it.n}/data`)).text();
        else if (it.kind === 'image') e.img = await new Promise((ok) => { const fr = new FileReader(); fr.onload = () => ok(fr.result); Gp(`${c.base}/item/${it.n}/data`).then((r) => r.blob()).then((b) => fr.readAsDataURL(b)); });
        data.push(e);
      }
      let lib = ''; if (window.Plotly && data.some((d) => d.fig)) { const pr = await fetch('/vendor/plotly.js-dist-min/plotly.min.js'); if (!pr.ok) throw new Error('Plotly not found (run: uv run qubit assets)'); const t = new Uint8Array(await pr.arrayBuffer()); for (let i = 0; i < t.length; i += 0x8000) lib += String.fromCharCode(...t.subarray(i, i + 0x8000)); lib = btoa(lib); }
      const esc = (o) => JSON.stringify(o).replace(/</g, '\\u003c').replace(/\u2028|\u2029/g, ' ');
      const js = `const D=JSON.parse(document.getElementById('d').textContent),$=(t,p,...k)=>{const e=Object.assign(document.createElement(t),p||{});e.append(...k);return e};const isNum=${isNum},isTime=${isTime},mkfmt=${mkfmt},nf=new Intl.NumberFormat(undefined,{maximumFractionDigits:4,signDisplay:'negative'});
const L=document.getElementById('l').textContent;if(L){const b=atob(L),u=new Uint8Array(b.length);for(let i=0;i<u.length;i++)u[i]=b.charCodeAt(i);const s=document.createElement('script');s.text=new TextDecoder().decode(u);document.head.append(s)}
const tabs=[...new Set(D.map(d=>d.tab))],nav=document.getElementById('n'),main=document.getElementById('m');let cur=tabs[0];
const secs=D.map(d=>{const s=$('section',{className:'c'},$('h2',{textContent:d.title||d.kind}));
if(d.text!=null)s.append($('pre',{textContent:d.text}));
if(d.metrics){const g=$('div',{className:'g'});for(const m of d.metrics)g.append($('div',{className:'m'},$('small',{textContent:m.label}),$('b',{textContent:typeof m.value==='number'?nf.format(m.value):String(m.value??'')})));s.append(g)}
if(d.cols){const t=$('table'),f=d.cols.map(c=>mkfmt(c,d.formats[c.name]));t.append($('tr',{},...d.cols.map(c=>$('th',{textContent:c.name}))));for(const r of d.rows)t.append($('tr',{},...r.map((v,i)=>$('td',{className:isNum(d.cols[i].dtype)?'n':'',textContent:v==null?'':f[i]?f[i](v):typeof v==='number'?nf.format(v):String(v)}))));s.append($('div',{className:'w'},t),$('small',{textContent:d.rows.length<d.total?'First '+d.rows.length+' of '+d.total+' rows':d.total+' rows'}))}
if(d.html){const i=$('iframe',{});i.setAttribute('sandbox','allow-scripts');i.srcdoc=d.html;s.append(i)}
if(d.img)s.append($('img',{src:d.img}));
if(d.fig){const p=$('div',{className:'p'});s.append(p);d.el=p}
main.append(s);return s});
function show(){secs.forEach((s,i)=>{s.hidden=D[i].tab!==cur});nav.replaceChildren(...(tabs.length>1?tabs.map(t=>{const b=$('button',{textContent:t});b.setAttribute('aria-pressed',String(t===cur));b.onclick=()=>{cur=t;show()};return b}):[]));D.forEach((d,i)=>{if(d.fig&&!secs[i].hidden&&window.Plotly){Plotly.react(d.el,d.fig.data,d.fig.layout,{displaylogo:false,responsive:true})}})}show();`;
      const css = `:root{--bg:${pal.bg};--text:${pal.text};--line:${pal.grid};--acc:${pal.way[0]}}body{margin:0;padding:24px;background:var(--bg);color:var(--text);font:14px/1.5 ${C('ui')}}h1{font:700 20px ${C('head')}}h2{margin:0;padding:8px 12px;font:700 14px ${C('head')};border-bottom:1px solid var(--line)}.c{margin:0 0 16px;border:1px solid var(--line);border-radius:6px;overflow:hidden}.c[hidden]{display:none}pre{margin:0;padding:12px;font:12px ${C('mono')};white-space:pre-wrap}.g{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr))}.m{padding:10px 12px;border-right:1px solid var(--line)}.m small{display:block;text-transform:uppercase;font-size:11px}.m b{font:500 20px ${C('mono')}}.w{overflow:auto;max-height:560px}table{border-collapse:collapse;font:12px ${C('mono')}}th,td{padding:2px 10px;border-bottom:1px solid var(--line);white-space:nowrap}th{position:sticky;top:0;background:var(--bg);text-align:left}.n{text-align:right}.p{height:420px}iframe{width:100%;height:320px;border:0}img{max-width:100%}nav button{margin:0 6px 12px 0;padding:4px 12px;border:1px solid var(--line);border-radius:4px;background:none;color:var(--text);cursor:pointer}nav button[aria-pressed=true]{border-color:var(--acc);color:var(--acc)}`;
      const meta = (await Jp(`/api/run/${run}/items`)).meta, ttl = `Qubit run #${run}: ${meta.path || ''}`;
      const doc = `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title></title><style>${css}</style></head><body><h1 id="t"></h1><nav id="n"></nav><main id="m"></main><script type="application/json" id="d">${esc(data)}</script><script type="text/plain" id="l">${lib}</script><script>document.title=document.getElementById('t').textContent=${esc(ttl)};${js}</script></body></html>`;
      save(new Blob([doc], { type: 'text/html' }), `qubit-run${run}.html`); toast('Report saved', 'ok');
    } catch (err) { toast('Export failed: ' + err.message); }
  }
  if (deps.moreBtn) deps.moreBtn.onclick = () => { const r = deps.moreBtn.getBoundingClientRect(); menu(r.right - 190, r.bottom + 2, [['download', 'Export run as HTML report', '', exportReport], null, ['trash', 'Delete this run', '', delRun], ['trash', 'Clear run history', '', clearRuns]]); };
  if (deps.runsel) deps.runsel.onchange = () => { const pid = viewPid, my = sw; load(deps.runsel.value, pid, my).catch((e) => { if (!stale(pid, my)) toast(e.message); }); };
  // ---- project switch (Step 1.4c-4): park A's output state in ui[A].out, purge A's charts, rebuild B from B's own run store ----
  async function switchTo(B) {
    B = typeof B === 'string' ? B : ''; const A = viewPid; if (B === A) return;
    const my = ++sw;
    if (hasUi(A) && viewRun != null) { const o = getUi(A).out; o.sel = viewRun; o.tab = tab; o.scroll = scrollEl().scrollTop; } // A's selected run + tab + scroll (a disposed project is not parked)
    rScroll = null; clear(); links.clear(); viewRun = liveRun = null; runPath = ''; viewPid = B; // clear(): Plotly.purge / chart.dispose of every card, queue dropped, empty state back; nothing of A can flash
    if (deps.runsel) { deps.runsel.hidden = true; deps.runsel.replaceChildren(); }
    const o = getUi(B).out; liveRun = o.running ? o.runId : null;
    const runs = await refreshRuns(B, my); if (my !== sw) return;
    const has = (id) => id != null && runs.some((m) => String(m.id) === String(id)), pick = (id) => runs.find((m) => String(m.id) === String(id)).id, fresh = o.stale;
    const want = fresh && has(o.runId) ? pick(o.runId) : has(o.sel) ? pick(o.sel) : runs[0]?.id; // a run that started / finished in the background wins, else B's saved run, else the latest
    o.stale = false; if (want == null) { if (deps.runsel) deps.runsel.hidden = true; return; } // no runs: the "Nothing to plot yet" empty state is already showing
    try { if (await load(want, B, my)) { tab = o.tab; rScroll = fresh ? null : o.scroll; } } catch (e) { if (my === sw) toast(e.message); }
  }
  const onProject = (e) => { switchTo(e.detail?.id); };
  const onRuns = (e) => { if (e.detail?.id === viewPid) refreshRuns(viewPid, sw); }; // projects.js saw this project's run list change: refresh the selector (a background project is rebuilt when switched to)
  addEventListener('qubit:project', onProject); addEventListener('qubit:runs', onRuns);
  const park = (pid) => (pid === viewPid ? getUi(pid).out : hasUi(pid) ? getUi(pid).out : null); // ui[pid].out of the active project, or of a background one (null once it was disposed)
  return {
    // every method takes the project the event belongs to (its /ws socket's pid); omitted = the active project. A background project only updates ui[pid].out, never the DOM
    add: (it, pid = viewPid) => { if (pid !== viewPid) { const o = park(pid); if (o) o.stale = true; return; } if (viewRun === liveRun) add(it); },
    clear: (pid = viewPid) => { if (pid !== viewPid) { const o = park(pid); if (o) o.stale = true; return; } if (viewRun === liveRun) clear(); },
    runStarted(id, path, pid = viewPid) {
      const o = park(pid); if (o) { o.running = true; o.runId = id; o.sel = id; }
      if (pid !== viewPid) { if (o) o.stale = true; return; }
      liveRun = viewRun = id; runPath = path || ''; clear(); const my = sw; refreshRuns(pid, my).then(() => { if (!stale(pid, my) && deps.runsel) deps.runsel.value = id; });
    },
    follow: async (id, path, pid = viewPid) => { if (pid !== viewPid) return; const my = sw; liveRun = id; await load(id, pid, my); await refreshRuns(pid, my); }, // pop-out opened mid-run: load what exists, then keep receiving live items
    runEnded(pid = viewPid) { const o = park(pid); if (o) o.running = false; if (pid !== viewPid) { if (o) o.stale = true; return; } return refreshRuns(pid, sw); },
    theme: () => cards.forEach((c) => c.api.theme?.()), refreshRuns: (pid = viewPid) => refreshRuns(pid, sw), restore,
    destroy() { removeEventListener('qubit:project', onProject); removeEventListener('qubit:runs', onRuns); cards.forEach((c) => c.api.destroy?.()); rv.remove(); },
  };
}
