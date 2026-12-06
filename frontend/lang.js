// Editor language tools (Phase 7a): Ruff diagnostics (markers, Problems panel, quick fixes, format) + Jedi providers (complete, hover, signature, definition) + snippets.
// Everything comes from POST /api/lang/<kind>. If the server cannot answer, the editor keeps working and the status bar says "Language tools offline" (no toasts).
// Server strings reach the DOM only through textContent and Monaco only as sanitised, untrusted markdown. Colours come from tokens (app.css), none are set here.
const SEV = { error: 0, warning: 1, info: 2 }, KIND = { module: 'Module', class: 'Class', instance: 'Variable', function: 'Function', param: 'Field', path: 'File', keyword: 'Keyword', property: 'Property', statement: 'Variable' };
const SNIP = { // prefix -> [description, body]; Monaco snippet syntax
  qbload: ['qb.load a symbol', 'df = qb.load("${1:BTCUSDT}", "${2:1h}", start="${3:2021-01-01}")'],
  qbshow: ['qb.show an object', 'qb.show(${1:obj}, title="${2:Title}")'],
  qbtable: ['qb.table card', 'qb.table(${1:df}, title="${2:Table}")'],
  qbplot: ['qb.plot line chart', ['qb.plot({', '    "data": [{"type": "scatter", "mode": "lines", "x": ${1:df["ts"]}, "y": ${2:df["close"]}}],', '    "layout": {"xaxis": {"title": "${3:time}"}},', '}, title="${4:Title}")'].join('\n')],
  qbchart: ['qb.chart from the registry', 'qb.chart("${1:histogram}", ${2:df}, x="${3:ret}", title="${4:Title}")'],
  qbsweep: ['qb.sweep parameter grid', ['sw = qb.sweep(${1:strat}, ${2:df}, grid={"${3:fast}": range(5, 100, 5), "${4:slow}": range(20, 200, 10)},', '              where=lambda p: p["${3:fast}"] < p["${4:slow}"], name="${5:sweep}")', 'qb.show(sw)'].join('\n')],
  qbverify: ['qb.verify a sweep', ['v = qb.verify(${1:sw})', 'print(v.verdict)', 'for r in v.reasons:', '    print(" -", r)', 'qb.show(v)'].join('\n')],
  kernel: ['numba kernel skeleton (needs numpy as np)', ['@qb.kernel', 'def ${1:strat}(o, h, l, c, v, ts, ${2:n}):', '    ${2:n} = int(${2:n})', '    ma = qb.nb.sma(c, ${2:n})', '    pos = np.zeros(len(c))', '    for i in range(len(c)):', '        if not np.isnan(ma[i]):', '            pos[i] = 1.0 if c[i] > ma[i] else -1.0', '    return pos'].join('\n')],
  cell: ['# %% cell marker', '# %%\n$0'],
};
const md = (s) => ({ value: String(s).slice(0, 4000).replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/</g, '&lt;'), isTrusted: false, supportHtml: false, supportThemeIcons: false }); // no links, images, raw HTML or command: URIs

