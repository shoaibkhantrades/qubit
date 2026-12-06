// Qubit ECharts card (kind "echarts"). The option is DATA: "@token" colours resolve on a clone (same resolver as Plotly, tokens.js), then scrub() drops anything
// that could run code or touch the network. The vendored UMD (/vendor/echarts/dist/echarts.min.js) loads on the first echarts card, never at page load.
// Pure helpers (paint, scrub, themeOf) have no DOM access, so Node can test them. Nothing here hard-codes a colour.
import { resolve, MAP } from '/static/tokens.js';

const COL = /(?:olor|^fill|^stroke)$/, SYM = /^(symbol|edgeSymbol|icon)$/, IMG = /^\s*image:\/\//i, BAD = new Set(['renderItem', 'graphic', 'toolbox', 'brush']);

export function paint(o, read, key = '') { // "@gain" -> colour, only under keys that name a colour: node names, labels and category data are never rewritten
  if (typeof o === 'string') return o.charCodeAt(0) === 64 && COL.test(key) ? resolve(o, read) : o;
  if (Array.isArray(o)) return o.length > 16 && typeof o[0] === 'number' ? o : o.map((v) => paint(v, read, key));
  if (o && typeof o === 'object') for (const k in o) o[k] = paint(o[k], read, k);
  return o;
}

export function scrub(o, key = '', depth = 0) { // defence in depth (qb.show validates too): no remote image symbols, no graphic / renderItem; mutates and returns o
  if (typeof o === 'string') return SYM.test(key) && IMG.test(o) ? 'none' : o;
  if (depth > 40) throw new Error('option is nested too deeply');
  if (key === 'series' && o?.type === 'lines') return null; // CVE-2026-45249: the lines tooltip renders names as HTML in ECharts < 6.1
  if (Array.isArray(o)) { if (key === 'series') o = o.filter((s) => s?.type !== 'lines'); for (let i = 0; i < o.length; i++) o[i] = scrub(o[i], key, depth + 1); return o; }
  if (o && typeof o === 'object') for (const k in o) { if (BAD.has(k)) delete o[k]; else o[k] = scrub(o[k], k, depth + 1); }
  return o;
}

export function themeOf(pal, C) { // brand theme from the palette (--ch-* for the viewer, --chl-* for print)
  const ax = { axisLine: { lineStyle: { color: pal.grid } }, axisTick: { lineStyle: { color: pal.grid } }, axisLabel: { color: pal.text }, splitLine: { lineStyle: { color: pal.grid } }, nameTextStyle: { color: pal.text } };
  return { color: pal.way, backgroundColor: pal.bg, textStyle: { color: pal.text, fontFamily: C('ui') }, title: { textStyle: { color: pal.text, fontFamily: C('head'), fontSize: 14 } }, legend: { textStyle: { color: pal.text } },
    tooltip: { backgroundColor: pal.bg, borderColor: pal.grid, textStyle: { color: pal.text, fontFamily: C('mono'), fontSize: 12 } }, categoryAxis: ax, valueAxis: ax, logAxis: ax, timeAxis: ax, visualMap: { textStyle: { color: pal.text } } };
}

let loading = null;
export const loadLib = () => (window.echarts ? Promise.resolve() : (loading ||= fetch('/vendor/echarts/dist/echarts.min.js').then((r) => { if (!r.ok) throw new Error('ECharts is missing. Run: uv run qubit assets'); return r.text(); }).then((code) => {
  // the UMD must not see Monaco's AMD `define` (it would register as an anonymous module instead of window.echarts): run it with define/exports/module undefined
  const s = document.createElement('script'); s.text = `(function(define,exports,module){${code}\n}).call(window)`; document.head.append(s); s.remove();
  if (!window.echarts) throw new Error('ECharts did not initialise');
}).catch((e) => { loading = null; throw e; })));

