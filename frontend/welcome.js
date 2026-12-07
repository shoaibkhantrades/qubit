// Empty-workspace welcome screen (no open editor tabs) + the searchable "All shortcuts" modal. SHORTCUTS is the one list both views read.
// Everything is written with textContent / createElement: file and project names are never parsed as HTML.
// keys: tokens joined by "+" (Mod = Ctrl / Cmd); a space separates the two presses of a chord. home: shown on the welcome screen, in this order.
export const SHORTCUTS = [
  { cat: 'Files', label: 'New file', keys: 'Alt+N', home: 3 },
  { cat: 'Files', label: 'New folder', keys: 'Alt+Shift+N' },
  { cat: 'Files', label: 'New untitled file', keys: 'Alt+U' },
  { cat: 'Files', label: 'Save', keys: 'Mod+S' },
  { cat: 'Files', label: 'Close tab', keys: 'Alt+W' },
  { cat: 'Files', label: 'Reopen closed tab', keys: 'Alt+Shift+T' },
  { cat: 'Files', label: 'Rename (Explorer)', keys: 'F2' },
  { cat: 'Run', label: 'Run file', keys: 'Mod+Enter', home: 1 },
  { cat: 'Run', label: 'Run cell (# %%)', keys: 'Shift+Enter' },
  { cat: 'Run', label: 'Run all cells', keys: 'Mod+Shift+Enter' },
  { cat: 'Run', label: 'Stop run', keys: 'Mod+.', home: 4 },
  { cat: 'Navigation', label: 'Quick open file', keys: 'Mod+P', home: 2 },
  { cat: 'Navigation', label: 'Switch recent tab', keys: 'Alt+Q' },
  { cat: 'Navigation', label: 'Previous / next tab', keys: 'Alt+[ / Alt+]' },
  { cat: 'Navigation', label: 'Go to tab 1 to 9', keys: 'Alt+1 to 9' },
  { cat: 'Navigation', label: 'Move tab left / right', keys: 'Alt+Shift+Left / Right' },
  { cat: 'View', label: 'Toggle terminal / panel', keys: 'Mod+J', home: 5 },
  { cat: 'View', label: 'Toggle Explorer', keys: 'Mod+B' },
  { cat: 'View', label: 'Toggle Output', keys: 'Mod+Alt+B' },
  { cat: 'View', label: 'Toggle word wrap', keys: 'Alt+Z' },
  { cat: 'View', label: 'Editor font larger / smaller', keys: 'Alt+= / Alt+-' },
  { cat: 'View', label: 'All shortcuts', keys: 'Mod+K Mod+S / ?' },
  { cat: 'Projects', label: 'New project', keys: 'Ctrl+Alt+T' },
  { cat: 'Projects', label: 'Close project', keys: 'Ctrl+Alt+W' },
  { cat: 'Projects', label: 'Reopen closed project', keys: 'Ctrl+Shift+T' },
  { cat: 'Projects', label: 'Project switcher', keys: 'Ctrl+Shift+A' },
  { cat: 'Projects', label: 'Cycle projects', keys: 'Ctrl+Tab' },
];
const CATS = ['Files', 'Run', 'Navigation', 'View', 'Projects'];
const mk = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const typing = (el) => !!el?.closest?.('input,textarea,select,[contenteditable="true"],.xterm');

let api = null; // set by initWelcome; the key handler below is registered at import time, i.e. BEFORE app.js adds its own, so Ctrl+K Ctrl+S never reaches "save"
let chord = 0;
addEventListener('keydown', (e) => {
  if (!api || e.isComposing || document.querySelector('dialog[open]')) return;
  const mod = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
  if (mod && !e.altKey && !e.shiftKey && k === 'k') { chord = performance.now(); return; } // not consumed: Monaco's own Ctrl+K chords keep working
  if (chord && mod && !e.altKey && !e.shiftKey && k === 's') {
    const ok = performance.now() - chord < 1500; chord = 0;
    if (ok) { e.preventDefault(); e.stopImmediatePropagation(); api.openAll(); }
    return;
  }
  if (!['control', 'meta', 'shift', 'alt'].includes(k)) chord = 0;
  if (e.key === '?' && !mod && !e.altKey && !typing(e.target)) { e.preventDefault(); api.openAll(); }
}, true);

