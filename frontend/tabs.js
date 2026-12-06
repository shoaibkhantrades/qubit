// Editor tab system (Q2): order, render, preview / pinned / dirty, close variants, overflow, drag & drop, MRU, reopen, per-workspace restore.
// State lives in app.js's `tabs` Map (path -> {path, model, savedVer, dirty, view, preview, pinned, disk, abs, deleted, conflict, untitled}); this module owns the ORDER
// (Map insertion order, pinned first), the tab strip DOM (textContent only) and persistence (localStorage `qubit.tabs.v1.<workspace id>`).
import { ctxMenu, bindContext } from '/static/ctxmenu.js';
const MIME = 'application/x-qubit-tab', KEY = 'qubit.tabs.v1.';
const base = (p) => p.split('/').pop(), par = (p) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/')).split('/').pop() : 'workspace'), under = (p, b) => p === b || p.startsWith(b + '/');
// d: {tabs, editor, $, h, ic, ask, toast, keys, icon(name), ws(), active(), activate(path|null), save(t), run(), rename(path), reveal(path), open(path), exists(path), ensure(path), onDraw()}
export function initTabs(d) {
  const { tabs, editor, $, h, ic } = d, box = $('#tabs');
  let mruL = [], recentL = [], closed = [], dragP = null, pt = 0, ready = false, lastAct = null;
  const list = () => [...tabs.values()], nm = (t) => base(t.path), npin = (a) => a.filter((t) => t.pinned).length;
  const reorder = (a) => { a = [...a.filter((t) => t.pinned), ...a.filter((t) => !t.pinned)]; tabs.clear(); for (const t of a) tabs.set(t.path, t); }; // in place: lang.js holds this Map
  const mru = () => [...new Set([...mruL, ...tabs.keys()])].filter((p) => tabs.has(p));
  // ---- persistence ----
  const snapshot = () => { const act = d.active(); return { v: 1, active: act, mru: mru(), recent: recentL, tabs: list().filter((t) => !t.untitled).map((t) => ({ p: t.path, pin: !!t.pinned, pv: !!t.preview, view: t.path === act ? editor.saveViewState() : t.view })) }; };
  const persistNow = () => { if (!ready) return; try { localStorage.setItem(KEY + d.ws(), JSON.stringify(snapshot())); } catch { /* storage blocked or full */ } };
  const persist = () => { clearTimeout(pt); pt = setTimeout(persistNow, 400); };
  addEventListener('beforeunload', persistNow); addEventListener('pagehide', persistNow); editor.onDidChangeCursorPosition(persist); editor.onDidScrollChange(persist);
  async function restore() { // reload: reopen saved tabs that still exist on disk (never fails the boot), then the saved active tab with its view state
    let s = null; try { s = JSON.parse(localStorage.getItem(KEY + d.ws())); } catch { /* none */ }
    try {
      if (s?.v === 1 && Array.isArray(s.tabs)) {
        for (const x of s.tabs.slice(0, 40)) {
          if (typeof x?.p !== 'string' || tabs.has(x.p) || !d.exists(x.p)) continue;
          try { const t = await d.ensure(x.p); Object.assign(t, { pinned: !!x.pin, preview: !!x.pv && !x.pin, view: x.view || null }); tabs.set(x.p, t); } catch { /* unreadable now: skip */ }
        }
        reorder(list()); mruL = (s.mru || []).filter((p) => typeof p === 'string'); recentL = (s.recent || []).filter((p) => typeof p === 'string').slice(0, 50);
        const act = tabs.has(s.active) ? s.active : list().at(-1)?.path; if (act) d.activate(act);
      }
    } finally { ready = true; draw(); }
  }
  // ---- render ----
  function nav() { // overflow: chevrons only when the strip scrolls; "all open files" whenever a tab exists
    const over = box.scrollWidth > box.clientWidth + 1;
    for (const [id, dis] of [['tab-l', box.scrollLeft <= 0], ['tab-r', box.scrollLeft + box.clientWidth >= box.scrollWidth - 1]]) { const b = $('#' + id); b.hidden = !over; b.disabled = dis; }
    $('#tab-all').hidden = !tabs.size;
  }
  function draw() {
    const a = list(), act = d.active(), cnt = {}, foc = box.contains(document.activeElement) ? document.activeElement.dataset.p : null;
    for (const t of a) cnt[nm(t).toLowerCase()] = (cnt[nm(t).toLowerCase()] || 0) + 1;
    box.replaceChildren(...a.map((t) => tabEl(t, t.path === act, cnt[nm(t).toLowerCase()] > 1)));
    if (foc) [...box.children].find((e) => e.dataset.p === foc)?.focus();
    if (act !== lastAct) { lastAct = act; box.querySelector('.on')?.scrollIntoView({ block: 'nearest', inline: 'nearest' }); }
    const at = tabs.get(act); document.title = at ? `${a.some((t) => t.dirty) ? '\u25CF ' : ''}${nm(at)} - Qubit` : 'Qubit';
    nav(); d.onDraw?.();
  }
  function tabEl(t, on, dup) {
    const name = nm(t), gone = !!t.deleted, state = [t.dirty && 'unsaved', t.preview && 'preview', t.pinned && 'pinned', gone && 'deleted', t.untitled && 'untitled'].filter(Boolean);
    const el = h('div', { className: ['tab', on && 'on', t.dirty && 'dirty', t.preview && 'preview', t.pinned && 'pinned', gone && 'gone'].filter(Boolean).join(' '), title: t.path + (state.length ? ` (${state.join(', ')})` : ''),
      ariaLabel: name + (state.length ? ', ' + state.join(', ') : ''), role: 'tab', tabIndex: on ? 0 : -1, ariaSelected: on, draggable: true },
    ...[d.icon(name), h('span', { className: 'nm', textContent: name }), (dup || gone) && h('span', { className: 'dir', textContent: gone ? '(deleted)' : par(t.path) }),
      h('button', { className: 'pin', title: 'Unpin', ariaLabel: 'Unpin ' + name, tabIndex: -1, onclick: (e) => { e.stopPropagation(); pin(t.path, false); } }, ic('pin')),
      h('button', { className: 'x', title: 'Close', ariaLabel: 'Close ' + name, tabIndex: -1, onclick: (e) => { e.stopPropagation(); close(t.path); } }, h('i', { className: 'dot' }), ic('x'))].filter(Boolean));
    el.dataset.p = t.path;
    Object.assign(el, { onclick: () => d.activate(t.path), ondblclick: () => keep(t.path), onmousedown: (e) => e.button === 1 && e.preventDefault(), onauxclick: (e) => e.button === 1 && !t.pinned && close(t.path),
      onkeydown: (e) => { // roving focus; Enter / Space activate; Delete closes (not pinned); Alt combos belong to the global handler
        const els = [...box.children], i = els.indexOf(el), go = (j) => els[(j + els.length) % els.length]?.focus();
        if (e.altKey || e.ctrlKey || e.metaKey) return;
        if (e.key === 'Enter' || e.key === ' ') d.activate(t.path); else if (e.key === 'ArrowRight') go(i + 1); else if (e.key === 'ArrowLeft') go(i - 1); else if (e.key === 'Home') go(0); else if (e.key === 'End') go(els.length - 1);
        else if (e.key === 'Delete' && !t.pinned) close(t.path); else return; e.preventDefault();
      },
      ondragstart: (e) => { dragP = t.path; e.dataTransfer.setData(MIME, t.path); e.dataTransfer.effectAllowed = 'move'; setTimeout(() => el.classList.add('dragging')); },
      ondragend: () => { dragP = null; clearDrop(); el.classList.remove('dragging'); } });
    return el;
  }
  // ---- drag & drop reorder (pinned and unpinned tabs keep their zones); keyboard alternative: Alt+Shift+Left/Right ----
  const slot = (x) => { const j = [...box.children].findIndex((e) => { const r = e.getBoundingClientRect(); return x < r.left + r.width / 2; }); return j < 0 ? box.children.length : j; };
  const clearDrop = () => box.querySelectorAll('.dropL,.dropR').forEach((e) => e.classList.remove('dropL', 'dropR'));
  box.ondragover = (e) => {
    if (dragP === null || !e.dataTransfer.types.includes(MIME)) return;
    e.preventDefault(); e.dataTransfer.dropEffect = 'move'; clearDrop(); const j = slot(e.clientX), els = [...box.children], r = box.getBoundingClientRect();
    (j < els.length ? els[j] : els[els.length - 1])?.classList.add(j < els.length ? 'dropL' : 'dropR');
    if (e.clientX < r.left + 36) box.scrollLeft -= 18; else if (e.clientX > r.right - 36) box.scrollLeft += 18; // edge auto-scroll
  };
  box.ondrop = (e) => { if (dragP === null) return; e.preventDefault(); const p = dragP; dragP = null; clearDrop(); moveTo(p, slot(e.clientX)); };
  function moveTo(p, ins) { // ins = slot in the CURRENT order (0..n)
    const a = list(), t = tabs.get(p), from = a.indexOf(t); if (!t) return;
    a.splice(from, 1); if (from < ins) ins--; const n = npin(a); ins = t.pinned ? Math.min(ins, n) : Math.max(ins, n); a.splice(ins, 0, t); reorder(a); draw(); persist();
  }
  const move = (p, dir) => { const i = list().findIndex((t) => t.path === p); if (i >= 0 && i + dir >= 0 && i + dir < tabs.size) moveTo(p, dir < 0 ? i - 1 : i + 2); };
  // ---- open policy: preview (italic, replaced by the next preview) vs kept; pinned = compact, left, never closed by bulk close ----
  function place(t, preview) { // insert a NEW tab; returns the replaced preview tab (caller disposes its model after activating the new one)
    t.preview = !!preview; const a = list(), old = preview ? a.find((x) => x.preview && !x.dirty && !x.pinned && !x.conflict) : null;
    if (old) { a.splice(a.indexOf(old), 1, t); tabs.clear(); for (const x of a) tabs.set(x.path, x); mruL = mruL.filter((p) => p !== old.path); } else tabs.set(t.path, t);
    return old;
  }
  const keep = (p) => { const t = tabs.get(p); if (t?.preview) { t.preview = false; draw(); persist(); } };
  function pin(p, on = true) { const t = tabs.get(p); if (!t || !!t.pinned === on) return; const a = list().filter((x) => x !== t); t.pinned = on; if (on) t.preview = false; a.splice(npin(a), 0, t); reorder(a); draw(); persist(); }
  function touch(p) { mruL = [p, ...mruL.filter((x) => x !== p)]; recentL = [p, ...recentL.filter((x) => x !== p)].slice(0, 50); persist(); }
  // ---- close: one tab (dirty -> Save / Don't Save / Cancel), variants never touch pinned tabs, reopen stack ----
  async function close(path, o = {}) {
    const t = tabs.get(path); if (!t) return true;
    if (t.dirty && !o.discard) {
      const r = await d.ask({ title: `Save changes to ${nm(t)}?`, msg: "Your changes will be lost if you don't save them.", ok: 'Save', alt: "Don't Save" });
      if (!r) return false;
      if (r === true) { try { await d.save(t); } catch (e) { d.toast(e.message); return false; } if (t.dirty) return false; } // still dirty = Save As was cancelled
    }
    if (!tabs.has(path)) return true;
    if (!t.untitled && !t.deleted) closed = [{ path, pinned: t.pinned, view: d.active() === path ? editor.saveViewState() : t.view }, ...closed.filter((c) => c.path !== path)].slice(0, 25);
    const was = d.active() === path, next = mru().find((p) => p !== path); // closing the active tab goes to the most recently used one
    tabs.delete(path); mruL = mruL.filter((p) => p !== path);
    if (was) d.activate(next || null); else draw();
    t.model.dispose(); persist(); return true;
  }
  async function closeSet(kind, path) {
    const a = list(), i = a.findIndex((t) => t.path === path), want = { others: (t, j) => j !== i, right: (t, j) => j > i, saved: (t) => !t.dirty, all: () => true }[kind];
    for (const t of a.filter((t, j) => !t.pinned && want(t, j))) if (!(await close(t.path))) return false;
    if (kind === 'others' && tabs.has(path)) d.activate(path); return true;
  }
  async function reopen() { // Alt+Shift+T: most recently closed file that still exists
    while (closed.length) {
      const c = closed.shift(); if (tabs.has(c.path) || !d.exists(c.path)) continue;
      await d.open(c.path); const t = tabs.get(c.path); if (!t) continue;
      if (c.pinned) pin(c.path); if (c.view) { t.view = c.view; if (d.active() === c.path) editor.restoreViewState(c.view); } return true;
    }
    d.toast('No recently closed tab', 'info'); return false;
  }
  const step = (dir) => { const a = list(), i = a.findIndex((t) => t.path === d.active()); if (a.length > 1) d.activate(a[(i + dir + a.length) % a.length].path); };
  const jump = (n) => { const a = list(), t = n === 9 ? a[a.length - 1] : a[n - 1]; if (t) d.activate(t.path); }; // Alt+1..8 = nth tab, Alt+9 = last (like VS Code)
  const retarget = (src, dst) => { const f = (p) => (under(p, src) ? dst + p.slice(src.length) : p); mruL = mruL.map(f); recentL = recentL.map(f); closed = closed.map((c) => ({ ...c, path: f(c.path) })); persist(); };
  // ---- menus: tab context menu (ctxmenu.js), "all open files" dropdown ----
  const copy = (txt, msg) => navigator.clipboard.writeText(txt).then(() => d.toast(msg, 'ok'), () => d.toast('Copy failed: clipboard not available'));
  const items = (t) => {
    if (!t) return tabs.size ? [{ label: 'Close All', onClick: () => closeSet('all') }, { label: 'New Untitled File', hint: d.keys('Alt+U'), onClick: () => $('#tab-new').click() }] : [];
    const a = list(), i = a.indexOf(t), un = (x) => !x.pinned, sep = (t.abs || '').includes('\\') ? '\\' : '/';
    return [{ label: 'Close', hint: d.keys('Alt+W'), onClick: () => close(t.path) }, { label: 'Close Others', disabled: !a.some((x, j) => j !== i && un(x)), onClick: () => closeSet('others', t.path) },
      { label: 'Close to the Right', disabled: !a.some((x, j) => j > i && un(x)), onClick: () => closeSet('right', t.path) }, { label: 'Close Saved', disabled: !a.some((x) => !x.dirty && un(x)), onClick: () => closeSet('saved', t.path) },
      { label: 'Close All', disabled: !a.some(un), onClick: () => closeSet('all', t.path) }, { sep: true }, { label: t.pinned ? 'Unpin' : 'Pin', onClick: () => pin(t.path, !t.pinned) }, { sep: true },
      { label: 'Copy Path', disabled: !t.abs, onClick: () => copy(t.abs, 'Path copied') }, { label: 'Copy Relative Path', disabled: t.untitled, onClick: () => copy(t.path.replaceAll('/', sep), 'Relative path copied') }, { sep: true },
      { label: 'Rename', hint: 'F2', disabled: t.untitled, onClick: () => d.rename(t.path) }, { label: 'Run This File', disabled: !t.path.endsWith('.py'), onClick: () => { d.activate(t.path); d.run(); } },
      { label: 'Reveal in Explorer', disabled: t.untitled, onClick: () => d.reveal(t.path) }];
  };
  bindContext(box, (e) => items(tabs.get(e.target.closest?.('.tab')?.dataset.p)));
  const allMenu = (anchor) => ctxMenu(list().map((t) => ({ label: nm(t) + (t.dirty ? ' \u25CF' : ''), hint: par(t.path), checked: t.path === d.active(), onClick: () => d.activate(t.path) })), { anchor });
  const sm = () => (matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth');
  $('#tab-l').onclick = () => box.scrollBy({ left: -240, behavior: sm() }); $('#tab-r').onclick = () => box.scrollBy({ left: 240, behavior: sm() }); $('#tab-all').onclick = (e) => allMenu(e.currentTarget);
  box.onscroll = nav; new ResizeObserver(nav).observe(box);
  box.onwheel = (e) => { if (e.deltaY && !e.deltaX) { box.scrollLeft += e.deltaY; e.preventDefault(); } };
  return { draw, place, keep, pin, touch, close, closeSet, reopen, step, jump, move, restore, persist, retarget, list, mru, recent: () => recentL.filter((p) => d.exists(p)), allMenu };
}
