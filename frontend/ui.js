// Shared UI helpers (used by app.js and the pop-out window): DOM builder, token reader, icons, toast, confirm dialog, context menu.
export const $ = (s) => document.querySelector(s);
export const h = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const root = document.documentElement;
export const C = (n) => getComputedStyle(root).getPropertyValue('--' + n).trim(); // design tokens live in app.css :root
// ---- icons: 16px stroke icons, one map, no sprite ----
export const ICONS = {
  log: '<path d="M2.5 13.5h11M2.5 13.5V2.5M4.5 11.5c1.5 0 2.2-.4 3-2.4S9.5 5 13 4.5"/>', slider: '<path d="M2.5 4h11M2.5 8h11M2.5 12h11" opacity=".45"/><rect x="5" y="2.5" width="3" height="3" rx=".8"/><rect x="9" y="10.5" width="3" height="3" rx=".8"/>', pin: '<path d="M6 2.2h4M7 2.2v4.3L4.8 8.6v1h6.4v-1L9 6.5V2.2M8 9.6v4.2"/>',
  play: '<path d="M4.5 2.8v10.4l8.5-5.2z" fill="currentColor" stroke="none"/>', stop: '<rect x="3.5" y="3.5" width="9" height="9" rx="1.2" fill="currentColor" stroke="none"/>',
  file: '<path d="M4 1.8h5l3.2 3.2v9.2H4zM9 1.8V5h3.2"/>', code: '<path d="M4 1.8h5l3.2 3.2v9.2H4zM9 1.8V5h3.2M6.6 8.4 5.4 9.8l1.2 1.4M9.4 8.4l1.2 1.4-1.2 1.4"/>', text: '<path d="M4 1.8h5l3.2 3.2v9.2H4zM9 1.8V5h3.2M6 8.2h4M6 10.2h4M6 12.2h2.4"/>',
  folder: '<path d="M1.8 4.2c0-.7.5-1.2 1.2-1.2h3.3l1.4 1.5H13c.7 0 1.2.5 1.2 1.2v6.3c0 .7-.5 1.2-1.2 1.2H3c-.7 0-1.2-.5-1.2-1.2z"/>',
  'file-plus': '<path d="M4 1.8h5l3.2 3.2v9.2H4zM9 1.8V5h3.2M8.1 8v4M6.1 10h4"/>', 'folder-plus': '<path d="M1.8 4.2c0-.7.5-1.2 1.2-1.2h3.3l1.4 1.5H13c.7 0 1.2.5 1.2 1.2v6.3c0 .7-.5 1.2-1.2 1.2H3c-.7 0-1.2-.5-1.2-1.2zM8 7v4M6 9h4"/>',
  chev: '<path d="M6 3.5 10.5 8 6 12.5"/>', x: '<path d="M4 4l8 8M12 4l-8 8"/>', pencil: '<path d="M2.5 13.5l.6-3.2 7.4-7.4 2.6 2.6-7.4 7.4zM9 4.4l2.6 2.6"/>',
  trash: '<path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.4 4.5l.6 8.7h6l.6-8.7M7 7v4M9 7v4"/>', copy: '<rect x="5.5" y="5.5" width="8" height="8" rx="1.2"/><path d="M10.5 5.5v-2a1 1 0 0 0-1-1h-6a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2"/>',
  sun: '<circle cx="8" cy="8" r="2.8"/><path d="M8 1.8v1.6M8 12.6v1.6M1.8 8h1.6M12.6 8h1.6M3.6 3.6l1.1 1.1M11.3 11.3l1.1 1.1M3.6 12.4l1.1-1.1M11.3 4.7l1.1-1.1"/>', moon: '<path d="M13 9.6A5.6 5.6 0 0 1 6.4 3a5.6 5.6 0 1 0 6.6 6.6z"/>',
  left: '<path d="M10 3 5 8l5 5"/>', right: '<path d="M6 3l5 5-5 5"/>',
  ban: '<circle cx="8" cy="8" r="5.6"/><path d="M4 12 12 4"/>', expand: '<path d="M2.5 6V2.5H6M10 2.5h3.5V6M13.5 10v3.5H10M6 13.5H2.5V10"/>', shrink: '<path d="M6 2.5V6H2.5M13.5 6H10V2.5M10 13.5V10h3.5M2.5 10H6v3.5"/>',
  popout: '<path d="M9 2.5h4.5V7M13.5 2.5 7.5 8.5M12 9.5v3a1 1 0 0 1-1 1H3.5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h3"/>',
  terminal: '<rect x="1.8" y="3" width="12.4" height="10" rx="1.4"/><path d="M4.8 6.6 7 8.2 4.8 9.8M8.6 10.2h2.8"/>', prompt: '<path d="M3 4.5 7 8l-4 3.5M8.5 12h4.5"/>',
  refresh: '<path d="M13 8a5 5 0 1 1-1.6-3.7M13 2.5v3h-3"/>', collapse: '<path d="M4 2.5l4 4 4-4M4 13.5l4-4 4 4"/>', cut: '<circle cx="4.5" cy="11.5" r="1.8"/><circle cx="11.5" cy="11.5" r="1.8"/><path d="M5.8 10.2 12 2.5M10.2 10.2 4 2.5"/>',
  paste: '<rect x="3" y="3" width="10" height="11" rx="1.4"/><path d="M6 3V2h4v1M6 7h4M6 10h4"/>', alert: '<circle cx="8" cy="8" r="5.8"/><path d="M8 4.8v3.6M8 10.9v.1"/>', check: '<circle cx="8" cy="8" r="5.8"/><path d="m5.4 8.2 1.8 1.8 3.4-3.6"/>',
  'layout-left': '<rect x="2" y="3" width="12" height="10" rx="1.4"/><path d="M6 3v10"/><path class="fillp" d="M3.4 3H6v10H3.4C2.6 13 2 12.4 2 11.6V4.4C2 3.6 2.6 3 3.4 3z" fill="currentColor" fill-opacity=".4" stroke="none"/>',
  'layout-bottom': '<rect x="2" y="3" width="12" height="10" rx="1.4"/><path d="M2 9.5h12"/><path class="fillp" d="M2 9.5h12v2.1c0 .8-.6 1.4-1.4 1.4H3.4C2.6 13 2 12.4 2 11.6z" fill="currentColor" fill-opacity=".4" stroke="none"/>',
  'layout-right': '<rect x="2" y="3" width="12" height="10" rx="1.4"/><path d="M10 3v10"/><path class="fillp" d="M10 3h2.6c.8 0 1.4.6 1.4 1.4v7.2c0 .8-.6 1.4-1.4 1.4H10z" fill="currentColor" fill-opacity=".4" stroke="none"/>',
  cols: '<rect x="2" y="3" width="12" height="10" rx="1.4"/><path d="M8 3v10"/>', filter: '<path d="M2.5 3.5h11L9.5 8.5v4l-3 1v-5z"/>', download: '<path d="M8 2.5v8M4.8 7.6 8 10.8l3.2-3.2M3 13.5h10"/>', dots: '<path d="M3.5 8h.01M8 8h.01M12.5 8h.01" stroke-width="2.4" stroke-linecap="round"/>',
  chart: '<path d="M2.5 13.5h11M4.5 11V8M8 11V4.5M11.5 11V6.5"/>',
  sigma: '<path d="M12.5 3h-9l5 5-5 5h9"/>',
  plus: '<path d="M8 3v10M3 8h10"/>',
  undo: '<path d="M6.5 3.5 3 7l3.5 3.5M3.5 7H10a3.5 3.5 0 0 1 0 7H7"/>',
  info: '<circle cx="8" cy="8" r="5.8"/><path d="M8 7.2v4M8 4.9v.1"/>',
  star: '<path d="m8 2 1.8 3.8 4.2.5-3.1 2.9.8 4.1L8 11.2l-3.7 2.1.8-4.1L2 6.3l4.2-.5z"/>',
};
export const ic = (n, cls = '') => h('span', { className: 'ic ' + cls, innerHTML: `<svg viewBox="0 0 16 16" aria-hidden="true">${ICONS[n]}</svg>` });
// ---- toast, dialog (replaces alert/prompt/confirm), context menu ----
export function toast(msg, kind = 'error') {
  const t = h('div', { className: 'toast ' + kind, role: kind === 'error' ? 'alert' : 'status', onclick: () => t.remove() }, ic(kind === 'error' ? 'alert' : 'check'), h('span', { textContent: msg }));
  const box = $('#toasts'); box.append(t); while (box.children.length > 4) box.firstChild.remove();
  setTimeout(() => t.remove(), kind === 'error' ? 6000 : 2500);
}

