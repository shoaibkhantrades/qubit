// Qubit frontend: vanilla ES module, no build step. Talks to /api/* and /ws with a per-session token.
// Sections: helpers/icons | dialog, toast, menu | layout | console | Monaco | tabs/files | explorer | run/stop | boot
import { mount } from '/static/results.js';
import { initLang } from '/static/lang.js';
import { initCells } from '/static/cells.js';
import { $, h, C, ic, toast, ask, menu } from '/static/ui.js';
import { ctxMenu, bindContext } from '/static/ctxmenu.js';
import { initEditorOptions } from '/static/editopts.js';
import { initTabs } from '/static/tabs.js';
import { initPanelMenus, lsGet, lsSet } from '/static/panelmenus.js';
import { api as pfetch, withProject, loadProjects, initProjectBar, getActive, getUi, hasUi, trackModel, state as pstate } from '/static/projects.js';
import { initWelcome } from '/static/welcome.js';
if (!window.Terminal || !window.FitAddon || !window.require) {
  document.body.innerHTML = '<pre class="fatal">Frontend libraries are missing.\nRun:  uv run qubit assets   (or: bash install.sh)\nThen reload this page.</pre>';
  throw new Error('vendor libraries missing');
}
const TOKEN = $('meta[name=qubit-token]').content;
await loadProjects(); await initProjectBar(); // active project id (server-remembered, else "default") must be known before the first scoped request / WebSocket
const root = document.documentElement;
const bc = new BroadcastChannel('qubit-results'); // live mirror for the pop-out Output window (same origin only)

const MOD = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘' : 'Ctrl', ALT = MOD === '⌘' ? '⌥' : 'Alt';
const keys = (t) => t.replace('Mod', MOD).replace('Alt', ALT);
for (const e of document.querySelectorAll('i[data-i]')) e.replaceWith(ic(e.dataset.i, e.className));
for (const e of document.querySelectorAll('[data-k]')) e.textContent = keys(e.dataset.k);
for (const e of document.querySelectorAll('[title*=Mod],[title*=Alt]')) e.title = keys(e.title);

async function api(url, method = 'GET', body, pid) { // pid: the project the caller worked under (default: the active one)
  const r = await pfetch(url, { method, headers: { 'X-Qubit-Token': TOKEN, ...(body ? { 'Content-Type': 'application/json' } : {}) }, body: body && JSON.stringify(body) }, pid);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(j.detail || j.error || r.statusText), { status: r.status });
  return j;
}

const guard = (fn) => async (...a) => { try { return await fn(...a); } catch (e) { if (!e.stale) toast(e.message); } }; // stale = a response that arrived after a project switch: dropped silently
const dlg = $('#dlg'), ctx = $('#ctx');

// ---- layout: resizable + collapsible panels (Explorer left, panel bottom, Output right), persisted in localStorage ----
const LK = 'qubit.layout.v3', VARS = { '--explorer-w': '240px', '--results-w': '380px', '--bottom-h': '260px' };
const read = (k) => { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } };
const stored = read(LK) || read('qubit.layout.v2') || {}; // v2 held sizes only
try { localStorage.removeItem('qubit.studio'); } catch { /* storage blocked */ } // Studio mode was removed: drop its saved settings (safe to delete this line after a few releases)
const PN = { explorer: { v: '--explorer-w', el: '#explorer', label: 'Explorer', key: 'Mod+B' }, bottom: { v: '--bottom-h', el: '#bottom', label: 'panel', key: 'Mod+J' }, results: { v: '--results-w', el: '#results', label: 'Output', key: 'Mod+Alt+B' } };
const off = new Set((Array.isArray(stored.off) ? stored.off : []).filter((k) => PN[k])); // collapsed panels
for (const [k, v] of Object.entries(VARS)) root.style.setProperty(k, /^\d+(\.\d+)?px$/.test(stored[k]) ? stored[k] : v);
const saveLayout = () => { try { localStorage.setItem(LK, JSON.stringify({ ...Object.fromEntries(Object.keys(VARS).map((k) => [k, root.style.getPropertyValue(k)])), off: [...off] })); } catch { /* storage blocked */ } };
const px = (v) => parseFloat(getComputedStyle(root).getPropertyValue(v));
function resize(s, size) { // keep the editor column >= 300px wide / 140px tall
  const v = s.dataset.var, x = s.dataset.axis === 'x', other = (k) => (off.has(k) ? px('--rail') : px(PN[k].v));
  const max = x ? innerWidth - other(v === '--explorer-w' ? 'results' : 'explorer') - 302 : innerHeight - px('--top-h') - px('--status-h') - 34 - 141;
  root.style.setProperty(v, Math.max(v === '--bottom-h' ? 100 : 160, Math.min(max, size)) + 'px');
}
let animT = 0;
function applyLayout(anim) { // `off` -> #app[data-off] (grid tracks), .off on panel + splitter, toggle buttons
  const app = $('#app'); clearTimeout(animT);
  if (anim) { app.classList.add('anim'); animT = setTimeout(() => app.classList.remove('anim'), 250); }
  app.dataset.off = [...off].join(' ');
  for (const [k, p] of Object.entries(PN)) {
    const hid = off.has(k), sp = document.querySelector(`.split[data-var="${p.v}"]`), b = $('#lay-' + k);
    $(p.el).classList.toggle('off', hid); sp.classList.toggle('off', hid); sp.tabIndex = hid ? -1 : 0; sp.setAttribute('aria-hidden', hid);
    b.setAttribute('aria-pressed', !hid); b.title = keys(`${hid ? 'Show' : 'Hide'} ${p.label} (${p.key})`);
  }
  $('#hide-bottom').title = $('#lay-bottom').title;
  saveLayout();
}
function togglePanel(k, hide = !off.has(k)) {
  if (hide === off.has(k)) return;
  const had = $(PN[k].el).contains(document.activeElement);
  if (k === 'results' && hide && $('#results').classList.contains('full')) $('#full').click(); // leave fullscreen first
  hide ? off.add(k) : off.delete(k); applyLayout(true);
  if (hide && had) editor.focus(); else if (!hide && k === 'explorer') $('#tree').focus();
}
for (const k of Object.keys(PN)) { $('#lay-' + k).onclick = () => togglePanel(k); $('#hide-' + k).onclick = () => togglePanel(k); const r = $('#rail-' + k); if (r) r.onclick = () => togglePanel(k, false); }
for (const s of document.querySelectorAll('.split')) {
  const v = s.dataset.var, ax = s.dataset.axis === 'x' ? 'clientX' : 'clientY', sign = +s.dataset.sign, key = Object.keys(PN).find((k) => PN[k].v === v), min = v === '--bottom-h' ? 100 : 160;
  const end = () => { s.onpointermove = s.onpointerup = null; s.classList.remove('drag'); document.body.classList.remove('dragging'); saveLayout(); };
  s.onpointerdown = (e) => {
    const start = e[ax], size = px(v);
    s.setPointerCapture(e.pointerId); s.classList.add('drag'); document.body.classList.add('dragging');
    s.onpointermove = (ev) => { const raw = size + sign * (ev[ax] - start); if (raw < min - 50) { root.style.setProperty(v, size + 'px'); end(); togglePanel(key, true); } else resize(s, raw); }; // dragged past the minimum: snap shut, remembering the size from before the drag (like VS Code)
    s.onpointerup = end;
  };
  s.ondblclick = () => { root.style.setProperty(v, VARS[v]); saveLayout(); };
  s.onkeydown = (e) => { // arrow keys resize toward the arrow's direction
    const d = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key]; if (!d) return;
    e.preventDefault(); resize(s, px(v) + sign * d * 16); saveLayout();
  };
}
const clampAll = () => document.querySelectorAll('.split').forEach((s) => resize(s, px(s.dataset.var)));
clampAll(); applyLayout(false); addEventListener('resize', clampAll); // stored/dragged sizes never squeeze the editor below its minimum
$('#full').onclick = () => {
  const f = $('#results').classList.toggle('full'), b = $('#full');
  b.replaceChildren(ic(f ? 'shrink' : 'expand')); b.title = f ? 'Exit fullscreen (Esc)' : 'Fullscreen (Esc to exit)'; b.setAttribute('aria-pressed', f);
};
addEventListener('keydown', (e) => { if (e.key === 'Escape' && $('#results').classList.contains('full') && !document.querySelector('dialog[open]') && ctx.hidden) $('#full').click(); });