// env = { h, ic, C, palette(p) -> {bg,grid,text,way}, J(path, signal), save(blob, name), slug, toast, copyText } from results.js; returns the renderer (it, body, card) => api
export function echartsRenderer({ h, ic, C, palette, J, save, slug, toast, copyText }) {
  const read = (p) => (n) => C(MAP[p][n]), reg = (p) => { echarts.registerTheme('qubit-' + p, themeOf(palette(p), C)); return 'qubit-' + p; };
  const prep = (option, p, fx) => { // the ONE place an option becomes what ECharts draws (card, theme toggle, exports, report)
    const o = scrub(paint(structuredClone(option), read(p))); o.series = [].concat(o.series || []); o.tooltip = { confine: true, ...o.tooltip }; fx?.opt(o); // Studio mode: look + baked title/watermark, applied AFTER scrub (it is our own text-only graphic)
    if (o.animation == null) o.animation = o.series.reduce((n, s) => n + (s.data?.length || 0) + (s.links?.length || 0), 0) < 3000;
    return o;
  };
  async function image(option, p, fmt, w, hh, ratio = 1, fx) { // offscreen instance, so size and palette never depend on the card; svg = the SVG renderer; force layouts settle synchronously
    await loadLib(); const d = h('div', { style: `position:fixed;left:-99999px;top:0;width:${w}px;height:${hh}px` }); document.body.append(d);
    const sc = fx ? fx.s(w) : 1, c = echarts.init(d, reg(p), { renderer: fmt === 'svg' ? 'svg' : 'canvas', width: w / sc, height: hh / sc }); // Studio: the virtual canvas is 1280/k px wide, pixelRatio scales it up
    try { const o = prep(option, p, fx); o.animation = false; o.series.forEach((s) => { if (s.force) s.force = { ...s.force, layoutAnimation: false }; }); c.setOption(o, true); return c.getDataURL({ type: fmt, pixelRatio: ratio * sc, backgroundColor: fx ? fx.bgc() : palette(p).bg }); } finally { c.dispose(); d.remove(); }
  }
  const blobOf = (u) => fetch(u).then((r) => r.blob());
  return (it, body, card) => {
    const gd = h('div', { className: 'rplot', tabIndex: 0, role: 'img', ariaLabel: `${it.title || 'Chart'}. Press M for the menu, R to reset the view.` }); body.append(gd);
    const ac = new AbortController(); let option, chart, ro, io;
    const get = async () => (option ||= it.option || await J(`${card.base}/item/${it.n}/data`, ac.signal));
    const draw = () => { chart?.dispose(); const p = card.fx?.p || 'ch'; chart = echarts.init(gd, reg(p), { renderer: 'canvas' }); chart.setOption(prep(option, p, card.fx), true); };
    const boot = async () => { try { await loadLib(); await get(); draw(); ro = new ResizeObserver(() => gd.clientWidth && chart?.resize()); ro.observe(gd); } catch (e) { if (e.name !== 'AbortError') body.append(h('p', { className: 'rerr', textContent: e.message })); } };
    if ('IntersectionObserver' in window) { io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) { io.disconnect(); boot(); } }); io.observe(body); } else boot(); // lazy: hidden tabs / off-screen cards cost nothing
    const reset = () => option && draw(), samp = it.opts?.sampled;
    const bReset = h('button', { className: 'ib', ariaLabel: 'Reset view (R)', title: 'Reset view (R): zoom, pan and node positions', onclick: reset }, ic('refresh'));
    gd.onkeydown = (e) => { const k = e.key.toLowerCase(); if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (k === 'r') reset(); else if (k === 'm' || k === 'contextmenu' || (e.shiftKey && k === 'f10')) { e.preventDefault(); const r = gd.getBoundingClientRect(); card.openMenu(r.left + 24, r.top + 24); } };
    const exp = (name, p, fmt, w, hh, ratio) => async () => { try { await get(); save(await blobOf(await image(option, p, fmt, w || gd.clientWidth, hh || gd.clientHeight, ratio)), `${slug(it.title)}${name}.${fmt}`); } catch (e) { toast('Export failed: ' + e.message); } };
    return { tools: [bReset, ...(Array.isArray(samp) ? [h('small', { className: 'ck', textContent: `sampled ${samp[0].toLocaleString()}>${samp[1].toLocaleString()}`, title: 'The input was reduced to stay readable (max_nodes cap or row sampling)' })] : [])],
      destroy: () => { ac.abort(); io?.disconnect(); ro?.disconnect(); chart?.dispose(); }, theme: () => chart && option && draw(), spec: () => option,
      shot: async (fmt, w, hh, x, ratio = 1) => { await get(); return image(option, x.p, fmt, w, hh, ratio, x); },
      png: async (p, w, hh, ratio) => { await get(); return image(option, p, 'png', w, hh, ratio); }, // report export: light palette, static image (force layouts are not reproducible, so a report keeps the picture)
      menu: [['download', 'PNG (as shown)', '', exp('', 'ch', 'png', 0, 0, 2)], ['download', 'PNG 4K (3840x2160)', '', exp('-4k', 'ch', 'png', 3840, 2160, 1)], ['download', 'SVG', '', exp('', 'ch', 'svg', 0, 0, 1)], ['download', 'PNG light, for print', '', exp('-print', 'chl', 'png', 1600, 900, 1)],
        ['copy', 'Copy image', '', async () => { try { await get(); await navigator.clipboard.write([new ClipboardItem({ 'image/png': await blobOf(await image(option, 'ch', 'png', gd.clientWidth, gd.clientHeight, 2)) })]); toast('Image copied', 'ok'); } catch (e) { toast('Copy failed: ' + e.message); } }],
        ['copy', 'Copy option JSON', '', async () => { await get(); copyText(JSON.stringify(option)); }]] };
  };
}
