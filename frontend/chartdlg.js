// Qubit chart dialog (P5v): chart picker (suggestions, family groups, search, planned types greyed out), dtype-filtered role pickers, option controls from the registry
// catalog (GET /api/charts/catalog), debounced live preview (stale requests aborted) and Add as card / Apply. Used by the table Plot button and by Edit chart (results.js).
// The helpers below are pure (no DOM, tested through Node); the dialog gets { h, ic, J, toast, render } from results.js, so this file imports nothing.
const PRIO = 'line bar histogram box violin heatmap corr_matrix scatter ecdf density qq candlestick waterfall control_chart correlogram'.split(' ');
const FAM = ['comparison', 'distribution', 'composition', 'relationship', 'time', 'flow', 'geo'];
const AGGS = ['mean', 'sum', 'count', 'median', 'min', 'max', 'first', 'last']; // = qb.charts.AGGS (a test keeps them in sync)
const KNOWN = { agg: ['sel', AGGS], sort: ['sel', ['', 'x', '-x', 'value', '-value']], normalize: ['sel', ['none', 'percent', 'zscore']], top: ['num', 1, 1000], bins: ['num', 2, 500],
  window: ['num', 1, 10000], max_points: ['num', 100, 5e6], log: ['chk'], stacked: ['chk'], grouped: ['chk'], fmt: ['txt'] };

export const classes = (dt) => (/^U?Int/.test(dt) ? ['num', 'cat'] : /^(Float|Decimal)/.test(dt) ? ['num'] : /^(Date|Datetime|Time|Duration)/.test(dt) ? ['time'] : /^(String|Utf8|Categorical|Enum|Boolean)/.test(dt) ? ['cat'] : []);
export const accepts = (role, dt) => role.dtypes.includes('any') || classes(dt).some((k) => role.dtypes.includes(k)); // same rule as qb.charts.kinds
const has = (r, roles) => (r.multi ? roles[r.name]?.length : roles[r.name]);
export const missing = (c, roles) => c.roles.filter((r) => !r.optional && !has(r, roles)).map((r) => r.name);
const fit = (r, x) => Math.min(...classes(x.dtype).map((k) => r.dtypes.indexOf(k)).filter((i) => i >= 0)) * 2 + (/^U?Int/.test(x.dtype) ? 1 : 0); // role's own class order wins (x:cat|num -> text first), floats before integers for numbers
export function assign(c, cols, keep = {}) { // roles filled from free columns; earlier picks stay while they still fit (switching types keeps what makes sense)
  const out = {}, used = new Set();
  for (const r of c.roles) { const old = [].concat(keep[r.name] ?? []).filter((n) => cols.some((x) => x.name === n && accepts(r, x.dtype))); if (old.length) { out[r.name] = r.multi ? old : old[0]; old.forEach((n) => used.add(n)); } }
  for (const r of c.roles) {
    if (out[r.name] || r.optional) continue;
    const pick = cols.filter((x) => !used.has(x.name) && accepts(r, x.dtype)).sort((a, b) => fit(r, a) - fit(r, b)).slice(0, r.multi ? (r.name === 'y' ? 1 : 3) : 1).map((x) => x.name); // stable: table order within equal fit
    pick.forEach((n) => used.add(n)); if (pick.length) out[r.name] = r.multi ? pick : pick[0];
  }
  return out;
}
const rk = (c) => { const i = PRIO.indexOf(c.type); return i < 0 ? 99 : i; };
export const suggest = (cat, cols) => cat.filter((c) => c.status === 'ready' && !missing(c, assign(c, cols)).length).sort((a, b) => rk(a) - rk(b) || a.type.localeCompare(b.type)); // ranked like qb.charts.suggest
export function parseOpt(s) { // free-text option: '' = unset, true/false, number, "60,80,100" = list of numbers, else string (the server validates and clamps)
  s = String(s).trim(); if (!s) return undefined; if (s === 'true' || s === 'false') return s === 'true';
  if (s.includes(',') && s.split(',').every((p) => p.trim() !== '' && !isNaN(+p))) return s.split(',').map(Number);
  return isNaN(+s) ? s : +s;
}
export const toItem = (res, extra = {}) => (res.kind === 'd3' // a /chart answer -> card item: Plotly spec as is, ECharts as {kind, option}, D3 as {kind, payload}
  ? { kind: 'd3', title: res.payload?.title?.text || 'Chart', payload: res.payload, opts: { sampled: res.payload?.sampled, ...extra } } : res.kind === 'echarts'
  ? { kind: 'echarts', title: res.option?.title?.text || 'Chart', option: res.option, opts: { sampled: res.sampled, ...extra } }
  : { kind: 'plot', title: res.layout?.title?.text || 'Plot', spec: res, opts: { sampled: res.sampled, ...extra } });