const dlg = $('#dlg');
// ask({title, msg, value?, ok, danger}) -> true/false for confirm, trimmed string/null when `value` is given (input shown)
export function ask({ title, msg = '', value, ok = 'OK', danger, alt }) { // alt: label of a 3rd button ("Don't Save"); resolves 'alt'
  return new Promise((res) => {
    const inp = $('#dlg-i'), btn = $('#dlg-ok');
    dlg.querySelector('.alt')?.remove(); if (alt) $('#dlg-x').before(h('button', { type: 'button', className: 'btn alt', textContent: alt, onclick: () => dlg.close('alt') }));
    $('#dlg-t').textContent = title; $('#dlg-m').textContent = msg; $('#dlg-m').hidden = !msg;
    inp.hidden = value === undefined; inp.value = value ?? '';
    btn.textContent = ok; btn.className = 'btn ' + (danger ? 'danger' : 'primary');
    dlg.returnValue = ''; dlg.onclose = () => res(dlg.returnValue === 'ok' ? (value === undefined ? true : inp.value.trim()) : dlg.returnValue === 'alt' ? 'alt' : value === undefined ? false : null);
    dlg.showModal(); if (alt) btn.focus(); // Enter = the safe choice (Save), never "Don't Save"
    if (value !== undefined) { inp.focus(); inp.setSelectionRange(0, value.includes('.') ? value.lastIndexOf('.') : value.length); }
  });
}
$('#dlg-x').onclick = () => dlg.close('cancel');
dlg.onclick = (e) => { if (e.target === dlg) dlg.close('cancel'); };