// ---- console (xterm.js, read-only); colours come from the --a0..--a15 tokens ----
const MONO = C('mono');
await Promise.all(['400 13px "JetBrains Mono"', '500 13px "JetBrains Mono"', '400 13px Inter', '500 13px Inter', '700 16px "Space Grotesk"'].map((f) => document.fonts.load(f))).catch(() => {}); // vendored fonts must be ready before xterm/Monaco measure glyphs
const ANSI = ['black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white', 'brightBlack', 'brightRed', 'brightGreen', 'brightYellow', 'brightBlue', 'brightMagenta', 'brightCyan', 'brightWhite'];
const termTheme = () => ({ background: C('ink'), foreground: C('text'), selectionBackground: C('accent') + '55', cursor: C('ink'), ...Object.fromEntries(ANSI.map((k, i) => [k, C('a' + i)])) });
let buf = '', raf = 0;
const term = new Terminal({ disableStdin: true, allowProposedApi: true, rightClickSelectsWord: false, convertEol: true, scrollback: 100000, fontFamily: MONO, fontSize: 13, fontWeight: '400', fontWeightBold: '500', lineHeight: 1.25, cursorBlink: false, minimumContrastRatio: 4.5, theme: termTheme() });
const fit = new FitAddon.FitAddon();
term.loadAddon(fit);
term.open($('#p-console'));
const resetTerm = () => { buf = ''; term.reset(); term.write('\x1b[?25l'); };
resetTerm();
new ResizeObserver(() => { try { fit.fit(); term.refresh(0, term.rows - 1); } catch { /* pane hidden */ } }).observe($('#p-console')); // refresh: xterm can stay blank after its pane was display:none
let autoScroll = lsGet('qubit.con.autoscroll', true); // the active project's lastRun {path, code, stopped} (console menu: Copy for Claude) is getUi(curPid).run.last
// Step 1.4c-2: every project keeps its own console text in ui[pid].consoleBuffer (rendered entries, newest last, at most CON_MAX lines); xterm only shows the active project's
const CON_MAX = 5000, nl = (s) => { let n = 0; for (let i = s.indexOf('\n'); i >= 0; i = s.indexOf('\n', i + 1)) n++; return n; };
function conPush(pid, s) {
  const u = getUi(pid); u.consoleBuffer.push(s); u.conLines += nl(s);
  while (u.conLines > CON_MAX && u.consoleBuffer.length > 1) u.conLines -= nl(u.consoleBuffer.shift()); // drop the oldest entries
  if (u.conLines > CON_MAX) { u.consoleBuffer[0] = u.consoleBuffer[0].split('\n').slice(-CON_MAX - 1).join('\n'); u.conLines = CON_MAX; } // one huge entry
}
const conClear = (pid) => { const u = getUi(pid); u.consoleBuffer = []; u.conLines = 0; };
function renderCon() { const u = getUi(curPid); resetTerm(); if (u.consoleBuffer.length) term.write(u.consoleBuffer.join('')); $('#con-empty').hidden = !!u.consoleBuffer.length; } // reset first: no flash of the previous project's lines
const out = (s, pid = curPid) => { conPush(pid, s); if (pid !== curPid) return; $('#con-empty').hidden = true; buf += s; raf ||= requestAnimationFrame(() => { const y = term.buffer.active.viewportY, t = buf; buf = ''; raf = 0; term.write(t, () => { if (!autoScroll) term.scrollToLine(y); }); }); };
$('#clear').onclick = () => { conClear(curPid); resetTerm(); $('#con-empty').hidden = false; }; // only the active project's buffer
$('#copy').onclick = guard(async () => {
  let text = term.getSelection();
  if (!text) { const b = term.buffer.active, lines = []; for (let i = 0; i < b.length; i++) lines.push(b.getLine(i).translateToString(true)); text = lines.join('\n').trimEnd(); }
  if (!text) return toast('Console is empty', 'info');
  await navigator.clipboard.writeText(text); toast('Console copied', 'ok');
});
const btabs = [...$('#btabs').querySelectorAll('[data-p]')];
function showPane(b) {
  for (const t of btabs) { const on = t === b; t.classList.toggle('on', on); t.setAttribute('aria-selected', on); t.tabIndex = on ? 0 : -1; $('#p-' + t.dataset.p).hidden = !on; }
  $('#con-acts').hidden = b.dataset.p !== 'console'; $('#term-acts').hidden = b.dataset.p !== 'terminal';
  if (b.dataset.p === 'terminal') termShow(curPid);
}
// ---- terminal (Phase 7b; per project since Step 1.4c-3): one xterm + /ws/term socket per project in ui[pid].term, created on the first Terminal-tab visit; hidden (never disposed) while another project is active ----
const terms = new Set(); // every terminal ever created (theme changes); disposed ones are pruned by container.isConnected
const shTheme = () => ({ ...termTheme(), cursor: C('accent'), cursorAccent: C('ink') });
const termPaneOn = () => !$('#p-terminal').hidden;
function termMake(pid) {
  const container = document.createElement('div'); container.className = 'term-host'; container.style.cssText = 'width:100%;height:100%'; $('#p-terminal').append(container);
  const xterm = new Terminal({ cursorBlink: true, allowProposedApi: true, rightClickSelectsWord: false, scrollback: 10000, fontFamily: MONO, fontSize: 13, fontWeight: '400', fontWeightBold: '500', lineHeight: 1.2, minimumContrastRatio: 4.5, theme: shTheme() });
  const fit = new FitAddon.FitAddon(); xterm.loadAddon(fit); xterm.open(container);
  const t = { xterm, fit, socket: null, container, st: 'idle', ro: null }; // st: idle | conn | live | dead
  xterm.attachCustomKeyEventHandler((e) => { // Ctrl+C copies a selection (else ^C goes to the shell); Ctrl+V / Ctrl+Shift+V = native paste event
    if (e.type !== 'keydown' || !(e.ctrlKey || e.metaKey) || e.altKey) return true;
    const k = e.key.toLowerCase();
    if (k === 'c' && (e.shiftKey || xterm.hasSelection())) { navigator.clipboard.writeText(xterm.getSelection()).catch(() => {}); xterm.clearSelection(); e.preventDefault(); return false; }
    return k !== 'v';
  });
  xterm.onData((d) => { if (t.st === 'live') t.socket.send(JSON.stringify({ type: 'input', data: d })); else if (t.st === 'dead' && d.includes('\r')) termStart(pid, t, true); }); // Enter after exit = new shell (same xterm); ignored while connecting: no duplicate sockets
  xterm.onResize(({ cols, rows }) => t.st === 'live' && t.socket.send(JSON.stringify({ type: 'resize', cols, rows })));
  t.ro = new ResizeObserver(() => { if (t.container.style.display !== 'none' && termPaneOn()) try { fit.fit(); xterm.refresh(0, xterm.rows - 1); } catch { /* hidden */ } }); t.ro.observe(container);
  terms.add(t); return t;
}
function termStart(pid, t, fresh) { // (re)connect this project's shell; output is routed by the socket's own pid/terminal, never by the active project
  if (t.socket) { if (!fresh && t.st !== 'dead') return; const o = t.socket; o.onopen = o.onmessage = o.onclose = null; try { o.close(); } catch { /* closed */ } t.socket = null; } // closing the socket kills the old shell tree server-side
  if (fresh) t.xterm.reset();
  try { t.fit.fit(); } catch { /* hidden */ }
  t.st = 'conn';
  const w = t.socket = new WebSocket(withProject(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/term?token=${TOKEN}&cols=${t.xterm.cols}&rows=${t.xterm.rows}`, pid));
  const dead = (s) => { if (t.socket !== w || t.st === 'dead') return; t.st = 'dead'; t.xterm.write(`\r\n\x1b[2m[${s}] press Enter to restart\x1b[0m\r\n`); };
  w.onopen = () => { if (t.socket === w) t.st = 'live'; };
  w.onmessage = (e) => { const m = JSON.parse(e.data); if (m.type === 'output') t.xterm.write(m.data); else if (m.type === 'exit') dead('process exited'); else if (m.type === 'error') t.xterm.write(`\x1b[91m${m.message}\x1b[0m\r\n`); };
  w.onclose = () => dead('connection closed');
}
function termShow(pid) { // the Terminal tab is (becoming) visible for pid: create lazily, show its container, fit + tell the shell
  const u = getUi(pid), t = u.term ||= termMake(pid);
  for (const el of $('#p-terminal').children) el.style.display = el === t.container ? '' : 'none';
  if (!t.socket) termStart(pid, t);
  try { t.fit.fit(); } catch { /* hidden */ }
  if (t.st === 'live') t.socket.send(JSON.stringify({ type: 'resize', cols: t.xterm.cols, rows: t.xterm.rows }));
  return t;
}
$('#term-new').onclick = () => { const t = termShow(curPid); termStart(curPid, t, true); t.xterm.focus(); };
btabs.forEach((b) => { b.onclick = () => { showPane(b); togglePanel('bottom', false); if (b.dataset.p === 'terminal') requestAnimationFrame(() => getUi(curPid).term?.xterm.focus()); }; }); // clicking a tab of the minimised panel opens it
$('#btabs').onkeydown = (e) => { const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key], i = btabs.indexOf(document.activeElement); if (d && i >= 0) { const b = btabs[(i + d + btabs.length) % btabs.length]; b.focus(); showPane(b); } };

// ---- Monaco: theme built from the same tokens ----
await new Promise((res) => { require.config({ paths: { vs: '/vendor/monaco-editor/min/vs' } }); require(['vs/editor/editor.main'], res); });
const rule = (token, k, fontStyle) => ({ token, foreground: C(k).slice(1), ...(fontStyle && { fontStyle }) });
const defineTheme = (name) => monaco.editor.defineTheme(name, {
  base: C('monaco-base'), inherit: true,
  rules: [rule('keyword', 'syn-kw'), rule('string', 'syn-str'), rule('string.escape', 'syn-str'), rule('number', 'syn-num'), rule('comment', 'syn-com', 'italic'), rule('tag', 'syn-dec'), rule('identifier', 'text'),
    rule('delimiter', 'dim'), rule('string.key.json', 'syn-key'), rule('string.value.json', 'syn-str'), rule('keyword.json', 'syn-kw'), rule('type', 'syn-key')],
  colors: {
    'editor.background': C('bg'), 'editor.foreground': C('text'), 'editorGutter.background': C('bg'), 'editor.lineHighlightBackground': C('hover') + '80', 'editor.lineHighlightBorder': '#0000',
    'editor.selectionBackground': C('accent') + '40', 'editor.inactiveSelectionBackground': C('accent') + '22', 'editor.selectionHighlightBackground': C('accent') + '1f', 'editor.wordHighlightBackground': C('accent') + '1f',
    'editorCursor.foreground': C('accent'), 'editorLineNumber.foreground': C('syn-com'), 'editorLineNumber.activeForeground': C('text'), 'editorIndentGuide.background1': C('line'), 'editorIndentGuide.activeBackground1': C('line2'),
    'editorBracketHighlight.foreground1': C('accent'), 'editorBracketHighlight.foreground2': C('syn-num'), 'editorBracketHighlight.foreground3': C('syn-kw'), 'editorBracketHighlight.unexpectedBracket.foreground': C('loss'),
    'editorBracketMatch.background': C('accent') + '26', 'editorBracketMatch.border': C('accent') + '80', 'editorWhitespace.foreground': C('line2'),
    'editorWidget.background': C('raised'), 'editorWidget.border': C('line2'), 'editorSuggestWidget.selectedBackground': C('hover'), 'editorHoverWidget.background': C('raised'), 'editorHoverWidget.border': C('line2'),
    'input.background': C('ink'), 'focusBorder': C('accent'), 'list.hoverBackground': C('hover'), 'list.activeSelectionBackground': C('hover'), 'scrollbarSlider.background': C('line2') + '80', 'scrollbarSlider.hoverBackground': C('line2'),
    'minimap.background': C('bg'), 'editorOverviewRuler.border': '#0000', 'editorError.foreground': C('loss'), 'editorWarning.foreground': C('amber'), 'editorInfo.foreground': C('dim'), 'editorLightBulb.foreground': C('amber'), 'editorLightBulbAutoFix.foreground': C('accent'), 'editorUnnecessaryCode.opacity': C('text') + '99',
    'editorSuggestWidget.foreground': C('text'), 'editorSuggestWidget.highlightForeground': C('accent'), 'editorSuggestWidget.selectedForeground': C('text'), 'editorHoverWidget.foreground': C('text'),
    'peekView.border': C('accent'), 'peekViewEditor.background': C('bg'), 'peekViewEditorGutter.background': C('bg'), 'peekViewResult.background': C('panel'), 'peekViewResult.selectionBackground': C('hover'), 'peekViewTitle.background': C('raised'), 'peekViewEditor.matchHighlightBackground': C('accent') + '40',
  },
}) || name;
const editor = monaco.editor.create($('#editor'), {
  model: null, theme: (defineTheme('qubit-' + root.dataset.theme), 'qubit-' + root.dataset.theme), automaticLayout: true, fontFamily: MONO, fontSize: 13.5, lineHeight: 21, fontLigatures: false, minimap: { enabled: false }, scrollBeyondLastLine: false,
  tabSize: 4, insertSpaces: true, renderWhitespace: 'selection', cursorWidth: 2, cursorBlinking: 'smooth', cursorSmoothCaretAnimation: 'off', renderLineHighlight: 'line', padding: { top: 10, bottom: 10 },
  guides: { bracketPairs: 'active', indentation: true }, bracketPairColorization: { enabled: true }, overviewRulerBorder: false, smoothScrolling: true, scrollbar: { verticalScrollbarSize: 10, horizontalScrollbarSize: 10 },
});
editor.onDidChangeCursorPosition((e) => { $('#st-pos').textContent = `Ln ${e.position.lineNumber}, Col ${e.position.column}`; persistUi(); });
editor.onDidScrollChange(() => persistUi());
editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => saveActive());
editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter, () => runCurrent());
editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Period, () => stopRun());
addEventListener('keydown', (e) => { // global shortcuts: capture phase, so Monaco (focused editor) can never swallow them; Alt-based ones avoid browser-reserved Ctrl+N/W
  if (document.querySelector('dialog[open]') || e.isComposing) return; // any modal (confirm dialog, chart dialog)
  const mod = e.ctrlKey || e.metaKey, alt = e.altKey && !mod, k = e.key.toLowerCase();
  const is = (code, ch) => e.code === code || k === ch; // e.code is layout-independent; e.key fallback covers odd layouts
  const act = mod && k === 's' ? saveActive : mod && !e.shiftKey && e.key === 'Enter' ? runCurrent : mod && e.key === '.' ? stopRun
    : mod && !e.shiftKey && !e.altKey && is('KeyB', 'b') ? () => togglePanel('explorer') : mod && !e.shiftKey && !e.altKey && is('KeyJ', 'j') ? () => togglePanel('bottom') : mod && !e.shiftKey && e.altKey && is('KeyB', 'b') ? () => togglePanel('results')
    : alt && is('KeyN', 'n') ? create(e.shiftKey) : alt && !e.shiftKey && is('KeyW', 'w') ? () => closeTab(active)
    : alt && e.shiftKey && is('KeyT', 't') ? () => T.reopen() : alt && !e.shiftKey && is('BracketLeft', '[') ? () => T.step(-1) : alt && !e.shiftKey && is('BracketRight', ']') ? () => T.step(1)
    : alt && !e.shiftKey && /^Digit[1-9]$/.test(e.code) ? () => T.jump(+e.code.slice(5)) : alt && e.shiftKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight') ? () => T.move(active, e.key === 'ArrowLeft' ? -1 : 1)
    : alt && !e.shiftKey && is('KeyU', 'u') ? newUntitled
    : alt && !e.shiftKey && is('KeyZ', 'z') ? () => eo.toggleWrap() : alt && is('Equal', '=') ? () => eo.step(1) : alt && is('Minus', '-') ? () => eo.step(-1) : null; // word wrap, editor font size
  if (act) { e.preventDefault(); e.stopPropagation(); act(); }
}, true);

// ---- theme: dark (primary) / light; tokens switch via <html data-theme>, then Monaco + xterm are rebuilt from them ----
let results; // results viewer, mounted in the run section (applyTheme runs once before that)
function applyTheme(mode) {
  root.dataset.theme = mode;
  try { localStorage.setItem('qubit.theme', mode); } catch { /* storage blocked */ }
  const b = $('#theme'); b.replaceChildren(ic(mode === 'dark' ? 'sun' : 'moon')); b.title = b.ariaLabel = `Switch to ${mode === 'dark' ? 'light' : 'dark'} mode`;
  term.options.theme = termTheme(); for (const t of terms) { if (!t.container.isConnected) terms.delete(t); else t.xterm.options.theme = shTheme(); } defineTheme('qubit-' + mode); monaco.editor.setTheme('qubit-' + mode); results?.theme(); bc.postMessage({ t: 'theme', mode });
}
$('#theme').onclick = () => applyTheme(root.dataset.theme === 'dark' ? 'light' : 'dark');
applyTheme(root.dataset.theme);

// ---- tabs / files ----
const tabs = new Map(); // path -> {path, model, savedVer, dirty, view}
let active = null, sel = { path: '', dir: true }, nodes = [], flat = [], loaded = false;
let picked = new Set(), anchor = '', clip = null; // explorer multi-selection, range anchor, clipboard {mode:'copy'|'cut', paths}
const expanded = new Set((() => { try { return JSON.parse(localStorage.getItem('qubit.expanded')) || ['examples']; } catch { return ['examples']; } })());
let savedX = '';
const dirname = (p) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '');
const join = (d, n) => (d ? d + '/' + n : n);
const under = (p, base) => p === base || p.startsWith(base + '/');
const ext = (p) => p.split('.').pop().toLowerCase();
const langOf = (p) => ({ py: 'python', json: 'json', md: 'markdown', yaml: 'yaml', yml: 'yaml', js: 'javascript', html: 'html', css: 'css', sh: 'shell' })[ext(p)] || 'plaintext';
const LANG_NAME = { python: 'Python', json: 'JSON', markdown: 'Markdown', yaml: 'YAML', javascript: 'JavaScript', html: 'HTML', css: 'CSS', shell: 'Shell', plaintext: 'Plain text' };
const kind = (n) => (n.dir ? 'dir' : ({ yml: 'yaml', txt: 'txt' }[ext(n.name)] || ext(n.name)));
const fileIcon = (n) => ic(n.dir ? 'folder' : { py: 'code', js: 'code', html: 'code', css: 'code', sh: 'code', md: 'text', txt: 'text', json: 'text', yaml: 'text', yml: 'text' }[ext(n.name)] || 'file', 'ft-' + kind(n));

let xch = null, wsId = ''; // external-change watcher (extchange.js); workspace id from /api/health keys the saved tabs
// ---- per-project UI (Step 1.4c-1): ui[pid] (projects.js) parks a project's tabs / active file / expanded folders / view states while another project is shown ----
let curPid = getActive(), switchTk = 0; // switchTk: bumped on every project switch; tree / file responses that started before a switch are ignored
getUi(curPid);
const staleErr = () => Object.assign(new Error('stale'), { stale: true });
const uiRead = (k) => { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } };
function syncUi(u) { // live state -> u
  if (active && tabs.has(active)) tabs.get(active).view = editor.saveViewState();
  u.tabs = [...tabs.values()]; u.active = active; u.expanded = new Set(expanded); u.views = new Map(u.tabs.map((t) => [t.path, t.view]));
}
function writeUi(pid, u) { // qubit.ui.<pid>; never before the saved tabs were reopened (a partial list would overwrite them)
  if (!u.restored) return;
  try { localStorage.setItem('qubit.ui.' + pid, JSON.stringify({ v: 1, active: u.active, x: [...u.expanded], tabs: u.tabs.filter((t) => !t.untitled).map((t) => ({ p: t.path, pin: !!t.pinned, pv: !!t.preview, view: u.views.get(t.path) || null })), recent: (u.recent || []).slice(0, 10) })); } catch { /* storage blocked or full */ }
}
let uiT = 0;
function flushUi() { clearTimeout(uiT); if (!hasUi(curPid)) return; const u = getUi(curPid); if (u.restored) { syncUi(u); writeUi(curPid, u); } }
const persistUi = () => { clearTimeout(uiT); uiT = setTimeout(flushUi, 300); };
addEventListener('beforeunload', flushUi); addEventListener('pagehide', flushUi);
let wantOpen = null; // {id, path} from projects.js ("+" button)
addEventListener('qubit:open-file', (e) => { wantOpen = e.detail || null; });
async function restoreUi(pid, tk) { // reopen the saved tabs of `pid` (after its tree is loaded): at boot and on the first activation of a project
  const u = getUi(pid);
  if (u.restored || tk !== switchTk || !loaded) return;
  const s = uiRead('qubit.ui.' + pid) || (pid === 'default' ? uiRead('qubit.tabs.v1.' + wsId) : null); // the pre-1.4c workspace tabs belong to the default project
  if (s?.v === 1 && Array.isArray(s.tabs)) {
    u.recent = Array.isArray(s.recent) ? s.recent.filter((p) => typeof p === 'string').slice(0, 10) : [];
    if (Array.isArray(s.x)) { expanded.clear(); for (const p of s.x) if (typeof p === 'string') expanded.add(p); }
    for (const x of s.tabs.slice(0, 40)) {
      if (typeof x?.p !== 'string' || tabs.has(x.p) || !find(x.p)) continue;
      try {
        const t = await ensure(x.p, pid);
        if (tabs.has(x.p)) { t.model.dispose(); continue; }
        Object.assign(t, { pinned: !!x.pin, preview: !!x.pv && !x.pin, view: x.view || null }); tabs.set(x.p, t);
      } catch (e) { if (e.stale) return; } // switched away: stays unrestored, the next activation retries; unreadable file: skip
    }
    const act = tabs.has(s.active) ? s.active : [...tabs.keys()].at(-1); if (act) activate(act);
  }
  u.restored = true; T.draw(); renderTree(); persistUi();
  if (wantOpen?.id === pid) { const w = wantOpen; wantOpen = null; if (!tabs.size && find(w.path)) openFile(w.path); } // a just-created project opens its main.py
}
function switchProject(to) { // A -> B
  const from = curPid; if (to === from) return;
  if (hasUi(from)) { const ft = getUi(from).term; if (ft) ft.container.style.display = 'none'; } // hidden, never disposed: its shell keeps running
  const tk = ++switchTk;
  if (hasUi(from)) { const u = getUi(from); syncUi(u); writeUi(from, u); } // a closed / deleted project was already dropped
  curPid = to; const u = getUi(to);
  editing = null; clip = null; nodes = []; loaded = false; sel = { path: '', dir: true }; picked = new Set(); anchor = '';
  tabs.clear(); for (const t of u.tabs) { t.view = u.views.get(t.path) || t.view; tabs.set(t.path, t); } // in place: lang.js / extchange.js hold this Map
  expanded.clear(); for (const p of u.expanded) expanded.add(p);
  active = null; activate(tabs.has(u.active) ? u.active : [...tabs.keys()].at(-1) || null); // none -> welcome screen
  renderCon(); paintRun(); paintConn(); lang?.problems.refresh(); connect(to); // console, status chips and Problems follow the new project; its socket opens on the first visit
  if (termPaneOn()) termShow(to); // Terminal tab open: show (or lazily create) B's shell
  loadTree().then(() => restoreUi(to, tk));
}
addEventListener('qubit:project', (e) => switchProject(e.detail?.id ?? ''));
const T = initTabs({ tabs, editor, $, h, ic, ask, toast, keys, icon: (name) => fileIcon({ name }), ws: () => wsId, active: () => active, activate: (p) => activate(p), save: (t) => save(t), run: () => runCurrent(),
  rename: (p) => renameFile(p), reveal: (p) => revealInTree(p), open: (p) => openFile(p), exists: (p) => !!find(p), ensure: (p) => ensure(p), onDraw: () => { xch?.bar(); persistUi(); } });
const closeTab = (path, force) => T.close(path, { discard: force });
function activate(path) {
  if (active && tabs.has(active)) tabs.get(active).view = editor.saveViewState(); // per-file view state (cursor, selection, scroll, folding); the model keeps its undo stack
  active = path;
  const t = tabs.get(path);
  editor.setModel(t ? t.model : null);
  if (t?.view) editor.restoreViewState(t.view);
  $('#empty').hidden = !!t; $('#crumb').textContent = t ? 'workspace  ›  ' + path.replaceAll('/', '  ›  ') : '';
  $('#st-lang').textContent = t ? LANG_NAME[t.model.getLanguageId()] : ''; if (!t) $('#st-pos').textContent = '';
  if (t) { setSel(path, false); for (let d = dirname(path); d; d = dirname(d)) expanded.add(d); editor.focus(); T.touch(path); if (!t.untitled) { const u = getUi(curPid); u.recent = [path, ...(u.recent || []).filter((p) => p !== path)].slice(0, 10); } }
  T.draw(); renderTree(); welcome?.refresh();
}
const track = (tab) => tab.model.onDidChangeContent(() => { // dirty dot; the first edit keeps a preview tab
  if (tab.reloading) return; const d = tab.model.getAlternativeVersionId() !== tab.savedVer;
  if (d && tab.preview) tab.preview = false; if (d !== tab.dirty) { tab.dirty = d; T.draw(); }
});
async function ensure(path, pid = curPid) { // fetch + Monaco model for a file; the caller makes it a tab. The tab remembers the project it was opened under
  const tk = switchTk, f = await api('/api/file?path=' + encodeURIComponent(path), 'GET', undefined, pid);
  if (tk !== switchTk) throw staleErr();
  const model = monaco.editor.createModel(f.content, langOf(path));
  model.setEOL(monaco.editor.EndOfLineSequence.LF); // workspace files are LF
  const tab = { path, model, savedVer: model.getAlternativeVersionId(), dirty: false, view: null, preview: false, pinned: false, disk: { mtime: f.mtime, size: f.size }, abs: f.abs, pid };
  track(tab); trackModel(tab); return tab;
}
// open: explorer single click = preview tab (replaced by the next preview); Enter / double click / quick open / edit = kept
const openFile = guard(async (path, o = {}) => {
  let t = tabs.get(path), old = null;
  if (!t) { t = await ensure(path); if (tabs.has(path)) { t.model.dispose(); t = tabs.get(path); } else old = T.place(t, o.preview); } else if (!o.preview) T.keep(path);
  activate(path); old?.model.dispose();
});
function newUntitled() { // Untitled-N.py: a real model, lint/format work; Save asks for a path (saveAs)
  let n = 1; while (tabs.has(`Untitled-${n}.py`) || find(`Untitled-${n}.py`)) n++;
  const model = monaco.editor.createModel('', 'python'), tab = { path: `Untitled-${n}.py`, model, savedVer: 0, dirty: false, view: null, preview: false, pinned: false, disk: null, untitled: true, pid: curPid };
  model.setEOL(monaco.editor.EndOfLineSequence.LF); tab.savedVer = model.getAlternativeVersionId(); track(tab); trackModel(tab); T.place(tab, false); activate(tab.path);
}
$('#tab-new').onclick = newUntitled;
const revealInTree = (p, focus = true) => { for (let d = dirname(p); d; d = dirname(d)) expanded.add(d); setSel(p, false); renderTree(); if (focus) $('#tree').focus(); };
const renameFile = (p) => { const n = find(p); if (n) { revealInTree(p, false); rename(n); } };
let lang = null, cells = null, eo = null, welcome = null; // language tools (lang.js), session cells (cells.js) and the empty-workspace screen (welcome.js), created in the boot section
async function save(t) { // throws on failure
  if (!t || !t.dirty) return;
  if (t.untitled) return saveAs(t);
  if (t.conflict && !(await ask({ title: 'Overwrite changed file?', msg: `${t.path} was changed on disk after you opened it. Saving replaces the disk version with yours.`, ok: 'Overwrite', danger: true }))) return;
  await lang?.beforeSave(t.model); // format on save (toggle, default off)
  const ver = t.model.getAlternativeVersionId(); t.saving = true; // saving: the disk watcher must not report our own write
  try {
    const r = await api('/api/file', 'PUT', { path: t.path, content: t.model.getValue() }, t.pid);
    t.savedVer = ver; t.dirty = t.model.getAlternativeVersionId() !== ver; Object.assign(t, { disk: { mtime: r.mtime, size: r.size }, abs: r.abs, deleted: false, conflict: null });
  } finally { t.saving = false; }
  T.draw(); lang?.lintNow(t.model);
}
async function saveAs(t) {
  const v = await ask({ title: 'Save file as', msg: 'Path inside the workspace (folders are created).', value: join(parentDir(), 'untitled.py'), ok: 'Save' }); if (!v) return;
  let path = v.replaceAll('\\', '/').replace(/^\/+/, ''); if (!/\.[^/]+$/.test(path.split('/').pop())) path += '.py';
  try { await api('/api/file?stat=1&path=' + encodeURIComponent(path), 'GET', undefined, t.pid); return toast(`${path} already exists`); } catch (e) { if (e.status !== 404) throw e; } // 404 = free name
  const ver = t.model.getAlternativeVersionId(), r = await api('/api/file', 'PUT', { path, content: t.model.getValue() }, t.pid), here = t.pid === curPid;
  if (here) retarget(t.path, path); else { t.path = path; monaco.editor.setModelLanguage(t.model, langOf(path)); trackModel(t); } // switched away meanwhile: the tab is parked, no live state to touch
  Object.assign(t, { untitled: false, savedVer: ver, dirty: t.model.getAlternativeVersionId() !== ver, disk: { mtime: r.mtime, size: r.size }, abs: r.abs });
  if (!here) return;
  await loadTree(); setSel(path, false); T.draw(); lang?.lintNow(t.model);
}
const saveActive = guard(async () => { const t = tabs.get(active); await save(t); if (t) toast('Saved ' + t.path.split('/').pop(), 'ok'); });
const saveAll = async () => { for (const t of [...tabs.values()]) if (!t.untitled || t.path === active) await save(t); }; // other untitled buffers are not prompted
addEventListener('beforeunload', (e) => { if ([...tabs.values()].some((t) => t.dirty)) e.preventDefault(); });

// ---- explorer: tree with keyboard nav (single tab stop, aria-activedescendant) and context menu ----
let editing = null, rendering = false, drag = null, hoverP = null, hoverT = 0; // drag = paths being dragged // inline edit state: {mode:'new'|'rename', dir, parent, node, value, range, fresh, busy}
function inputEl() { // the in-tree name box; Enter commits, Esc cancels, blur commits (empty = cancel)
  const e = editing, inp = h('input', { className: 'rin', value: e.value, spellcheck: false, autocomplete: 'off', ariaLabel: e.mode === 'rename' ? 'New name' : e.dir ? 'New folder name' : 'New file name' });
  inp.oninput = () => { e.value = inp.value; };
  inp.onkeydown = (ev) => { ev.stopPropagation(); if (ev.key === 'Enter') { ev.preventDefault(); commit(); } else if (ev.key === 'Escape') { ev.preventDefault(); cancelEdit(); } };
  inp.onblur = () => { if (!rendering) commit(true); };
  for (const t of ['click', 'dblclick', 'pointerdown', 'contextmenu', 'dragstart']) inp.addEventListener(t, (ev) => ev.stopPropagation());
  return inp;
}
// selection: `sel` = focused item (also the target for New file/folder/Paste), `picked` = all selected paths, `anchor` = start of a Shift range
function setSel(path, dir) { sel = { path, dir }; picked = new Set(path ? [path] : []); anchor = path; }
function pick(n, how) {
  if (how === 'range' && anchor) {
    const a = flat.findIndex((m) => m.path === anchor), b = flat.findIndex((m) => m.path === n.path);
    if (a >= 0 && b >= 0) picked = new Set(flat.slice(Math.min(a, b), Math.max(a, b) + 1).map((m) => m.path));
  } else if (how === 'add') { picked.has(n.path) ? picked.delete(n.path) : picked.add(n.path); anchor = n.path; }
  sel = { path: n.path, dir: n.dir };
}
const find = (p, list = nodes) => { for (const n of list) { if (n.path === p) return n; if (n.dir && under(p, n.path)) { const r = find(p, n.children); if (r) return r; } } };
const kids = (dir) => (dir ? find(dir)?.children : nodes) || [];
const roots = (ps) => ps.filter((p) => !ps.some((q) => q !== p && under(p, q))); // a folder and its children selected -> just the folder
const has = (dir, name, used) => used?.has(name.toLowerCase()) || kids(dir).some((m) => m.name.toLowerCase() === name.toLowerCase());
function uniqueName(dir, name, used, isDir) { // "a.py" -> "a copy.py" -> "a copy 2.py" (like VS Code)
  if (!has(dir, name, used)) return name;
  const i = isDir ? -1 : name.lastIndexOf('.'), stem = i > 0 ? name.slice(0, i) : name, x = i > 0 ? name.slice(i) : '';
  for (let k = 1; ; k++) { const c = `${stem} copy${k > 1 ? ' ' + k : ''}${x}`; if (!has(dir, c, used)) return c; }
}
function draw(list, el, d, parent) {
  if (editing?.mode === 'new' && editing.parent === parent) { // new-item row sits at the top of its folder
    const row = h('div', { className: 'row edit', role: 'presentation' }, h('span', { className: 'chev' }), fileIcon({ name: '', dir: editing.dir }), inputEl());
    row.style.setProperty('--d', d); el.append(row);
  }
  for (const n of list) {
    const open = n.dir && expanded.has(n.path), id = 'row-' + flat.length, renaming = editing?.mode === 'rename' && editing.node.path === n.path, on = picked.has(n.path);
    const row = h('div', { id, className: 'row' + (open ? ' open' : '') + (on ? ' sel' : '') + (renaming ? ' edit' : '') + (clip?.mode === 'cut' && clip.paths.some((p) => under(n.path, p)) ? ' cut' : ''), title: n.path, role: 'treeitem', ariaSelected: on, ariaLevel: d + 1, draggable: !renaming },
      n.dir ? ic('chev', 'chev') : h('span', { className: 'chev' }), fileIcon(n), renaming ? inputEl() : h('span', { className: 'nm', textContent: n.name }));
    if (n.dir) row.setAttribute('aria-expanded', open);
    row.style.setProperty('--d', d);
    row.onclick = (e) => {
      if (e.ctrlKey || e.metaKey || e.shiftKey) { pick(n, e.shiftKey ? 'range' : 'add'); renderTree(); return; }
      setSel(n.path, n.dir); if (n.dir) toggle(n); else { renderTree(); openFile(n.path, { preview: true }); }
    };
    if (!n.dir) row.ondblclick = () => T.keep(n.path); // double click keeps the preview tab
    row.oncontextmenu = (e) => { e.preventDefault(); e.stopPropagation(); if (picked.has(n.path)) sel = { path: n.path, dir: n.dir }; else setSel(n.path, n.dir); renderTree(); nodeMenu(n, e.clientX, e.clientY); };
    flat.push(n); el.append(row);
    if (open) draw(n.children, el, d + 1, n.path);
  }
}
function renderTree() {
  const t = $('#tree'); flat = []; rendering = true; // rendering: removing the focused input fires blur, which must not commit
  t.replaceChildren(); draw(nodes, t, 0, '');
  t.append(h('div', { className: 'tail', ariaHidden: 'true', textContent: 'Drop here to move to the workspace root' })); // blank strip: always a root drop target / click-to-deselect
  if (loaded && !nodes.length && !editing) t.append(h('div', { className: 'empty' }, ic('folder'), h('b', { textContent: 'Workspace is empty' }), h('small', { textContent: 'Right-click here or use + to create a file' })));
  const i = flat.findIndex((n) => n.path === sel.path), inp = t.querySelector('.rin');
  if (inp) {
    t.removeAttribute('aria-activedescendant'); inp.focus();
    if (editing.fresh) { inp.setSelectionRange(...editing.range); editing.fresh = false; inp.closest('.row').scrollIntoView({ block: 'nearest' }); } else inp.setSelectionRange(inp.value.length, inp.value.length);
  } else if (i >= 0) { t.setAttribute('aria-activedescendant', 'row-' + i); if (!drag) $('#row-' + i).scrollIntoView({ block: 'nearest' }); } else t.removeAttribute('aria-activedescendant');
  rendering = false;
  const x = JSON.stringify([...expanded]); if (x !== savedX) { savedX = x; persistUi(); try { localStorage.setItem('qubit.expanded', x); } catch { /* storage blocked */ } }
}
function startEdit(e) { editing = { ...e, fresh: true, busy: false }; if (e.parent) expanded.add(e.parent); renderTree(); }
function cancelEdit() { if (!editing) return; editing = null; renderTree(); $('#tree').focus(); }
// tabs follow a rename/move: same Monaco model, new path (unsaved edits survive)
function retarget(src, dst) {
  const old = [...tabs.values()]; tabs.clear();
  for (const t of old) { if (under(t.path, src)) { t.path = dst + t.path.slice(src.length); monaco.editor.setModelLanguage(t.model, langOf(t.path)); trackModel(t); } tabs.set(t.path, t); }
  if (active && under(active, src)) active = dst + active.slice(src.length);
  const t = tabs.get(active); T.retarget(src, dst); T.draw();
  if (t) { $('#crumb').textContent = 'workspace  ›  ' + active.replaceAll('/', '  ›  '); $('#st-lang').textContent = LANG_NAME[t.model.getLanguageId()]; }
  for (const p of [...expanded]) if (under(p, src)) { expanded.delete(p); expanded.add(dst + p.slice(src.length)); } // folder keeps its open/closed state
  if (clip) clip.paths = clip.paths.map((p) => (under(p, src) ? dst + p.slice(src.length) : p));
}
async function commit(fromBlur) {
  const e = editing; if (!e || e.busy) return;
  const name = e.value.trim();
  if (!name || (e.mode === 'new' && !e.dir && name === '.py') || (e.mode === 'rename' && name === e.node.name)) return cancelEdit();
  e.busy = true;
  const pid = curPid;
  try {
    if (e.mode === 'new') {
      const path = join(e.parent, name);
      await api('/api/create', 'POST', { path, dir: e.dir }, pid);
      if (pid !== curPid) return;
      editing = null; if (e.dir) expanded.add(path);
      setSel(path, e.dir); await loadTree(); if (e.dir) $('#tree').focus(); else openFile(path);
    } else {
      const n = e.node, dst = join(dirname(n.path), name);
      await api('/api/rename', 'POST', { src: n.path, dst }, pid);
      if (pid !== curPid) return;
      editing = null; retarget(n.path, dst); setSel(dst, n.dir);
      await loadTree(); $('#tree').focus();
    }
  } catch (err) { // keep the box open so the name can be fixed (blur just gives up)
    toast(err.message); if (editing === e) { e.busy = false; if (fromBlur) cancelEdit(); else $('#tree .rin')?.focus(); }
  }
}
const toggle = (n) => { expanded.has(n.path) ? expanded.delete(n.path) : expanded.add(n.path); renderTree(); };
const loadTree = guard(async () => { const tk = switchTk, r = await api('/api/tree', 'GET', undefined, curPid); if (tk !== switchTk) return; nodes = r; loaded = true; renderTree(); }); // a tree that arrives after another switch is dropped
const parentDir = () => (sel.dir ? sel.path : dirname(sel.path));
const targets = () => [...picked];
const create = (dir) => () => startEdit({ mode: 'new', dir, parent: parentDir(), value: dir ? '' : '.py', range: [0, 0] }); // '.py' pre-filled, caret in front
const rename = (n) => startEdit({ mode: 'rename', node: n, parent: dirname(n.path), value: n.name, range: [0, !n.dir && n.name.includes('.') ? n.name.lastIndexOf('.') : n.name.length] });
const remove = guard(async (paths) => {
  const items = roots(paths).map((p) => find(p)).filter(Boolean); if (!items.length) return;
  const many = items.length > 1, one = items[0];
  if (!(await ask({ title: many ? `Delete ${items.length} items?` : 'Delete ' + (one.dir ? 'folder' : 'file') + '?', ok: 'Delete', danger: true,
    msg: many ? items.slice(0, 6).map((n) => n.path).join('\n') + (items.length > 6 ? `\n+ ${items.length - 6} more` : '') + '\nwill be deleted.' : one.path + (one.dir ? ' and everything in it will be deleted.' : ' will be deleted.') }))) return;
  const fails = [], pid = curPid;
  for (const n of items) {
    try { await api('/api/file?path=' + encodeURIComponent(n.path), 'DELETE', undefined, pid); if (pid === curPid) for (const p of [...tabs.keys()]) if (under(p, n.path)) closeTab(p, true); } catch (e) { fails.push(e.message); }
  }
  if (pid !== curPid) return;
  if (clip) clip.paths = clip.paths.filter((p) => !items.some((n) => under(p, n.path)));
  if (clip && !clip.paths.length) clip = null;
  setSel(dirname(one.path), true); await loadTree();
  if (fails.length) toast(fails[0] + (fails.length > 1 ? ` (+${fails.length - 1} more)` : ''));
});
// move (cut/drag) or copy (copy/duplicate/Ctrl-drag) items into folder `dest`; name clashes: copy -> "x copy.py", move -> refused, nothing is overwritten
const transfer = guard(async (paths, dest, copy) => {
  const items = roots(paths).map((p) => find(p)).filter(Boolean), made = [], done = [], fails = [], used = new Set(), pid = curPid;
  for (const n of items) {
    try {
      if (n.dir && under(dest, n.path)) throw new Error(`Cannot ${copy ? 'copy' : 'move'} ${n.name} into itself`);
      if (!copy && dirname(n.path) === dest) { done.push(n.path); continue; }
      if (!copy && has(dest, n.name, used)) throw new Error(`${n.name} already exists in ${dest || 'the workspace'}`);
      const name = copy ? uniqueName(dest, n.name, used, n.dir) : n.name, dst = join(dest, name);
      await api(copy ? '/api/copy' : '/api/rename', 'POST', { src: n.path, dst }, pid);
      if (pid !== curPid) return done;
      used.add(name.toLowerCase()); made.push(dst); done.push(n.path);
      if (!copy) retarget(n.path, dst);
    } catch (e) { fails.push(e.message); }
  }
  if (made.length) { if (dest) expanded.add(dest); await loadTree(); setSel(made[made.length - 1], !!find(made[made.length - 1])?.dir); picked = new Set(made); renderTree(); }
  if (fails.length) toast(fails[0] + (fails.length > 1 ? ` (+${fails.length - 1} more)` : ''));
  return done;
});
const setClip = (mode) => { if (!picked.size) return; clip = { mode, paths: roots(targets()) }; renderTree(); toast(`${clip.paths.length > 1 ? clip.paths.length + ' items' : clip.paths[0].split('/').pop()} ${mode === 'cut' ? 'cut' : 'copied'}`, 'info'); };
const paste = guard(async (dest = parentDir()) => {
  if (!clip) return toast('Nothing to paste', 'info');
  const { mode, paths } = clip, done = await transfer(paths, dest, mode === 'copy');
  if (mode === 'cut') { const left = paths.filter((p) => !done?.includes(p)); clip = left.length ? { mode, paths: left } : null; renderTree(); } // failed items stay cut
});
const reveal = guard((p) => api('/api/reveal', 'POST', { path: p }));
const copyPath = (p) => navigator.clipboard.writeText(p).then(() => toast('Path copied', 'ok'), () => toast('Copy failed'));
const NEW = [['file-plus', 'New file', ALT + '+N', () => create(false)()], ['folder-plus', 'New folder', ALT + '+Shift+N', () => create(true)()]];
const PASTE = (dest) => (clip ? [['paste', 'Paste', MOD + '+V', () => paste(dest)]] : []);
const nodeMenu = (n, x, y) => {
  const ts = targets(), many = ts.length > 1, dest = n.dir ? n.path : dirname(n.path);
  menu(x, y, [...NEW, null, ...(many ? [] : [['folder', 'Reveal in File Explorer', '', () => reveal(n.path)]]), null,
    ['cut', 'Cut', MOD + '+X', () => setClip('cut')], ['copy', 'Copy', MOD + '+C', () => setClip('copy')], ...PASTE(dest), ...(many ? [] : [['copy', 'Duplicate', '', () => transfer([n.path], dirname(n.path), true)]]), null,
    ...(many ? [] : [['copy', 'Copy relative path', '', () => copyPath(n.path)], ['pencil', 'Rename', 'F2', () => rename(n)]]),
    ['trash', many ? `Delete ${ts.length} items` : 'Delete', 'Del', () => remove(ts), true]]);
};
const rootMenu = (x, y) => menu(x, y, [...NEW, ...PASTE(''), null, ['folder', 'Reveal workspace in File Explorer', '', () => reveal('')], ['refresh', 'Refresh', '', () => loadTree()], ['collapse', 'Collapse all', '', collapseAll]]);
function collapseAll() { expanded.clear(); renderTree(); }
const tree = $('#tree');
tree.onclick = (e) => { if (!e.target.closest('.row')) { setSel('', true); renderTree(); } };
tree.oncontextmenu = (e) => { e.preventDefault(); setSel('', true); renderTree(); rootMenu(e.clientX, e.clientY); };
let ta = '', taT = 0; // type-ahead: typing letters jumps to the next matching name
tree.onkeydown = (e) => {
  const i = flat.findIndex((n) => n.path === sel.path), n = flat[i], k = e.key, kl = k.toLowerCase(), mod = e.ctrlKey || e.metaKey;
  const go = (j, ext) => { const m = flat[Math.max(0, Math.min(flat.length - 1, j))]; if (!m) return; if (ext) pick(m, 'range'); else setSel(m.path, m.dir); renderTree(); };
  let used = true;
  if (k === 'ArrowDown') go(i + 1, e.shiftKey); else if (k === 'ArrowUp') go(i < 0 ? 0 : i - 1, e.shiftKey);
  else if (k === 'Home') go(0, e.shiftKey); else if (k === 'End') go(flat.length - 1, e.shiftKey);
  else if (mod && kl === 'a') { picked = new Set(flat.map((m) => m.path)); renderTree(); }
  else if (mod && kl === 'c') setClip('copy'); else if (mod && kl === 'x') setClip('cut'); else if (mod && kl === 'v') paste();
  else if (k === 'ArrowRight' && n?.dir) { expanded.has(n.path) ? go(i + 1) : toggle(n); }
  else if (k === 'ArrowLeft' && n) { if (n.dir && expanded.has(n.path)) toggle(n); else if (dirname(n.path)) go(flat.findIndex((m) => m.path === dirname(n.path))); }
  else if ((k === 'Enter' || k === ' ') && n) { n.dir ? toggle(n) : openFile(n.path); }
  else if (k === 'F2' && n) rename(n); else if (k === 'Delete' && picked.size) remove(targets());
  else if (k === 'Escape' && (clip || picked.size > 1)) { clip = null; setSel(sel.path, sel.dir); renderTree(); }
  else if (k === 'ContextMenu' || (k === 'F10' && e.shiftKey)) { const r = ($('#row-' + i) || tree).getBoundingClientRect(); n ? nodeMenu(n, r.left + 24, r.bottom) : rootMenu(r.left + 24, r.top + 24); }
  else if (k.length === 1 && !mod && !e.altKey && k !== ' ') {
    ta += kl; clearTimeout(taT); taT = setTimeout(() => { ta = ''; }, 800);
    const hit = (from) => flat.findIndex((m, x) => x >= from && m.name.toLowerCase().startsWith(ta)), j = hit(ta.length > 1 ? Math.max(i, 0) : i + 1);
    const to = j >= 0 ? j : hit(0); if (to >= 0) go(to);
  } else used = false;
  if (used) e.preventDefault();
};
// drag & drop: move (copy with Ctrl/Alt); hover a closed folder to open it; drop on blank space or the Explorer header = workspace root; Esc cancels
const MIME = 'application/x-qubit-paths', ex = $('#explorer');
const rowNode = (el) => { const r = el?.closest?.('.row'); return r?.id ? flat[+r.id.slice(4)] : null; };
const dropDir = (n) => (n ? (n.dir ? n.path : dirname(n.path)) : '');
const clearDrop = () => { clearTimeout(hoverT); hoverP = null; tree.classList.remove('drop'); tree.querySelector('.row.drop')?.classList.remove('drop'); };
const endDrag = () => { clearDrop(); drag = null; tree.classList.remove('dnd'); };
function showDrop(dest) { tree.classList.remove('drop'); tree.querySelector('.row.drop')?.classList.remove('drop'); if (!dest) tree.classList.add('drop'); else $('#row-' + flat.findIndex((m) => m.path === dest))?.classList.add('drop'); }
tree.ondragstart = (e) => {
  const n = rowNode(e.target); if (!n || editing) return e.preventDefault();
  if (!picked.has(n.path)) { setSel(n.path, n.dir); for (const r of tree.querySelectorAll('.row')) r.classList.toggle('sel', r === e.target.closest('.row')); } // no re-render: it would cancel the drag
  drag = roots(targets()); e.dataTransfer.setData(MIME, JSON.stringify(drag)); e.dataTransfer.effectAllowed = 'copyMove';
  tree.classList.toggle('dnd', drag.some(dirname)); // nested items: show the "move to root" hint in the blank strip
  if (drag.length > 1) { const g = h('div', { className: 'dragimg', textContent: drag.length + ' items' }); document.body.append(g); e.dataTransfer.setDragImage(g, 12, 12); setTimeout(() => g.remove()); }
};
ex.ondragover = (e) => {
  if (!drag || !e.dataTransfer.types.includes(MIME)) return;
  const n = rowNode(e.target), dest = dropDir(n), copy = e.ctrlKey || e.altKey;
  if (drag.some((p) => (find(p)?.dir && under(dest, p)) || (!copy && dirname(p) === dest))) { e.dataTransfer.dropEffect = 'none'; clearDrop(); return; }
  e.preventDefault(); e.dataTransfer.dropEffect = copy ? 'copy' : 'move'; showDrop(dest);
  if (hoverP !== dest) { hoverP = dest; clearTimeout(hoverT); if (n?.dir && !expanded.has(n.path)) hoverT = setTimeout(() => { expanded.add(n.path); renderTree(); showDrop(dest); }, 700); }
};
ex.ondragleave = (e) => { if (!ex.contains(e.relatedTarget)) clearDrop(); };
ex.ondrop = (e) => { if (!drag) return; e.preventDefault(); const ps = drag, dest = dropDir(rowNode(e.target)); endDrag(); transfer(ps, dest, e.ctrlKey || e.altKey); };
tree.ondragend = endDrag;
for (const t of ['dragover', 'drop']) addEventListener(t, (e) => { // a file dragged in from the OS must never navigate the page away (it would lose the editor state)
  if (!e.dataTransfer?.types.includes('Files')) return; e.preventDefault();
  if (t === 'drop') toast('Dropping files from the OS is not supported. Copy them into the workspace folder, then press Refresh.', 'info');
});
$('#new-file').onclick = create(false); $('#new-dir').onclick = create(true); $('#refresh').onclick = () => loadTree(); $('#collapse').onclick = collapseAll;

// ---- results viewer (frontend/results.js) ----
results = mount($('#results-body'), { token: TOKEN, C, ic, menu, toast, ask, runsel: $('#runsel'), colsBtn: $('#cols'), moreBtn: $('#rmore') });
results.restore().catch(() => {}); // reload: show the newest run again
// ---- run / stop over WebSocket ----
const LABEL = { idle: 'Idle', running: 'Running', ok: 'Finished', fail: 'Failed', stopped: 'Stopped', offline: 'Disconnected' };
let running = false, t0 = 0, timer = 0, viewRun = 0, sessRun = 0, cellOn = false; // running mirrors ui[curPid].run; timer / t0: the session-cell clock (Run clocks live in ui[pid].run)
function ui(state, text, pid = curPid) { // store in ui[pid].run; the DOM only for the active project
  const r = getUi(pid).run; r.state = state; r.text = text || LABEL[state];
  if (pid === curPid) paintRun();
}
function paintRun() {
  const { state, text } = getUi(curPid).run;
  running = state === 'running';
  $('#run').disabled = running || state === 'offline'; $('#stop').disabled = !running;
  $('#app').dataset.s = state; $('#runtxt').textContent = $('#st-run').textContent = text;
  $('#runinfo').dataset.s = $('#st-run').dataset.s = state;
}
function paintConn() { const c = getUi(curPid).conn; $('#st-conn').dataset.s = c.s; $('#st-conn').lastChild.textContent = c.text; }
const conn = (s, text, pid = curPid) => { const c = getUi(pid).conn; c.s = s; c.text = text; if (pid === curPid) paintConn(); };
const sock = () => (hasUi(curPid) ? getUi(curPid).ws : null);
const BACKOFF = [1000, 2000, 5000];
function connect(pid) { // one /ws per visited project, kept alive while hidden; every message is routed by THIS socket's pid, never by the active project
  if (!hasUi(pid)) return;
  const u = getUi(pid); if (u.ws) return; // open / connecting: never a second socket
  clearTimeout(u.wsT);
  const w = u.ws = new WebSocket(withProject(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws?token=${TOKEN}`, pid));
  w.onopen = () => {
    if (u.ws !== w) return; u.wsTry = 0; conn('ok', 'Connected', pid); if (u.run.state !== 'running') ui('idle', undefined, pid);
    if (u.wasDown) { u.wasDown = false; if (pid === curPid) results.restore().catch(() => {}); } // reconnect: rebuild Output from the run store
  };
  w.onmessage = (e) => { if (u.ws === w) onMsg(pid, JSON.parse(e.data)); };
  w.onclose = () => {
    if (u.ws !== w) return; // closed on purpose (project tab closed) or superseded
    u.ws = null; clearInterval(u.run.timer); u.wasDown = true; conn('offline', 'Disconnected', pid); ui('offline', undefined, pid);
    u.wsT = setTimeout(() => connect(pid), BACKOFF[Math.min(u.wsTry++, BACKOFF.length - 1)]); // 1s, 2s, 5s, 5s ...
  };
}
let pop = null, popTimer = 0, live = null, popApp = false; // pop: browser window handle | popApp: an app (pywebview) pop-out window is open
const pwApi = () => window.pywebview?.api, popOn = () => popApp || !!(pop && !pop.closed);
function relay(m) { // main window -> pop-out: same message content as the WebSocket, only while a pop-out is open (session items carry `run` and stay in the main window)
  if ((m.type === 'result' || m.type === 'clear') && m.run) return;
  if (m.type === 'started') live = { run: m.run, path: m.path }; else if (m.type === 'exit') live = null;
  if (popOn() && ['started', 'result', 'clear', 'exit'].includes(m.type)) bc.postMessage(m.type === 'started' ? { t: 'started', ...live } : m.type === 'result' ? { t: 'result', item: m.item } : { t: m.type });
}
addEventListener('message', (e) => { // pop-out asks for the token: only our own pop-out window, same origin
  if (e.origin !== location.origin || !pop || e.source !== pop || e.data?.type !== 'qubit-popout-hello') return;
  pop.postMessage({ type: 'qubit-popout-init', token: TOKEN, live: running ? live : null }, location.origin);
});
bc.onmessage = ({ data }) => { if (data?.t === 'hello' && popOn()) bc.postMessage({ t: 'init', live: running ? live : null }); }; // an app pop-out has no opener to hand it the live run: it asks here
$('#popout').onclick = async () => {
  const url = withProject('/static/popout.html'); // ?project=<active id>: the pop-out shows THIS project's output
  if (typeof pwApi()?.open_popout === 'function') { // app window: Qubit opens it itself, never the system browser
    let ok = false; try { ok = await pwApi().open_popout(url, 'Qubit: Output', 980, 760); } catch { /* bridge gone */ }
    if (!ok) return toast('Could not open the Output window');
    if (popApp) return;
    popApp = true; togglePanel('results', true); clearInterval(popTimer);
    popTimer = setInterval(async () => { let on = true; try { on = await pwApi().popout_open(); } catch { /* ignore */ } if (!on) { clearInterval(popTimer); popApp = false; togglePanel('results', false); } }, 600); // closing the window brings the panel back
    return;
  }
  if (pop && !pop.closed) return pop.focus();
  pop = window.open(url, 'qubit-output', 'popup=yes,width=980,height=760');
  if (!pop) return toast('The browser blocked the pop-up: allow pop-ups for this page and try again');
  togglePanel('results', true); clearInterval(popTimer); // Output collapses here while it lives in its own window
  popTimer = setInterval(() => { if (pop.closed) { clearInterval(popTimer); pop = null; togglePanel('results', false); } }, 400); // closing the window brings the panel back
};
addEventListener('beforeunload', () => { bc.postMessage({ t: 'bye' }); if (pop && !pop.closed) pop.close(); });
function onMsg(pid, m) {
  const u = getUi(pid), r = u.run, act = pid === curPid;
  if (act) { relay(m); if (m.type === 'session' && m.run) sessRun = m.run; if (cells?.handle(m)) return; }
  else if (!['started', 'output', 'exit', 'error'].includes(m.type)) return; // Output panel / session cells of a hidden project: later steps
  if (m.type === 'started') {
    if (act && off.has('bottom')) { showPane(btabs[0]); togglePanel('bottom', false); } // a run always reveals its console
    r.started = true; r.last = { path: m.path }; conClear(pid);
    if (act) { viewRun = m.run; results.runStarted(m.run, m.path); resetTerm(); $('#con-empty').hidden = true; }
    out(`\x1b[2m$ python ${m.path}\x1b[0m\r\n`, pid);
    r.t0 = performance.now(); clearInterval(r.timer);
    r.timer = setInterval(() => ui('running', `Running ${((performance.now() - r.t0) / 1000).toFixed(1)}s`, pid), 100); ui('running', 'Running 0.0s', pid);
  } else if (m.type === 'result') {
    if (!m.run || m.run === viewRun) results.add(m.item); // session items of a run the viewer is not showing are in the store (run history)
  } else if (m.type === 'clear') {
    if (!m.run || m.run === viewRun) results.clear();
  } else if (m.type === 'output') {
    out(m.stream === 'stderr' ? `\x1b[91m${m.data}\x1b[0m` : m.data, pid);
  } else if (m.type === 'exit') {
    clearInterval(r.timer); if (act) $('#con-empty').hidden = true; r.last = { ...r.last, code: m.code, stopped: m.stopped };
    const word = m.stopped ? 'Stopped' : m.code === 0 ? 'Finished' : `Failed (exit ${m.code})`;
    out(`\r\n\x1b[2m[${m.stopped ? 'stopped' : 'exit ' + m.code} after ${m.seconds}s]\x1b[0m\r\n`, pid);
    ui(m.stopped ? 'stopped' : m.code === 0 ? 'ok' : 'fail', `${word} in ${m.seconds}s`, pid); if (act) results.runEnded();
  } else if (m.type === 'error') {
    if (act) toast(m.message); if (!r.started) ui('idle', undefined, pid);
  }
}
const runCurrent = guard(async () => {
  if (running) return;
  const t = tabs.get(active);
  if (!t || !t.path.endsWith('.py')) { toast('Open a .py file to run it', 'info'); return; }
  const pid = curPid, w = sock(); // the run belongs to the project it was started in
  if (w?.readyState !== WebSocket.OPEN) { toast('Not connected to the Qubit server'); return; }
  ui('running', 'Starting...', pid); getUi(pid).run.started = false;
  try { await saveAll(); } catch (e) { ui('idle', undefined, pid); throw e; }
  if (t.untitled || w.readyState !== WebSocket.OPEN) { if (hasUi(pid) && getUi(pid).run.state === 'running') ui('idle', undefined, pid); return; } // Save As was cancelled / the socket dropped while saving
  lang?.lintNow(t.model); // refresh Problems for this run (never blocks it)
  w.send(JSON.stringify({ type: 'run', path: t.path }));
});
$('#run').onclick = runCurrent;
const stopRun = () => cells?.busy() ? cells.interrupt() : running && sock()?.readyState === WebSocket.OPEN && sock().send(JSON.stringify({ type: 'stop' })); // a session cell is interrupted (KeyboardInterrupt), a Run is killed
$('#stop').onclick = stopRun;

// ---- boot ----
welcome = initWelcome({ $, keys, project: () => pstate.list.find((p) => p?.id === pstate.active)?.name || pstate.active || '', recent: () => (getUi(curPid).recent || []).filter((p) => find(p)).slice(0, 5), open: (p) => openFile(p), newFile: () => $('#new-file').click(), shown: () => !tabs.size });
lang = initLang({ monaco, editor, $, h, ic, token: TOKEN, tabs, open: openFile, toast });
cells = initCells({ monaco, editor, $, menu, toast, send: (m) => sock()?.readyState === WebSocket.OPEN && (sock().send(JSON.stringify(m)), true), pathOf: (m) => [...tabs.values()].find((t) => t.model === m)?.path,
  onState(state, m) { // session cell lifecycle -> the same run pill / Stop button / Output panel as a Run
    if (state === 'running') {
      if (running && !cellOn) return; // a fresh Run owns the pill
      if (off.has('bottom')) { showPane(btabs[0]); togglePanel('bottom', false); }
      if (viewRun !== sessRun) { viewRun = sessRun; results.runStarted(sessRun, active); }
      cellOn = true; getUi(curPid).run.last = { path: active }; $('#con-empty').hidden = true; out('\x1b[2m[cell]\x1b[0m\r\n'); clearInterval(timer); t0 = performance.now();
      const cp = curPid; timer = setInterval(() => ui('running', `Cell ${((performance.now() - t0) / 1000).toFixed(1)}s`, cp), 100); ui('running', 'Cell 0.0s');
    } else if (cellOn) {
      clearInterval(timer); cellOn = false; { const r = getUi(curPid).run; r.last = { ...r.last, code: state === 'ok' ? 0 : state === 'error' ? 1 : undefined }; }
      if (state === 'ok' || state === 'error') { ui(state === 'ok' ? 'ok' : 'fail', `Cell ${state === 'ok' ? 'done' : 'failed'} in ${m.seconds ?? '?'}s`); results.runEnded(); } else ui('idle');
    }
  } });
initPanelMenus({ bindContext, h, ic, C, toast, $, term, problems: lang.problems, clear: () => $('#clear').click(), lastRun: () => getUi(curPid).run.last, auto: { get: () => autoScroll, set: (v) => { autoScroll = v; lsSet('qubit.con.autoscroll', v); } } });
eo = initEditorOptions({ monaco, editor, $, toast, keys, pathOf: (m) => [...tabs.values()].find((t) => t.model === m)?.path, runFile: runCurrent });
$('#st-py').textContent = 'Python …';
const health = api('/api/health').then((j) => { $('#st-py').textContent = 'Python ' + j.python; wsId = j.ws || 'default'; }).catch(() => { $('#st-py').textContent = ''; wsId = 'default'; });
Promise.all([loadTree(), health]).then(() => restoreUi(curPid, switchTk)).catch(() => {}); // reload: reopen the active project's saved tabs + view state (qubit.ui.<pid>)
connect(curPid);