export function initWelcome({ $, keys, project, recent, open, newFile, shown }) {
  const kbds = (spec) => { // "Mod+K Mod+S / ?" -> chips; "/" and " " separate alternatives / chord steps
    const f = document.createDocumentFragment();
    spec.split(' ').forEach((tok, i) => {
      if (tok === '/' || tok === 'to') { f.append(mk('span', 'sc-or', tok)); return; }
      const g = mk('span', 'sc-g'); tok.split('+').forEach((p) => g.append(mk('kbd', '', keys(p)))); if (i) f.append(' '); f.append(g);
    });
    return f;
  };
  const sub = $('#wl-sub'), box = $('#wl-recent'), list = box.querySelector('ul'), grid = $('#wl-keys');
  grid.replaceChildren(...SHORTCUTS.filter((s) => s.home).sort((a, b) => a.home - b.home).map((s) => { const d = mk('div'), dd = mk('dd'); dd.append(kbds(s.keys)); d.append(mk('dt', '', s.label), dd); return d; }));
  $('#wl-new').onclick = () => newFile();
  let dlg = null, q = null, body = null;
  function drawAll() {
    const terms = q.value.trim().toLowerCase().split(/\s+/).filter(Boolean), out = [];
    for (const cat of CATS) {
      const rows = SHORTCUTS.filter((s) => s.cat === cat && terms.every((t) => `${s.label} ${s.cat} ${s.keys.replace(/Mod/g, 'ctrl')}`.toLowerCase().includes(t)));
      if (!rows.length) continue;
      out.push(mk('h3', '', cat), ...rows.map((s) => { const r = mk('div', 'sc-r'), k = mk('span', 'sc-k'); k.append(kbds(s.keys)); r.append(mk('span', '', s.label), k); return r; }));
    }
    body.replaceChildren(...(out.length ? out : [mk('div', 'sc-none', 'No shortcut matches')]));
  }
  function openAll() {
    if (!dlg) {
      dlg = mk('dialog', 'sc'); dlg.setAttribute('aria-label', 'All shortcuts');
      const head = mk('div', 'sc-h'), x = mk('button', 'btn', 'Close'); x.type = 'button'; x.onclick = () => dlg.close();
      head.append(mk('h2', '', 'All shortcuts'), x);
      q = mk('input', 'sc-q'); q.type = 'search'; q.placeholder = 'Search shortcuts…'; q.spellcheck = false; q.autocomplete = 'off'; q.setAttribute('aria-label', 'Search shortcuts');
      body = mk('div', 'sc-list'); q.oninput = drawAll;
      dlg.append(head, q, body); document.body.append(dlg);
      dlg.addEventListener('close', () => { const t = dlg.returnTo; dlg.returnTo = null; if (t?.isConnected) t.focus?.({ preventScroll: true }); });
    }
    dlg.returnTo = document.activeElement; q.value = ''; drawAll(); dlg.showModal(); q.focus();
  }
  api = { openAll };
  $('#wl-all').onclick = openAll;
  function refresh() {
    if (!shown()) return;
    const name = project();
    sub.textContent = name ? `${name}: open a file from the Explorer, or start a new one.` : 'Open a file from the Explorer, or start a new one.';
    const files = recent();
    box.hidden = !files.length;
    list.replaceChildren(...files.map((p) => {
      const i = p.lastIndexOf('/'), li = mk('li'), b = mk('button', '', null); b.type = 'button'; b.title = p;
      b.append(mk('span', 'nm', i < 0 ? p : p.slice(i + 1)), mk('span', 'dir', i < 0 ? '' : p.slice(0, i)));
      b.onclick = () => open(p); li.append(b); return li;
    }));
  }
  addEventListener('qubit:project', () => queueMicrotask(refresh)); addEventListener('qubit:launcher', refresh); // the name may have changed in the launcher
  refresh();
  return { refresh, openAll };
}