export function initLang({ monaco: M, editor, $, h, ic, token, tabs, open, toast }) {
  const L = M.languages, pathOf = (m) => { for (const t of tabs.values()) if (t.model === m) return t.path; }, isPy = (m) => !m.isDisposed() && m.getLanguageId() === 'python' && pathOf(m) !== undefined;
  const lt = $('#st-lt'), st = new Map(); // st: model -> {diags, ver, timer, ac}
  let down = false, retry = 0, lastErr = '';
  const S = (m) => st.get(m) || st.set(m, { diags: [], ver: 0 }).get(m);
  const setDown = (d) => { if (d === down) return; down = d; lt.hidden = !d; editor.updateOptions({ wordBasedSuggestions: d ? 'currentDocument' : 'off' }); }; // word completion only as an offline fallback
  editor.updateOptions({ wordBasedSuggestions: 'off', parameterHints: { enabled: true }, quickSuggestions: { other: true, comments: false, strings: false } });
  const sig = (tok) => { const c = new AbortController(); tok?.onCancellationRequested(() => c.abort()); return c.signal; }; // Monaco cancels a provider call -> abort the request
  async function call(kind, m, extra = {}, signal) { // never throws, never toasts: null = nothing to show
    if (down && Date.now() < retry) return null;
    lastErr = '';
    try {
      const r = await fetch('/api/lang/' + kind, { method: 'POST', signal, headers: { 'X-Qubit-Token': token, 'Content-Type': 'application/json' }, body: JSON.stringify({ code: m.getValue(), path: pathOf(m) || '', ...extra }) });
      if ([401, 403, 503].includes(r.status)) { setDown(true); retry = Date.now() + 10000; return null; }
      const j = await r.json().catch(() => ({}));
      if (signal?.aborted) return null; // aborted while the body was being read: a newer request owns the answer
      if (!r.ok) { lastErr = j.detail || ''; return null; }
      setDown(false);
      return j.stale ? null : j;
    } catch (e) { if (e.name !== 'AbortError') { setDown(true); retry = Date.now() + 10000; } return null; }
  }
  const at = (p) => ({ line: p.lineNumber, col: p.column });
  const rng = (a, b, c, d) => new M.Range(a, b, c, d);

  // ---- diagnostics: debounce 500 ms, stale answers dropped, one marker owner "ruff" ----
  const marker = (d) => ({ severity: { error: M.MarkerSeverity.Error, warning: M.MarkerSeverity.Warning, info: M.MarkerSeverity.Info }[d.sev], message: d.message, code: d.code, source: 'ruff', startLineNumber: d.line, startColumn: d.col, endLineNumber: d.end_line,
    endColumn: d.end_line === d.line && d.end_col <= d.col ? d.col + 1 : d.end_col, tags: d.unused ? [M.MarkerTag.Unnecessary] : [] });
  async function lint(m) {
    if (!isPy(m)) return;
    const s = S(m), v = m.getVersionId(); s.ac?.abort(); s.ac = new AbortController();
    const j = await call('lint', m, {}, s.ac.signal);
    if (!j?.diagnostics || m.isDisposed() || m.getVersionId() !== v) return; // stale: the text moved on, a newer lint is already scheduled
    s.diags = j.diagnostics; s.ver = v; M.editor.setModelMarkers(m, 'ruff', s.diags.map(marker)); panel();
  }
  const lintNow = (m) => { if (m && st.has(m)) clearTimeout(st.get(m).timer); return lint(m); };
  M.editor.onDidCreateModel((m) => { m.onDidChangeContent(() => { if (isPy(m)) { const s = S(m); clearTimeout(s.timer); s.timer = setTimeout(() => lint(m), 500); } }); setTimeout(() => lint(m), 80); }); // 80 ms: app.js registers the tab right after creating the model
  M.editor.onWillDisposeModel((m) => { const s = st.get(m); if (s) { clearTimeout(s.timer); s.ac?.abort(); st.delete(m); panel(); } });

  // ---- Problems panel: listbox (one tab stop, aria-activedescendant), count badge on the tab, aria-live summary ----
  const pane = $('#p-problems'), tabBtn = $('[data-p=problems]'), badge = h('span', { className: 'badge', hidden: true }), live = h('span', { className: 'sr', role: 'status' });
  const cnt = h('span', { className: 'pcount' }), flt = h('button', { className: 'ib', title: 'Show errors only', onclick: () => { onlyErr = !onlyErr; panel(); } }, ic('filter'));
  const list = h('div', { className: 'plist', role: 'listbox', tabIndex: 0 }), none = h('div', { className: 'empty' }, ic('check'), h('b', { textContent: 'No problems' }));
  list.setAttribute('aria-label', 'Problems'); flt.setAttribute('aria-label', 'Show errors only'); tabBtn.append(badge);
  pane.replaceChildren(h('div', { className: 'ptool' }, cnt, flt), list, none, live);
  let onlyErr = false, cur = 0, rows = [], said = '';
  function panel() {
    const all = [];
    for (const [m, s] of st) { const p = pathOf(m); if (p !== undefined) for (const d of s.diags) all.push({ d, p }); }
    all.sort((a, b) => SEV[a.d.sev] - SEV[b.d.sev] || a.p.localeCompare(b.p) || a.d.line - b.d.line || a.d.col - b.d.col);
    const n = (k) => all.filter((x) => x.d.sev === k).length, e = n('error'), w = n('warning'), sum = `${e} error${e === 1 ? '' : 's'}, ${w} warning${w === 1 ? '' : 's'}`;
    rows = onlyErr ? all.filter((x) => x.d.sev === 'error') : all; cur = Math.min(cur, Math.max(rows.length - 1, 0));
    flt.setAttribute('aria-pressed', onlyErr); badge.textContent = all.length; badge.hidden = !all.length; badge.dataset.k = e ? 'error' : 'warning';
    cnt.textContent = all.length ? sum + (all.length > e + w ? `, ${all.length - e - w} info` : '') : ''; none.hidden = !!rows.length;
    if (sum !== said) { said = sum; live.textContent = all.length ? 'Problems: ' + sum : 'No problems'; }
    list.replaceChildren(...rows.map((x, i) => h('div', { className: 'prow', role: 'option', id: 'prow' + i, onclick: () => go(i) }, ic(x.d.sev === 'info' ? 'info' : 'alert', 'sev-' + x.d.sev),
      h('span', { className: 'pmsg', textContent: x.d.message }), h('span', { className: 'pcode', textContent: x.d.code }), h('span', { className: 'ploc', textContent: `${x.p}:${x.d.line}:${x.d.col}` }))));
    mark();
  }
  const mark = () => { [...list.children].forEach((r, i) => { r.classList.toggle('cur', i === cur); r.setAttribute('aria-selected', i === cur); }); list.toggleAttribute('data-empty', !rows.length); rows.length ? list.setAttribute('aria-activedescendant', 'prow' + cur) : list.removeAttribute('aria-activedescendant'); list.children[cur]?.scrollIntoView({ block: 'nearest' }); };
  async function go(i) { const x = rows[i]; if (!x) return; cur = i; mark(); await open(x.p); editor.setPosition({ lineNumber: x.d.line, column: x.d.col }); editor.revealLineInCenter(x.d.line); editor.focus(); }
  list.onkeydown = (e) => { const d = { ArrowDown: 1, ArrowUp: -1 }[e.key]; if (d) cur = Math.max(0, Math.min(rows.length - 1, cur + d)); else if (e.key === 'Home') cur = 0; else if (e.key === 'End') cur = rows.length - 1; else if (e.key === 'Enter') return go(cur); else return; e.preventDefault(); mark(); };

  // ---- quick fixes (Ctrl+.) from ruff's fix edits ----
  const fixEdits = (m, ver, fx) => fx.edits.map((e) => ({ resource: m.uri, versionId: ver, textEdit: { range: rng(e.line, e.col, e.end_line, e.end_col), text: e.text } }));
  const safeEdits = (m, s) => { const taken = [], out = []; // one pass, skip fixes that overlap an already chosen one
    for (const d of s.diags.filter((x) => x.fix?.safe).sort((a, b) => a.line - b.line || a.col - b.col)) { const rs = d.fix.edits.map((e) => rng(e.line, e.col, e.end_line, e.end_col)); if (rs.some((r) => taken.some((t) => M.Range.areIntersecting(r, t)))) continue; taken.push(...rs); out.push(d); }
    return out; };
  L.registerCodeActionProvider('python', { provideCodeActions(m, range) {
    const s = st.get(m), none = { actions: [], dispose() {} };
    if (!s || s.ver !== m.getVersionId()) return none;
    const here = s.diags.filter((d) => d.fix && M.Range.areIntersectingOrTouching(rng(d.line, d.col, d.end_line, d.end_col), range));
    const actions = here.map((d) => ({ title: d.fix.message + (d.fix.safe ? '' : ' (unsafe fix)'), kind: 'quickfix', isPreferred: d.fix.safe, edit: { edits: fixEdits(m, s.ver, d.fix) } }));
    const all = safeEdits(m, s);
    if (here.length && all.length > 1) actions.push({ title: `Fix all auto-fixable problems (${all.length})`, kind: 'quickfix', edit: { edits: all.flatMap((d) => fixEdits(m, s.ver, d.fix)) } });
    return { actions, dispose() {} };
  } }, { providedCodeActionKinds: ['quickfix'] });
  editor.addAction({ id: 'qubit.fixAll', label: 'Fix all auto-fixable problems', run: async (ed) => { const m = ed.getModel(); await lintNow(m); const s = st.get(m); if (!s) return; const ds = safeEdits(m, s); if (!ds.length) return toast('No auto-fixable problems', 'info');
    ed.executeEdits('ruff-fix', ds.flatMap((d) => d.fix.edits.map((e) => ({ range: rng(e.line, e.col, e.end_line, e.end_col), text: e.text })))); } });

  // ---- format: Ruff via the document formatter (Shift+Alt+F, context menu); format on save is a toggle (default OFF) ----
  const diffEdit = (m, text) => { const a = m.getValue(); if (a === text) return []; const n = Math.min(a.length, text.length); let p = 0, e = 0; // replace only the changed middle: cursor and scroll stay put
    while (p < n && a[p] === text[p]) p++; while (e < n - p && a[a.length - 1 - e] === text[text.length - 1 - e]) e++;
    const s = m.getPositionAt(p), t = m.getPositionAt(a.length - e); return [{ range: rng(s.lineNumber, s.column, t.lineNumber, t.column), text: text.slice(p, text.length - e) }]; };
  L.registerDocumentFormattingEditProvider('python', { displayName: 'Ruff', async provideDocumentFormattingEdits(m, _o, tok) {
    const j = await call('format', m, {}, sig(tok)); if (!j && lastErr) toast('Cannot format: ' + lastErr, 'info'); return j ? diffEdit(m, j.code) : [];
  } });
  const fmtBtn = $('#st-fmt'); let fmtOn = false; try { fmtOn = localStorage.getItem('qubit.formatOnSave') === '1'; } catch (e) { /* storage blocked */ }
  const setFmt = (on) => { fmtOn = on; fmtBtn.setAttribute('aria-pressed', on); fmtBtn.title = `Format on save with Ruff (${on ? 'on' : 'off'})`; try { localStorage.setItem('qubit.formatOnSave', on ? '1' : '0'); } catch (e) { /* ignore */ } };
  fmtBtn.onclick = () => setFmt(!fmtOn); setFmt(fmtOn);
  editor.addAction({ id: 'qubit.fmtSave', label: 'Toggle Format on Save', run: () => setFmt(!fmtOn) });
  async function beforeSave(m) { if (!fmtOn || !isPy(m)) return; const j = await call('format', m); const ed = j ? diffEdit(m, j.code) : []; if (ed.length) m.pushEditOperations([], ed, () => null); }

  // ---- Jedi providers ----
  const word = (m, p) => { const w = m.getWordUntilPosition(p); return rng(p.lineNumber, w.startColumn, p.lineNumber, w.endColumn); };
  L.registerCompletionItemProvider('python', { triggerCharacters: ['.'],
    async provideCompletionItems(m, p, _c, tok) {
      const j = await call('complete', m, at(p), sig(tok)), r = word(m, p);
      return { suggestions: (j?.items || []).map((it, i) => ({ label: it.label, kind: L.CompletionItemKind[KIND[it.kind] || 'Text'], insertText: it.insert || it.label, detail: it.detail, range: r, sortText: String(i).padStart(4, '0'), _m: m, _p: p })) };
    },
    async resolveCompletionItem(it, tok) { // documentation is fetched only for the highlighted item
      const j = it._m && await call('complete', it._m, { ...at(it._p), resolve: it.label }, sig(tok)); if (j?.doc) it.documentation = md(j.doc); return it;
    } });
  L.registerCompletionItemProvider('python', { provideCompletionItems(m, p) { // snippets work offline too
    const r = word(m, p); if (m.getValueInRange(rng(p.lineNumber, Math.max(1, r.startColumn - 1), p.lineNumber, r.startColumn)) === '.') return { suggestions: [] };
    return { suggestions: Object.entries(SNIP).map(([k, [d, b]]) => ({ label: k, kind: L.CompletionItemKind.Snippet, detail: d, insertText: b, insertTextRules: L.CompletionItemInsertTextRule.InsertAsSnippet, range: r, sortText: '9' + k })) };
  } });
  L.registerHoverProvider('python', { async provideHover(m, p, tok) {
    const j = await call('hover', m, at(p), sig(tok)), w = m.getWordAtPosition(p); if (!j?.head || !w) return null;
    return { range: rng(p.lineNumber, w.startColumn, p.lineNumber, w.endColumn), contents: [{ value: '```python\n' + j.head.replaceAll('```', "'''") + '\n```', isTrusted: false }, ...(j.doc ? [md(j.doc)] : [])] };
  } });
  L.registerSignatureHelpProvider('python', { signatureHelpTriggerCharacters: ['(', ','], signatureHelpRetriggerCharacters: [')'],
    async provideSignatureHelp(m, p, tok) {
      const j = await call('signature', m, at(p), sig(tok)); if (!j?.signatures?.length) return null;
      return { value: { activeSignature: 0, activeParameter: j.active || 0, signatures: j.signatures.map((g) => ({ label: g.label, documentation: g.doc ? md(g.doc) : undefined, parameters: g.params.every((q) => g.label.includes(q)) ? g.params.map((label) => ({ label })) : [] })) }, dispose() {} };
    } });
  const defs = new Map(); // read-only copies of definition targets (workspace files and qb sources) for the peek widget; never a second editable tab
  L.registerDefinitionProvider('python', { async provideDefinition(m, p, tok) {
    const j = await call('definition', m, at(p), sig(tok)), out = [];
    for (const l of j?.locations || []) {
      const uri = M.Uri.from({ scheme: 'qubit-def', path: '/' + l.path }); let dm = M.editor.getModel(uri);
      if (!dm) { dm = M.editor.createModel(l.source, 'python', uri); defs.set(l.path, dm); while (defs.size > 8) { const k = defs.keys().next().value; defs.get(k).dispose(); defs.delete(k); } } else if (dm.getValue() !== l.source) dm.setValue(l.source);
      out.push({ uri, range: rng(l.line, l.col, l.line, l.col + (l.name?.length || 1)) });
    }
    return out;
  } });
  M.editor.registerEditorOpener({ openCodeEditor(src, uri, sel) { // F12 on a workspace target opens its tab; qb sources stay a peek
    if (uri.scheme !== 'qubit-def') return false;
    const path = uri.path.slice(1);
    if (path.startsWith('qb/')) { src.getAction('editor.action.peekDefinition')?.run(); return true; }
    open(path).then(() => { if (sel) { const ln = sel.startLineNumber ?? sel.lineNumber; editor.setPosition({ lineNumber: ln, column: sel.startColumn ?? sel.column }); editor.revealLineInCenter(ln); } editor.focus(); }); return true;
  } });
  // Problems context menu support (items live in panelmenus.js): the menu reads rows and applies edits through this small surface
  const modelOf = (p) => { for (const t of tabs.values()) if (t.path === p) return t.model; }, fresh = (m) => st.get(m)?.ver === m.getVersionId();
  const fixAll = () => { let n = 0; for (const [m, s] of st) { if (!fresh(m)) continue; const ds = safeEdits(m, s); if (ds.length) { m.pushEditOperations([], ds.flatMap((x) => x.fix.edits.map((e) => ({ range: rng(e.line, e.col, e.end_line, e.end_col), text: e.text }))), () => null); n += ds.length; } } return n; };
  const problems = { pane, refresh: panel, rows: () => rows, cur: () => cur, select: (i) => { cur = i; mark(); }, go, model: modelOf, fresh, fixAll, errOnly: () => onlyErr, toggleErr: () => flt.click(), relint: () => { for (const m of st.keys()) lintNow(m); },
    fixable: () => [...st].reduce((n, [m, s]) => n + (fresh(m) ? safeEdits(m, s).length : 0), 0) };
  return { lintNow, beforeSave, problems };
}
