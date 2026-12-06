// Editor options (Q2): word wrap (per-language default + per-language override), minimap, whitespace, line numbers, bracket guides, font size; all persisted
// in localStorage `qubit.editor.v1`. Also the editor context-menu extras (Copy for Claude, Copy path:line, Wrap, Run ...). ES module, no deps beyond Monaco + ctxmenu.js.
import { ctxMenu } from '/static/ctxmenu.js';
const KEY = 'qubit.editor.v1', WRAPS = ['off', 'on', 'bounded'], WRAP_DEF = { markdown: 'on', plaintext: 'on' }; // every other language: off
const DEF = { wrap: {}, minimap: false, ws: 'selection', ln: 'on', guides: true, font: 13.5 };
export const wrapDefault = (lang) => WRAP_DEF[lang] || 'off';
export const fenceFor = (text) => '`'.repeat(Math.max(3, Math.max(0, ...(text.match(/`+/g) || []).map((s) => s.length)) + 1)); // never shorter than a backtick run inside the code
export function initEditorOptions({ monaco: M, editor, $, toast, keys, pathOf, runFile }) {
  let S = { ...DEF, wrap: {} };
  try { const j = JSON.parse(localStorage.getItem(KEY)); if (j && typeof j === 'object') S = { ...DEF, ...j, wrap: { ...(j.wrap || {}) } }; } catch { /* storage blocked or bad JSON: defaults */ }
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch { /* storage blocked */ } };
  const lang = () => editor.getModel()?.getLanguageId() || 'plaintext', wrapOf = (l = lang()) => (WRAPS.includes(S.wrap[l]) ? S.wrap[l] : wrapDefault(l));
  const font = () => Math.min(32, Math.max(9, Number(S.font) || DEF.font));
  function apply() {
    const w = wrapOf();
    editor.updateOptions({ wordWrap: w, wordWrapColumn: 120, wrappingIndent: 'indent', minimap: { enabled: !!S.minimap }, renderWhitespace: S.ws === 'all' ? 'all' : 'selection', lineNumbers: S.ln === 'off' ? 'off' : 'on',
      fontSize: font(), lineHeight: Math.round(font() * 1.55), guides: { bracketPairs: S.guides ? 'active' : false, indentation: true } });
    const c = $('#st-wrap'); c.hidden = !editor.getModel(); c.textContent = 'Wrap: ' + w; c.title = keys(`Word wrap: ${w} (click or Alt+Z to toggle; right-click the Editor chip for off / on / bounded)`);
  }
  const set = (patch, say) => { Object.assign(S, patch); save(); apply(); if (say) toast(say, 'info'); };
  const setWrap = (m) => set({ wrap: { ...S.wrap, [lang()]: m } }, 'Word wrap: ' + m);
  const toggleWrap = () => setWrap(wrapOf() === 'off' ? 'on' : 'off');
  const step = (d) => set({ font: font() + d }, 'Font size ' + (font() + d >= 9 && font() + d <= 32 ? font() + d : font()));
  const reset = () => { S = { ...DEF, wrap: {} }; save(); apply(); toast('Editor options reset', 'info'); };
  const items = () => [{ heading: 'Word wrap (' + lang() + ')' }, ...WRAPS.map((m) => ({ label: m === 'bounded' ? 'Bounded (120 columns)' : m[0].toUpperCase() + m.slice(1), checked: wrapOf() === m, hint: m === 'on' ? 'Alt+Z' : '', onClick: () => setWrap(m) })), { sep: true }, { heading: 'View' },
    { label: 'Minimap', checked: !!S.minimap, onClick: () => set({ minimap: !S.minimap }) }, { label: 'Render whitespace', checked: S.ws === 'all', onClick: () => set({ ws: S.ws === 'all' ? 'selection' : 'all' }) },
    { label: 'Line numbers', checked: S.ln !== 'off', onClick: () => set({ ln: S.ln === 'off' ? 'on' : 'off' }) }, { label: 'Bracket pair guides', checked: !!S.guides, onClick: () => set({ guides: !S.guides }) }, { sep: true },
    { heading: 'Font size ' + font() }, { label: 'Increase font size', hint: keys('Alt+='), onClick: () => step(1) }, { label: 'Decrease font size', hint: keys('Alt+-'), onClick: () => step(-1) }, { sep: true }, { label: 'Reset to defaults', danger: true, onClick: reset }];
  const menuAt = (anchor) => ctxMenu(items(), { anchor });
  $('#st-eo').onclick = (e) => menuAt(e.currentTarget);
  $('#st-wrap').onclick = toggleWrap;
  $('#st-wrap').oncontextmenu = (e) => { e.preventDefault(); menuAt(e.currentTarget); };
  editor.onDidChangeModel(apply); editor.onDidChangeModelLanguage(apply);
  // ---- Copy for Claude / path:line: whole lines of the selection (or the cursor line), fenced with the file language ----
  const where = () => {
    const m = editor.getModel(), s = editor.getSelection(), a = s.startLineNumber; let b = s.endLineNumber; if (!s.isEmpty() && b > a && s.endColumn === 1) b--; // selection ending at column 1 does not include that line
    const p = pathOf(m); return { m, a, b, ref: (p ? 'workspace/' + p : 'untitled') + ':' + (a === b ? a : a + '-' + b) };
  };
  const clip = (t, ok) => navigator.clipboard.writeText(t).then(() => toast(ok, 'ok'), () => toast('Copy failed: clipboard not available'));
  const copyClaude = () => { const { m, a, b, ref } = where(), code = m.getValueInRange({ startLineNumber: a, startColumn: 1, endLineNumber: b, endColumn: m.getLineMaxColumn(b) }), f = fenceFor(code), l = m.getLanguageId();
    return clip(`${ref}\n${f}${l === 'plaintext' ? '' : l}\n${code}\n${f}\n`, `Copied ${ref} for Claude`); };
  const copyRef = () => { const { ref } = where(); return clip(ref, 'Copied ' + ref); };
  const A = (id, label, run, extra = {}) => editor.addAction({ id, label, run, ...extra });
  const grp = (order, extra = {}) => ({ contextMenuGroupId: 'qubit', contextMenuOrder: order, ...extra });
  A('qubit.runFile', 'Run File', () => runFile(), grp(1)); // Run cell / selection: the session actions of cells.js
  A('qubit.runSel', 'Run Selection in Session', () => editor.getAction('qubit.runCell').run(), grp(2, { precondition: 'editorHasSelection' }));
  A('qubit.runCellHere', 'Run Cell in Session', () => editor.getAction('qubit.runCell').run(), grp(3, { precondition: '!editorHasSelection' }));
  A('qubit.toggleWrap', 'Toggle Word Wrap', toggleWrap, grp(4, { keybindings: [M.KeyMod.Alt | M.KeyCode.KeyZ] }));
  A('qubit.copyClaude', 'Copy for Claude', copyClaude, grp(5));
  A('qubit.copyRef', 'Copy path:line', copyRef, grp(6));
  A('qubit.editorOptions', 'Editor Options...', () => { const p = editor.getScrolledVisiblePosition(editor.getPosition()), r = editor.getDomNode().getBoundingClientRect(); ctxMenu(items(), { x: r.left + (p?.left || 40), y: r.top + (p?.top || 40) + 20 }); }, grp(7));
  for (const [id, label, fn, kb] of [['minimap', 'Toggle Minimap', () => set({ minimap: !S.minimap })], ['ws', 'Toggle Render Whitespace', () => set({ ws: S.ws === 'all' ? 'selection' : 'all' })], ['ln', 'Toggle Line Numbers', () => set({ ln: S.ln === 'off' ? 'on' : 'off' })],
    ['guides', 'Toggle Bracket Pair Guides', () => set({ guides: !S.guides })], ['inc', 'Increase Font Size', () => step(1), M.KeyMod.Alt | M.KeyCode.Equal], ['dec', 'Decrease Font Size', () => step(-1), M.KeyMod.Alt | M.KeyCode.Minus], ['reset', 'Reset Editor Options', reset]])
    A('qubit.opt.' + id, label, fn, kb ? { keybindings: [kb] } : {});
  apply();
  return { toggleWrap, step, menuAt, wrap: wrapOf };
}
