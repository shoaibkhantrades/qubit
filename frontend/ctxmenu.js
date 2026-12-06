// Reusable accessible context menu (Q2). ctxMenu(items, {x, y, anchor}) -> {close, el}; bindContext(el, build) wires right-click + ContextMenu / Shift+F10.
// items: {label, icon?, hint?, disabled?, checked?, danger?, onClick} | {sep:true} | {heading:'text'}. `checked` (true OR false) makes the row a menuitemcheckbox.
// One menu at a time (also closes the legacy ui.js menu). Closes on outside click, Esc, Tab, blur, scroll, resize. Esc / activation restore focus to the opener.
import { h, ic, ICONS, closeMenu } from '/static/ui.js';
let cur = null; // {el, from, close}
export const closeCtx = (back) => cur?.close(back);
export function ctxMenu(items, { x = 0, y = 0, anchor } = {}) {
  const from = cur?.el.contains(document.activeElement) ? cur.from : document.activeElement; // re-opened from inside a menu: keep the ORIGINAL opener
  closeCtx(); closeMenu();
  items = items.filter((it, i, a) => it && (!it.sep || (i > 0 && !a[i - 1].sep && a.slice(i + 1).some((n) => n && !n.sep)))); // no leading / trailing / double separators
  const el = h('div', { className: 'cm', role: 'menu', tabIndex: -1 }), rows = [];
  for (const it of items) {
    if (it.sep) { el.append(h('hr', { role: 'separator' })); continue; }
    if (it.heading) { el.append(h('div', { className: 'cm-h', role: 'presentation', textContent: it.heading })); continue; }
    const chk = it.checked !== undefined, b = h('button', { type: 'button', className: 'cm-i' + (it.danger ? ' bad' : ''), role: chk ? 'menuitemcheckbox' : 'menuitem', tabIndex: -1 },
      h('span', { className: 'cm-c' }, ...(chk ? [ic('check')] : it.icon && ICONS[it.icon] ? [ic(it.icon)] : [])), h('span', { className: 'cm-l', textContent: it.label }), h('kbd', { textContent: it.hint || '' }));
    if (chk) b.setAttribute('aria-checked', !!it.checked);
    if (it.disabled) b.setAttribute('aria-disabled', 'true');
    b.onpointerenter = () => !it.disabled && b.focus();
    b.onclick = (e) => { e.stopPropagation(); if (!it.disabled) { close(true); it.onClick?.(); } };
    b.item = it; rows.push(b); el.append(b);
  }
  if (!rows.length) return { close() {}, el };
  let closed = false;
  const live = () => rows.filter((r) => !r.item.disabled), off = [];
  function close(back) {
    if (closed) return; closed = true; cur = null; off.forEach((f) => f()); el.remove();
    const to = from?.isConnected ? from : anchor?.isConnected ? anchor : null; if (back && to) to.focus?.({ preventScroll: true });
  }
  const on = (t, ev, fn, o) => { t.addEventListener(ev, fn, o); off.push(() => t.removeEventListener(ev, fn, o)); };
  on(window, 'pointerdown', (e) => { if (!el.contains(e.target)) close(); }, true);
  on(window, 'scroll', (e) => { if (!el.contains(e.target) && !e.target?.classList?.contains('xterm-viewport')) close(); }, true);
  on(window, 'blur', () => close()); on(window, 'resize', () => close());
  on(el, 'focusout', (e) => { if (!closed && !el.contains(e.relatedTarget) && e.relatedTarget) close(); });
  let ta = '', taT = 0;
  on(el, 'keydown', (e) => {
    const l = live(), i = l.indexOf(document.activeElement), k = e.key; let used = true;
    if (k === 'ArrowDown') l[(i + 1) % l.length]?.focus(); else if (k === 'ArrowUp') l[(i < 0 ? 0 : i - 1 + l.length) % l.length]?.focus();
    else if (k === 'Home') l[0]?.focus(); else if (k === 'End') l[l.length - 1]?.focus();
    else if (k === 'Enter' || k === ' ') document.activeElement.click?.();
    else if (k === 'Escape' || k === 'Tab') close(true);
    else if (k.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) { // type-ahead: jump to the next label starting with the typed text
      ta += k.toLowerCase(); clearTimeout(taT); taT = setTimeout(() => { ta = ''; }, 700);
      const hit = (from0) => l.findIndex((r, n) => n >= from0 && r.item.label.toLowerCase().startsWith(ta)), j = hit(ta.length > 1 ? Math.max(i, 0) : i + 1);
      (l[j >= 0 ? j : hit(0)])?.focus();
    } else used = false;
    if (used) { e.preventDefault(); e.stopPropagation(); }
  });
  document.body.append(el);
  const r = el.getBoundingClientRect(), W = innerWidth, H = innerHeight;
  if (anchor) { const a = anchor.getBoundingClientRect(); x = a.left; y = a.bottom; if (y + r.height > H - 4) y = a.top - r.height; if (x + r.width > W - 4) x = a.right - r.width; }
  else { if (x + r.width > W - 4) x -= r.width; if (y + r.height > H - 4) y -= r.height; } // flip toward the free side
  el.style.left = Math.max(4, Math.min(x, W - r.width - 4)) + 'px'; el.style.top = Math.max(4, Math.min(y, H - r.height - 4)) + 'px';
  cur = { el, from, close };
  (live()[0] || el).focus();
  return { close, el };
}
// bindContext(el, build): `build(event)` -> items (empty/falsy = no menu, the browser's own menu stays). Right-click, ContextMenu key and Shift+F10.
// preventDefault only when a menu opens, and never on text inputs, so the native cut/copy/paste menu keeps working there. The innermost bound element wins.
export function bindContext(el, build) {
  const open = (e, pos) => { const items = build(e); if (!items?.length) return false; e.preventDefault(); e.stopPropagation(); ctxMenu(items, pos); return true; };
  el.addEventListener('contextmenu', (e) => { if (!e.target.closest?.('input,textarea:not(.xterm-helper-textarea),select,[contenteditable="true"]')) open(e, { x: e.clientX, y: e.clientY }); });
  el.addEventListener('keydown', (e) => { if ((e.key === 'ContextMenu' || (e.key === 'F10' && e.shiftKey)) && !e.target.closest?.('input,textarea:not(.xterm-helper-textarea),select')) open(e, { anchor: e.target.closest('[role=tab],[role=treeitem],button') || el }); });
}
