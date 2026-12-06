// Panel context menus (Q3): Console, Problems and the bottom tab bar (items for ctxmenu.js). Output menus live in results.js and reuse the text builders below.
// No imports: the pure builders (fence, traceback, noqa, Markdown) run under Node in tests; the DOM helpers arrive through initPanelMenus(deps). All user strings use textContent.
const CTX = 1; // lines of code above and below the problem line in "Copy for Claude"
export const lsGet = (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } };
export const lsSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* storage blocked */ } };
export const nlines = (s) => (s ? s.replace(/\n+$/, '').split('\n').length : 0);
export const isMenuKey = (e) => e.key === 'ContextMenu' || (e.key === 'F10' && e.shiftKey);
export const stripAnsi = (s) => s.replace(/\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g, '');
export const fence = (text, lang = '') => { const f = '`'.repeat(Math.max(2, ...[...text.matchAll(/`+/g)].map((m) => m[0].length)) + 1); return `${f}${lang}\n${text.replace(/\n+$/, '')}\n${f}`; }; // longer fence when the text holds backticks
export function bufferText(buf) { // xterm buffer -> plain text; wrapped rows are joined back into their logical line
  let out = ''; for (let i = 0; i < buf.length; i++) { const l = buf.getLine(i); out += (i && !l.isWrapped ? '\n' : '') + l.translateToString(!(i + 1 < buf.length && buf.getLine(i + 1).isWrapped)); }
  return out.replace(/\s+$/, '');
}
export function lastTraceback(text) { // newest traceback (with its "During handling..." chain) or bare SyntaxError-style block; '' when none
  const L = text.split('\n'), hdr = (l) => l.startsWith('Traceback (most recent call last):'), chain = /^(During handling of the above exception|The above exception was the direct cause)/;
  let s = L.map(hdr).lastIndexOf(true), e;
  if (s >= 0) {
    e = s + 1; while (e < L.length && /^\s/.test(L[e])) e++;
    while (e < L.length && L[e] !== '' && !hdr(L[e]) && !/^\[(exit|stopped|cell)/.test(L[e])) e++;
    for (;;) { let k = s - 1; while (k >= 0 && L[k] === '') k--; if (k < 0 || !chain.test(L[k])) break; const p = L.slice(0, k).map(hdr).lastIndexOf(true); if (p < 0) break; s = p; }
  } else {
    const x = L.map((l) => /^[\w.]*(Error|Exception)\b/.test(l)).lastIndexOf(true); if (x < 0) return '';
    for (s = x; s > 0 && /^\s/.test(L[s - 1]); s--); e = x + 1;
  }
  return L.slice(s, e).join('\n');
}
export const claudeRun = ({ path, code, stopped, text, sel }) => [`Script: ${path || '(unknown)'}`, `Exit code: ${stopped ? 'stopped by user' : code ?? 'unknown (still running?)'}`, sel ? 'Console output (selection):' : 'Console output:', fence(text, 'text')].join('\n');
export const probLine = ({ d, p }) => `${p}:${d.line}:${d.col} ${d.code} ${d.message}`;
export function probClaude({ d, p }, lines) { // lines: [{n, text}] around the problem; the problem line is marked with ">"
  const w = String(Math.max(...lines.map((c) => c.n))).length;
  return `Ruff ${d.code} (${d.sev}) at ${p}:${d.line}:${d.col}\n${d.message}\n\n` + fence(lines.map((c) => `${String(c.n).padStart(w)} ${c.n === d.line ? '>' : '|'} ${c.text}`).join('\n'), 'python');
}
export function addNoqa(line, code) { // new text for the line, or null (not suppressible, or already suppressed)
  if (!/^[A-Z]{1,5}\d{1,4}$/.test(code) || code === 'E999') return null; // E999 (syntax error) cannot be silenced by noqa
  const m = /(#\s*noqa\s*:\s*)([A-Za-z]+\d+(?:[\s,]+[A-Za-z]+\d+)*)/i.exec(line);
  if (m) return m[2].split(/[\s,]+/).map((c) => c.toUpperCase()).includes(code) ? null : line.slice(0, m.index + m[0].length) + ', ' + code + line.slice(m.index + m[0].length);
  if (/#\s*noqa\b/i.test(line)) return null; // blanket noqa already silences everything
  return line.replace(/\s+$/, '') + '  # noqa: ' + code;
}
export const mdTable = (head, rows) => { const e = (x) => String(x ?? '').replace(/\|/g, '\\|').replace(/\r?\n/g, ' '); return [`| ${head.map(e).join(' | ')} |`, `| ${head.map(() => '---').join(' | ')} |`, ...rows.map((r) => `| ${r.map(e).join(' | ')} |`)].join('\n'); };
export function summaryMd({ run, path, cards }) { // cards: [{kind, title, md?}]; cards without md (charts) become a title list
  const out = [`# Qubit run${run ? ' #' + run : ''}${path ? ': ' + path : ''}`], charts = cards.filter((c) => !c.md);
  for (const c of cards) if (c.md) out.push(`## ${c.title || c.kind}\n\n${c.md}`);
  if (charts.length) out.push('## Charts\n\n' + charts.map((c) => `- ${c.title || '(untitled)'} (${c.kind})`).join('\n'));
  if (out.length === 1) out.push('_No results._');
  return out.join('\n\n');
}

export function initPanelMenus(d) {
  const { bindContext, h, ic, C, toast, term } = d;
  const copy = async (text, what = '') => {
    try { await navigator.clipboard.writeText(text); } catch { // insecure origin / permission denied: legacy copy
      const back = document.activeElement, t = h('textarea', { value: text }); document.body.append(t); t.select(); const ok = document.execCommand('copy'); t.remove(); back?.focus?.(); if (!ok) return toast('Clipboard blocked by the browser');
    }
    const n = nlines(text); toast(`Copied ${what || `${n} line${n === 1 ? '' : 's'}`}`, 'ok');
  };
  const download = (text, name) => { const a = h('a', { href: URL.createObjectURL(new Blob([text], { type: 'text/plain' })), download: name }); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1e4); };
  function finder(host, t, label) { // Find bar over an xterm pane (@xterm/addon-search); null when the addon is not installed
    if (!window.SearchAddon) return null;
    const add = new window.SearchAddon.SearchAddon(); t.loadAddon(add); let bar;
    const dec = () => ({ matchBorder: C('amber'), matchOverviewRuler: C('amber'), activeMatchBackground: C('accent'), activeMatchBorder: C('accent'), activeMatchColorOverviewRuler: C('accent') });
    const build = () => {
      const inp = h('input', { type: 'search', placeholder: 'Find', ariaLabel: 'Find in ' + label, spellcheck: false, autocomplete: 'off' }), n = h('span', { className: 'fcount', role: 'status' });
      const go = (dir, inc) => { if (!inp.value) { add.clearDecorations(); n.textContent = ''; return; } n.textContent = (dir > 0 ? add.findNext(inp.value, { decorations: dec(), incremental: inc }) : add.findPrevious(inp.value, { decorations: dec() })) ? n.textContent : 'No results'; };
      const btn = (icon, name, fn) => h('button', { className: 'ib', type: 'button', title: name, ariaLabel: name, onclick: fn }, ic(...icon));
      const close = () => { bar.hidden = true; add.clearDecorations(); t.focus(); };
      add.onDidChangeResults?.((r) => { n.textContent = r.resultCount > 0 ? `${r.resultIndex + 1}/${r.resultCount > 999 ? '999+' : r.resultCount}` : inp.value ? 'No results' : ''; });
      inp.oninput = () => go(1, true); inp.onkeydown = (e) => { e.stopPropagation(); if (e.key === 'Enter') { e.preventDefault(); go(e.shiftKey ? -1 : 1); } else if (e.key === 'Escape') { e.preventDefault(); close(); } };
      bar = h('div', { className: 'findbar', role: 'search' }, inp, n, btn(['chev', 'rot270'], 'Previous match (Shift+Enter)', () => go(-1)), btn(['chev', 'rot90'], 'Next match (Enter)', () => go(1)), btn(['x'], 'Close find (Esc)', close)); bar.inp = inp; host.append(bar);
    };
    return { open() { if (!bar) build(); bar.hidden = false; bar.inp.focus(); bar.inp.select(); if (bar.inp.value) bar.inp.dispatchEvent(new Event('input')); } };
  }
  const fcon = finder(d.$('#p-console'), term, 'console');
  term.attachCustomKeyEventHandler((e) => !isMenuKey(e)); // xterm would swallow Shift+F10 / Menu: let it bubble to bindContext

  // ---- Console (read-only xterm) ----
  const text = () => bufferText(term.buffer.active), name = () => (d.lastRun().path || 'output').split('/').pop().replace(/\.py$/, '').replace(/[^\w.-]+/g, '_');
  bindContext(d.$('#p-console'), () => {
    const sel = term.getSelection(), all = text(), run = d.lastRun(), err = lastTraceback(all);
    return [
      { label: 'Copy', disabled: !sel, onClick: () => copy(sel) }, { label: 'Copy All', disabled: !all, onClick: () => copy(all) }, { label: 'Select All', disabled: !all, onClick: () => term.selectAll() }, { label: 'Clear', disabled: !all, onClick: d.clear }, { sep: true },
      { label: 'Find...', disabled: !fcon, onClick: () => fcon.open() }, { label: 'Save Output As...', disabled: !all, onClick: () => { download(all + '\n', `console-${name()}.txt`); toast('Saved console output', 'ok'); } },
      { label: 'Auto-scroll', checked: d.auto.get(), onClick: () => d.auto.set(!d.auto.get()) }, { label: 'Scroll to Top', onClick: () => term.scrollToTop() }, { label: 'Scroll to Bottom', onClick: () => term.scrollToBottom() }, { sep: true },
      { label: 'Copy Last Error', disabled: !err, onClick: () => copy(err) }, { label: 'Copy for Claude', disabled: !all, onClick: () => copy(claudeRun({ ...run, text: sel || all, sel: !!sel })) },
    ];
  });

  // ---- Problems (lang.js Problems list; P = initLang().problems) ----
  const P = d.problems;
  const ctxOf = (x) => { const m = P.model(x.p), n = m ? m.getLineCount() : 0, out = []; for (let i = Math.max(1, x.d.line - CTX); i <= Math.min(n, x.d.line + CTX); i++) out.push({ n: i, text: m.getLineContent(i) }); return out.length ? out : [{ n: x.d.line, text: '' }]; };
  const claude = (x) => probClaude(x, ctxOf(x));
  function fixOne(x) {
    const m = P.model(x.p); if (!m || !P.fresh(m)) { P.relint(); return toast('Problems were out of date: re-linting. Try again in a moment.', 'info'); }
    m.pushEditOperations([], x.d.fix.edits.map((e) => ({ range: { startLineNumber: e.line, startColumn: e.col, endLineNumber: e.end_line, endColumn: e.end_col }, text: e.text })), () => null); toast('Applied: ' + x.d.fix.message, 'ok');
  }
  function disable(x) {
    const m = P.model(x.p); if (!m) return; const nl = addNoqa(m.getLineContent(x.d.line), x.d.code); if (nl === null) return toast(`${x.d.code} cannot be disabled on this line (already suppressed or not suppressible)`, 'info');
    m.pushEditOperations([], [{ range: { startLineNumber: x.d.line, startColumn: 1, endLineNumber: x.d.line, endColumn: m.getLineMaxColumn(x.d.line) }, text: nl }], () => null); toast(`Added # noqa: ${x.d.code}`, 'ok');
  }
  const rowItems = (x, i) => [
    { label: 'Go to Problem', hint: 'Enter', onClick: () => P.go(i) },
    { label: x.d.fix ? 'Quick Fix: ' + x.d.fix.message + (x.d.fix.safe ? '' : ' (unsafe)') : 'Quick Fix', disabled: !x.d.fix, onClick: () => fixOne(x) },
    { label: 'Disable Rule on This Line', hint: '# noqa: ' + x.d.code, disabled: !addNoqa('', x.d.code || ''), onClick: () => disable(x) }, { sep: true },
    { label: 'Copy Message', onClick: () => copy(x.d.message) }, { label: 'Copy as path:line:col code message', onClick: () => copy(probLine(x)) }, { label: 'Copy for Claude', onClick: () => copy(claude(x)) },
  ];
  const panelItems = () => { const rows = P.rows(), n = P.fixable(), cap = rows.slice(0, 50); return [
    { label: 'Copy All', disabled: !rows.length, onClick: () => copy(rows.map(probLine).join('\n')) },
    { label: 'Copy All for Claude', disabled: !rows.length, onClick: () => copy(cap.map(claude).join('\n\n') + (rows.length > cap.length ? `\n\n(+${rows.length - cap.length} more problems not shown)` : '')) }, { sep: true },
    { label: n ? `Fix All Auto-fixable (${n})` : 'Fix All Auto-fixable', disabled: !n, onClick: () => toast(`Fixed ${P.fixAll()} problem(s)`, 'ok') },
    { label: 'Errors Only', checked: P.errOnly(), onClick: () => P.toggleErr() }, { label: 'Re-lint', onClick: () => { P.relint(); toast('Linting open files', 'info'); } },
  ]; };
  bindContext(P.pane, (e) => {
    const row = e.target.closest?.('.prow'), i = row ? [...row.parentNode.children].indexOf(row) : e.type === 'keydown' && P.rows().length && !e.target.closest('.ptool') ? P.cur() : -1, x = P.rows()[i];
    if (!x) return panelItems();
    P.select(i); return e.type === 'keydown' ? [...rowItems(x, i), { sep: true }, ...panelItems()] : rowItems(x, i); // keyboard users cannot reach the empty area, so their menu carries the panel group too
  });
  return { copy, download, finder };
}