const ctx = $('#ctx'); let ctxBack = null;
export function closeMenu(back) { if (ctx.hidden) return; ctx.hidden = true; if (back) ctxBack?.focus(); }
export function menu(x, y, items) { // items: [icon, label, shortcut, fn, danger?]
  ctxBack = document.activeElement;
  items = items.filter((it, i, a) => it || (i && a[i - 1] && i < a.length - 1)); // null = separator; no leading/trailing/double ones
  ctx.replaceChildren(...items.map((it) => { if (!it) return h('hr'); const [i, label, k, fn, bad] = it; return h('button', { role: 'menuitem', className: bad ? 'bad' : '', onclick: () => { closeMenu(); fn(); } }, ic(i), label, h('kbd', { textContent: k || '' })); }));
  ctx.hidden = false;
  const r = ctx.getBoundingClientRect();
  ctx.style.left = Math.max(4, Math.min(x, innerWidth - r.width - 4)) + 'px'; ctx.style.top = Math.max(4, Math.min(y, innerHeight - r.height - 4)) + 'px';
  ctx.firstChild.focus();
}
ctx.onkeydown = (e) => {
  const bs = [...ctx.querySelectorAll('button')], i = bs.indexOf(document.activeElement);
  if (e.key === 'Escape') { e.preventDefault(); closeMenu(true); } else if (e.key === 'Tab') { e.preventDefault(); closeMenu(true); }
  else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); bs[(i + (e.key === 'ArrowDown' ? 1 : bs.length - 1)) % bs.length].focus(); }
};
addEventListener('pointerdown', (e) => { if (!ctx.contains(e.target)) closeMenu(); }, true);
addEventListener('blur', () => closeMenu()); addEventListener('resize', () => closeMenu());