let catP = null;
export function chartDialog(env, cfg) { // cfg = { title, ok, url, qs?: () => 'sort=..&filter=..', cols?, init?: {type, roles, opts}, onApply(res, req) } -> Promise<applied?>
  const { J, toast } = env;
  return Promise.all([(catP ||= J('/api/charts/catalog').catch((e) => { catP = null; throw e; })), cfg.cols || J(`${cfg.url}/columns`)]).then(([cat, cols]) => open(env, cfg, cat, cols), (e) => { toast('Chart dialog: ' + e.message); return false; });
}

function open({ h, ic, J, toast, render }, cfg, cat, cols) {
  const by = new Map(cat.map((c) => [c.type, c])), init = cfg.init && by.get(cfg.init.type)?.status === 'ready' ? cfg.init : null, opener = document.activeElement;
  const S = { c: init ? by.get(init.type) : suggest(cat, cols)[0] || cat.find((c) => c.status === 'ready'), roles: {}, opts: { ...(init?.opts || {}) } };
  S.roles = init ? { ...init.roles } : assign(S.c, cols);
  const dlg = h('dialog', { className: 'cdlg', ariaLabel: cfg.title });
  const search = h('input', { type: 'search', className: 'cd-s', placeholder: 'Search chart types', ariaLabel: 'Search chart types', spellcheck: false });
  const list = h('div', { className: 'cd-l', role: 'listbox', ariaLabel: 'Chart types' }), form = h('div', { className: 'cd-f' });
  const status = h('div', { className: 'cd-st', role: 'status', ariaLive: 'polite' }), host = h('div', { className: 'cb cpv' });
  const ok = h('button', { type: 'button', className: 'btn primary', textContent: cfg.ok || 'Add as card' });
  dlg.append(h('header', { className: 'cd-h' }, h('b', { textContent: cfg.title }), h('button', { type: 'button', className: 'ib', ariaLabel: 'Close', title: 'Close (Esc)', onclick: () => dlg.close('cancel') }, ic('x'))),
    h('div', { className: 'cd-b' }, h('div', { className: 'cd-p' }, search, list), h('div', { className: 'cd-r' }, form, h('div', { className: 'cd-pv' }, host, status))),
    h('footer', { className: 'btns cd-x' }, h('button', { type: 'button', className: 'btn', textContent: 'Cancel', onclick: () => dlg.close('cancel') }), ok));

  // ---- picker ----
  function drawList() {
    const q = search.value.trim().toLowerCase(), hit = (c) => !q || `${c.type} ${c.family} ${c.desc}`.toLowerCase().includes(q), sug = q ? [] : suggest(cat, cols).slice(0, 6);
    const groups = [...(sug.length ? [['Suggested for these columns', sug]] : []), ...FAM.map((f) => [f, cat.filter((c) => c.family === f && hit(c)).sort((a, b) => (a.status === 'planned') - (b.status === 'planned') || !a.type.includes(q) - !b.type.includes(q) || a.type.localeCompare(b.type))])].filter(([, l]) => l.length);
    list.replaceChildren(...groups.map(([name, l], gi) => h('div', { role: 'group', ariaLabel: name }, h('small', { className: 'cd-gh', textContent: name }), ...l.map((c) => {
      const plan = c.status === 'planned';
      return h('button', { type: 'button', role: 'option', className: 'cd-it' + (plan ? ' plan' : ''), ariaSelected: String(c.type === S.c.type), ariaDisabled: String(plan), tabIndex: -1,
        title: plan ? `Planned (tier ${c.tier}, ${c.lib}): not available yet. ${c.desc}` : c.desc, onclick: () => (plan ? toast(`${c.type} is planned (tier ${c.tier}, ${c.lib})`, 'info') : pick(c.type)) },
      h('span', { textContent: c.type }), plan ? h('small', { textContent: `tier ${c.tier}` }) : '');
    }))));
    (list.querySelector('[aria-selected="true"]') || list.querySelector('.cd-it:not(.plan)'))?.setAttribute('tabindex', '0'); // roving tab stop
  }
  list.onkeydown = (e) => { const d = { ArrowDown: 1, ArrowUp: -1 }[e.key], bs = [...list.querySelectorAll('.cd-it')], i = bs.indexOf(document.activeElement); if (!d || i < 0) return; e.preventDefault(); bs[(i + d + bs.length) % bs.length].focus(); };
  search.oninput = drawList; search.onkeydown = (e) => { if (e.key === 'ArrowDown') { e.preventDefault(); list.querySelector('.cd-it')?.focus(); } };
  function pick(type) {
    S.c = by.get(type); S.roles = assign(S.c, cols, S.roles); S.opts = Object.fromEntries(Object.entries(S.opts).filter(([k]) => S.c.opts.includes(k)));
    drawList(); drawForm(); schedule(); list.querySelector('[aria-selected="true"]')?.focus();
  }

  // ---- roles + options ----
  function drawForm() {
    const c = S.c, rows = [h('p', { className: 'cd-d', textContent: `${c.type}: ${c.desc}` })];
    for (const r of c.roles) {
      const fit = cols.filter((x) => accepts(r, x.dtype)), lab = `${r.name}${r.optional ? ' (optional)' : ''}`, tip = `${r.dtypes.join(' | ')} column${r.multi ? 's, in this order' : ''}`;
      if (r.multi) {
        const cur = [].concat(S.roles[r.name] ?? []), sum = h('small', { className: 'cd-o', textContent: cur.length ? `order: ${cur.join(' > ')}` : r.optional ? 'none = all columns' : '' });
        rows.push(h('div', { className: 'cd-row', role: 'group', ariaLabel: lab }, h('small', { textContent: lab, title: tip }), h('div', { className: 'tchips' }, ...fit.map((x) => {
          const cb = h('input', { type: 'checkbox', checked: cur.includes(x.name), ariaLabel: `${r.name}: ${x.name}`, onchange: () => { const l = [].concat(S.roles[r.name] ?? []).filter((n) => n !== x.name); if (cb.checked) l.push(x.name); if (l.length) S.roles[r.name] = l; else delete S.roles[r.name]; sum.textContent = l.length ? `order: ${l.join(' > ')}` : r.optional ? 'none = all columns' : ''; schedule(); } });
          return h('label', { className: 'tchip' }, cb, x.name);
        }), fit.length ? '' : h('small', { textContent: 'no matching column' })), sum));
      } else {
        const s = h('select', { ariaLabel: `${r.name} column`, disabled: !fit.length }, h('option', { value: '', textContent: fit.length ? (r.optional ? '(none)' : '(choose)') : '(no matching column)' }), ...fit.map((x) => h('option', { value: x.name, textContent: `${x.name}  ${x.dtype.split('(')[0]}` })));
        s.value = S.roles[r.name] || ''; s.onchange = () => { if (s.value) S.roles[r.name] = s.value; else delete S.roles[r.name]; schedule(); };
        rows.push(h('label', { className: 'cd-row' }, h('small', { textContent: lab, title: tip }), s));
      }
    }
    const keys = (c.uses?.length ? c.uses : c.opts).slice().sort((a, b) => (a in KNOWN ? Object.keys(KNOWN).indexOf(a) : 99) - (b in KNOWN ? Object.keys(KNOWN).indexOf(b) : 99) || a.localeCompare(b));
    for (const k of keys) {
      const [t, a, b] = KNOWN[k] || ['txt'], v = S.opts[k], set = (x) => { if (x === undefined || x === '') delete S.opts[k]; else S.opts[k] = x; schedule(); };
      const el = t === 'sel' ? h('select', { ariaLabel: `Option ${k}` }, ...a.map((x) => h('option', { value: x, textContent: x || '(default)' })))
        : t === 'chk' ? h('input', { type: 'checkbox', ariaLabel: `Option ${k}`, checked: v === true }) : h('input', { type: t === 'num' ? 'number' : 'text', min: a, max: b, ariaLabel: `Option ${k}`, placeholder: 'default', spellcheck: false });
      if (t === 'sel') el.value = v ?? a[0]; else if (t !== 'chk') el.value = Array.isArray(v) ? v.join(',') : v ?? '';
      el.oninput = el.onchange = () => set(t === 'sel' ? (el.value === a[0] && k !== 'agg' ? undefined : el.value) : t === 'chk' ? el.checked || undefined : t === 'num' ? (el.value === '' ? undefined : +el.value) : parseOpt(el.value));
      rows.push(h('label', { className: 'cd-row' + (t === 'chk' ? ' chk' : '') }, h('small', { textContent: k }), el));
    }
    form.replaceChildren(...rows);
  }

  // ---- live preview: debounced, stale requests aborted, loading / empty / error states ----
  let timer, ctl, seq = 0, last = null, api = null;
  const key = () => JSON.stringify([S.c.type, S.roles, S.opts]), req = () => ({ type: S.c.type, roles: S.roles, opts: S.opts });
  const run = (signal) => J(`${cfg.url}/chart?req=${encodeURIComponent(JSON.stringify(req()))}${cfg.qs ? '&' + cfg.qs() : ''}`, signal);
  const note = (k, msg) => { status.dataset.k = k; status.textContent = msg; status.hidden = !msg; if (k === 'empty' || k === 'err') { api?.destroy?.(); api = null; host.replaceChildren(); } };
  function schedule() {
    clearTimeout(timer); ctl?.abort(); seq++; last = null; const m = missing(S.c, S.roles); ok.disabled = !!m.length;
    if (m.length) return note('empty', `Choose ${m.join(', ')} to see a preview`);
    note('load', 'Loading preview...'); timer = setTimeout(preview, 300);
  }
  async function preview() {
    const k = key(), my = ++seq; ctl = new AbortController();
    try {
      const res = await run(ctl.signal); if (my !== seq) return; last = { k, res };
      if (!(res.kind === 'd3' ? res.payload?.data : res.kind === 'echarts' ? res.option?.series?.length : res.data?.length)) return note('empty', 'Nothing to draw for these columns');
      api?.destroy?.(); host.replaceChildren(); api = render(host, toItem(res)); note('ok', '');
    } catch (e) { if (e.name !== 'AbortError' && my === seq) note('err', e.message); }
  }
  ok.onclick = async () => {
    ok.disabled = true;
    try { let res = last?.k === key() ? last.res : null; if (!res) { ctl?.abort(); res = await run(); } await cfg.onApply(res, req()); applied = true; dlg.close('ok'); } catch (e) { toast(e.message); schedule(); }
  };

  // ---- modal plumbing: native <dialog> (inert page, Esc closes), Tab wraps, focus returns to the opener ----
  let applied = false;
  dlg.onkeydown = (e) => {
    if (e.key !== 'Tab') return;
    const f = [...dlg.querySelectorAll('button,input,select,[tabindex="0"]')].filter((x) => !x.disabled && !x.closest('[hidden]') && x.tabIndex >= 0), a = f[0], z = f.at(-1);
    if (e.shiftKey && document.activeElement === a) { e.preventDefault(); z.focus(); } else if (!e.shiftKey && document.activeElement === z) { e.preventDefault(); a.focus(); }
  };
  document.body.append(dlg); drawList(); drawForm(); schedule(); dlg.showModal();
  (list.querySelector('[aria-selected="true"]') || search).focus();
  return new Promise((res) => { dlg.onclose = () => { clearTimeout(timer); ctl?.abort(); api?.destroy?.(); dlg.remove(); opener?.focus?.(); res(applied); }; });
}
