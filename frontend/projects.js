// Qubit frontend: project plumbing (Step 1.4a). Holds the active project id and attaches it to every scoped request.
// REST: api() adds the X-Qubit-Project header. WebSocket / <a href> / window.open / img+iframe src cannot send headers: use withProject(url).
// An empty id keeps the legacy (unscoped) behaviour. Step 1.4e-2 (bottom half of this file): pinned tabs, colour labels, tab context menu, reopen closed tab, project switcher, hover card, MRU cycling. /api/projects*, /api/assets* and /api/health are global and never get the project.
import { toast } from '/static/ui.js';
export const state = { list: [], active: '' };
export const getActive = () => state.active;
export function setActive(pid) {
  pid = typeof pid === 'string' ? pid : '';
  if (pid === state.active) return;
  state.active = pid;
  window.dispatchEvent(new CustomEvent('qubit:project', { detail: { id: pid } }));
}

// ---- Per-project editor/explorer state (Step 1.4c-1). ui[pid] is created lazily; app.js fills it when the user leaves a project and reads it on return ----
// tabs: the tab objects {path, dirty, model, ...} of a parked project; models: every Monaco model of the project keyed `${pid}::${path}`; restored: saved tabs (localStorage qubit.ui.<pid>) already reopened
const uis = new Map();
export const hasUi = (pid) => uis.has(pid);
// Step 1.4c-3: term {xterm, fit, socket, container, st, ro} (created lazily on the first Terminal-tab visit; app.js owns it)
// Step 1.4c-4: out {runs, sel (selected run id), tab, scroll, running + runId (the live run), stale (changed while in the background), sig (run-list signature)} = the Output panel (results.js)
// Step 1.4c-2: consoleBuffer (rendered entries, app.js caps it) / conLines, run {state,text,started,t0,timer,last} (status bar + Run/Stop), conn (status-bar socket chip), ws (this project's /ws socket) + wsTry / wsT (reconnect backoff) / wasDown
export function getUi(pid) { if (!uis.has(pid)) uis.set(pid, { tabs: [], active: null, expanded: new Set(), views: new Map(), models: new Map(), restored: false, consoleBuffer: [], conLines: 0, run: { state: 'idle', text: 'Idle', started: false, t0: 0, timer: 0, last: {} }, conn: { s: 'idle', text: 'Connecting' }, out: { runs: [], sel: null, tab: null, scroll: 0, running: false, runId: null, stale: false, sig: null }, ws: null, wsTry: 0, wsT: 0, wasDown: false, term: null }); return uis.get(pid); }
export const mkey = (pid, path) => `${pid}::${path}`;
export function trackModel(tab) { // register tab.model under `${tab.pid}::${tab.path}`; call again after the path changed
  const u = getUi(tab.pid);
  if (tab.mk && u.models.get(tab.mk) === tab.model) u.models.delete(tab.mk);
  tab.mk = mkey(tab.pid, tab.path); u.models.set(tab.mk, tab.model);
  if (!tab.tracked) { tab.tracked = true; tab.model.onWillDispose(() => { if (u.models.get(tab.mk) === tab.model) u.models.delete(tab.mk); }); }
}
export function disposeProjectUi(pid, forget = false) { // project tab closed / project deleted: dispose its models (unsaved edits are gone) and drop ui[pid]; forget also removes the saved tab list
  const u = uis.get(pid); uis.delete(pid);
  if (u) { u.out = null; clearTimeout(u.wsT); clearInterval(u.run.timer); const w = u.ws; u.ws = null; try { w?.close(); } catch { /* already closed */ }
    const t = u.term; u.term = null;
    if (t) { const o = t.socket; t.socket = null; t.st = 'dead'; if (o) { o.onopen = o.onmessage = o.onclose = null; try { o.close(); } catch { /* already closed */ } } try { t.ro?.disconnect(); t.xterm.dispose(); } catch { /* already disposed */ } t.container.remove(); } } // u.ws = null first: the socket's onclose must not reconnect
  for (const m of [...(u?.models.values() || [])]) { try { m.dispose(); } catch { /* already disposed */ } }
  if (forget) { try { localStorage.removeItem('qubit.ui.' + pid); } catch { /* storage blocked */ } }
}

const GLOBAL = /^\/api\/(projects|assets|health)(?=\/|$)/;
const pathOf = (url) => { try { return new URL(url, location.href).pathname; } catch { return String(url); } };
const isGlobal = (url) => GLOBAL.test(pathOf(url));
const token = () => document.querySelector('meta[name=qubit-token]')?.content || '';

export function api(url, opts = {}, projectId) { // fetch() + project header (+ session token unless the caller set one); returns the Response. projectId (string) overrides the active project for this one call
  const headers = new Headers(opts.headers || {}), t = token(), pid = typeof projectId === 'string' ? projectId : state.active;
  if (t && !headers.has('X-Qubit-Token')) headers.set('X-Qubit-Token', t);
  if (pid && !isGlobal(url)) headers.set('X-Qubit-Project', pid);
  return fetch(url, { ...opts, headers });
}

export function withProject(url, projectId) { // append ?project=<id> / &project=<id> (before any #fragment); projectId (string) overrides the active project
  const s = String(url), pid = typeof projectId === 'string' ? projectId : state.active;
  if (!pid || isGlobal(s)) return url;
  const i = s.indexOf('#'), base = i < 0 ? s : s.slice(0, i), hash = i < 0 ? '' : s.slice(i);
  const sep = /[?&]$/.test(base) ? '' : base.includes('?') ? '&' : '?';
  return `${base}${sep}project=${encodeURIComponent(pid)}${hash}`;
}

// GET /api/projects -> state.list; active = the server's remembered active project (desktop_state), else "default". Never throws.
export async function loadProjects() {
  const get = async (u) => { const r = await api(u); if (!r.ok) throw new Error(r.statusText); return r.json(); };
  let list = [], act = '';
  try {
    const j = await get('/api/projects');
    list = Array.isArray(j) ? j : Array.isArray(j?.projects) ? j.projects : [];
    act = j?.active ?? j?.state?.active ?? '';
    if (typeof act !== 'string' || !act) act = (await get('/api/projects/state').catch(() => null))?.active ?? ''; // desktop_state: {open, active}
  } catch { /* server without projects: legacy mode below */ }
  state.list = list;
  setActive(list.some((p) => p?.id === act) ? act : 'default');
  return state.list;
}

// ---- Title bar (Steps 1.4b / 1.4b2): the project tabs live inside the custom title row (#top) next to the window controls. Only chrome: switching the content is Step 1.4c ----
// Server contract used here. Only GET /api/projects and GET /api/projects/state are confirmed by loadProjects(); the rest is the REST convention.
// Each entry lists candidate [method, url] pairs, tried in order ONLY when the server says the route does not exist (405, or FastAPI's plain 404 "Not Found").
const pu = (id) => `/api/projects/${encodeURIComponent(id)}`;
const ROUTES = {
  create: () => [['POST', '/api/projects']],                                                        // body {name} -> project meta
  rename: (id) => [['PATCH', pu(id)], ['PUT', pu(id)], ['POST', pu(id) + '/rename']],               // body {name}
  remove: (id) => [['DELETE', pu(id)], ['POST', pu(id) + '/delete']],
  state: () => [['PUT', '/api/projects/state'], ['POST', '/api/projects/state']],                   // body {open: [ids], active: id}
};
const RUNS_URL = '/api/runs', POLL_MS = 3000; // GET with X-Qubit-Project; a run counts as live when an item has status/state "running" (or running: true)

const pref = {}; // which candidate worked last, per route
const errText = (j, r) => typeof j?.detail === 'string' ? j.detail : Array.isArray(j?.detail) ? j.detail.map((d) => d?.msg).filter(Boolean).join('; ') : j?.error || j?.message || r.statusText || `HTTP ${r.status}`;
async function call(key, arg, body) { // JSON request to a ROUTES entry; returns the parsed body (or null); throws Error(server message)
  const cands = ROUTES[key](arg), n = cands.length;
  let first = null;
  for (let k = 0; k < n; k++) {
    const i = ((pref[key] || 0) + k) % n, [method, url] = cands[i], has = body !== undefined;
    const r = await api(url, { method, headers: has ? { 'Content-Type': 'application/json' } : {}, body: has ? JSON.stringify(body) : undefined });
    const j = await r.json().catch(() => null);
    if (r.status === 405 || (r.status === 404 && (j == null || j.detail === 'Not Found'))) { first ||= new Error(`${method} ${url} is not available on the server (HTTP ${r.status})`); continue; }
    if (!r.ok) throw new Error(errText(j, r));
    pref[key] = i;
    return j;
  }
  throw first;
}

const mk = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }; // textContent only: project names are never parsed as HTML
const projOf = (id) => state.list.find((p) => p?.id === id);
const nameOf = (id) => projOf(id)?.name || id;
const sel = (id) => `[data-id="${CSS.escape(id)}"]`;
let bar, app, strip, wrapEl, navL, navR, menu, menuBtn, errBox, inited = false, winInited = false;
let open = [], running = new Set(), runsMissing = false, polling = false, menuOpen = false, saveChain = Promise.resolve();
// Step 1.4e-2: pinned = subset of open (always the leftmost tabs) | closed = closed project ids, newest last, max MAX_CLOSED | mru = most recently used first | listAt = last project list refresh
let pinned = new Set(), closed = [], mru = [], listAt = 0;

function persist() { // open tabs + active id -> desktop_state; serialized so the last write wins
  const body = { open: [...open], active: state.active || null, pinned: open.filter((id) => pinned.has(id)), closed_stack: [...closed] };
  saveChain = saveChain.then(() => call('state', undefined, body)).catch((e) => console.warn('Qubit: could not save the open project tabs:', e.message));
}
async function reloadList() { // GET /api/projects -> state.list
  const r = await api('/api/projects');
  if (!r.ok) throw new Error(r.statusText);
  const j = await r.json();
  state.list = Array.isArray(j) ? j : Array.isArray(j?.projects) ? j.projects : [];
  listAt = Date.now();
}

function showErr(anchor, msg) { // one inline error bubble under the bar, aligned to the input it belongs to
  if (!anchor || !msg) { errBox.hidden = true; return; }
  errBox.textContent = msg; errBox.hidden = false;
  const b = app.getBoundingClientRect(), a = anchor.getBoundingClientRect();
  errBox.style.left = Math.max(0, Math.min(a.left - b.left, b.width - errBox.offsetWidth - 8)) + 'px';
}

function tabEl(id) {
  const name = nameOf(id), t = mk('div', 'pb-tab'), x = mk('button', 'x', '×');
  t.dataset.id = id; t.setAttribute('role', 'tab'); t.setAttribute('aria-label', name); // no native title: the hover card (Step 1.4e-2) shows the details
  x.type = 'button'; x.tabIndex = -1; x.setAttribute('aria-label', 'Close tab'); x.title = 'Close tab (Ctrl+Alt+W)';
  t.append(mk('i', 'dot'));
  if (pinned.has(id)) { t.classList.add('pinned'); t.append(pinIcon('pinic pin')); } // pinned: icon only (CSS hides the name and the x)
  t.append(mk('span', 'nm', name), x);
  return t;
}
const tabIds = () => [...strip.querySelectorAll('.pb-tab:not(.new)')].map((t) => t.dataset.id);
const sameTabs = () => { const a = tabIds(); return a.length === open.length && a.every((id, i) => id === open[i]); };
const reveal = (id) => strip.querySelector('.pb-tab' + sel(id))?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
function paint() { // classes only (no rebuild): keeps focus and an open rename field
  const solo = open.length < 2;
  for (const t of strip.querySelectorAll('.pb-tab:not(.new)')) {
    const on = t.dataset.id === state.active;
    t.classList.toggle('on', on); t.classList.toggle('solo', solo); t.setAttribute('aria-selected', String(on)); t.tabIndex = on ? 0 : -1;
    t.toggleAttribute('data-run', running.has(t.dataset.id));
    tint(t, projOf(t.dataset.id));
  }
  syncChip();
}
function render(focusId) {
  strip.replaceChildren(...open.map(tabEl));
  paint(); navUpdate();
  if (focusId) strip.querySelector('.pb-tab' + sel(focusId))?.focus();
}

function navUpdate() { // ‹ › only while tabs overflow, and only on the side that still has hidden tabs
  if (!strip) return;
  const over = strip.scrollWidth > strip.clientWidth + 1;
  navL.hidden = !over || strip.scrollLeft < 2;
  navR.hidden = !over || strip.scrollLeft + strip.clientWidth >= strip.scrollWidth - 2;
}

// ---- drag to reorder: the dragged tab follows the pointer (translateX, no ghost); neighbours swap when its centre crosses theirs ----
let drag = null, swallowClick = false;
const tabsOnly = () => [...strip.querySelectorAll('.pb-tab:not(.new)')];
const midOf = (el) => { const r = el.getBoundingClientRect(); return r.left + r.width / 2; };
function dragDown(e) {
  if (e.button !== 0 || e.target.closest('.x, input')) return;
  const t = e.target.closest('.pb-tab:not(.new)');
  if (!t || open.length < 2 || t.querySelector('input')) return;
  hoverHide();
  drag = { t, id: t.dataset.id, pid: e.pointerId, x0: e.clientX, left0: t.getBoundingClientRect().left, on: false };
  addEventListener('pointermove', dragMove); addEventListener('pointerup', dragUp); addEventListener('pointercancel', dragUp); addEventListener('keydown', dragKey, true);
}
function dragMove(e) {
  if (!drag || e.pointerId !== drag.pid) return;
  if (!drag.on) {
    if (Math.abs(e.clientX - drag.x0) < 5) return; // below the threshold it is still a click / double-click
    drag.on = true; strip.classList.add('dragging'); drag.t.classList.add('drag');
    try { drag.t.setPointerCapture(e.pointerId); } catch { /* window-level listeners still work */ }
  }
  const r = strip.getBoundingClientRect();
  if (e.clientX < r.left + 24) strip.scrollLeft -= 14; else if (e.clientX > r.right - 24) strip.scrollLeft += 14; // edge auto-scroll
  const t = drag.t, w = t.offsetWidth, pin = pinned.has(drag.id);
  let want = Math.max(r.left, Math.min(r.right - w, drag.left0 + e.clientX - drag.x0));
  t.style.transform = '';
  const before = new Map(tabsOnly().map((x) => [x, x.getBoundingClientRect().left])); // FLIP: neighbours slide to their new slot (CSS transform transition, 150ms)
  const grp = tabsOnly().filter((x) => pinned.has(x.dataset.id) === pin), lo = grp[0].getBoundingClientRect().left, hi = grp[grp.length - 1].getBoundingClientRect().right; // a tab stays inside its own group: pinned | unpinned
  want = Math.max(lo, Math.min(hi - w, want));
  for (let n = tabsOnly().length; n-- > 0;) { // swap with a neighbour of the same group once the dragged centre passes its centre
    const c = want + w / 2, p = t.previousElementSibling, nx = t.nextElementSibling;
    if (p?.classList.contains('pb-tab') && pinned.has(p.dataset.id) === pin && c < midOf(p)) strip.insertBefore(t, p);
    else if (nx?.classList.contains('pb-tab') && !nx.classList.contains('new') && pinned.has(nx.dataset.id) === pin && c > midOf(nx)) nx.after(t);
    else break;
  }
  for (const x of tabsOnly()) {
    if (x === t) continue;
    const dx = before.get(x) - x.getBoundingClientRect().left;
    if (Math.abs(dx) > 0.5) { x.style.transition = 'none'; x.style.transform = `translateX(${dx}px)`; x.getBoundingClientRect(); x.style.transition = ''; x.style.transform = ''; }
  }
  t.style.transform = `translateX(${want - t.getBoundingClientRect().left}px)`;
}
function dragKey(e) { if (e.key === 'Escape' && drag?.on) { e.preventDefault(); e.stopPropagation(); dragEnd(true); } }
const dragUp = (e) => { if (drag && e.pointerId === drag.pid) dragEnd(e.type === 'pointercancel'); };
function dragEnd(cancel) {
  const d = drag; drag = null;
  removeEventListener('pointermove', dragMove); removeEventListener('pointerup', dragUp); removeEventListener('pointercancel', dragUp); removeEventListener('keydown', dragKey, true);
  if (!d?.on) return;
  swallowClick = true; setTimeout(() => { swallowClick = false; }, 0); // the click that follows the drop must not activate / rename
  strip.classList.remove('dragging'); d.t.classList.remove('drag'); d.t.style.transform = '';
  if (cancel) { render(); return; }
  const ids = tabsOnly().map((t) => t.dataset.id), changed = ids.join('\n') !== open.join('\n');
  open = ids;
  if (d.id !== state.active) setActive(d.id); // dropping a tab also activates it; the "qubit:project" handler repaints + persists
  else if (changed) persist();
  navUpdate();
}

function activate(id) { // open (if needed) and activate; setActive() fires "qubit:project", whose handler repaints + persists
  const added = !open.includes(id);
  if (added) { open.push(id); closed = closed.filter((x) => x !== id); } // a reopened project leaves the closed stack
  if (id !== state.active) setActive(id);
  else if (added) { render(); persist(); }
  reveal(id);
}
function closeTabs(ids, keep) { // closes tabs only (projects stay on disk); at least one tab always stays. keep: the tab to activate if the active one is among them
  const gone = ids.filter((id, k) => open.includes(id) && ids.indexOf(id) === k);
  if (!gone.length || gone.length >= open.length) return;
  const wasActive = gone.includes(state.active), i = open.indexOf(state.active), hadFocus = strip.contains(document.activeElement);
  hoverHide();
  for (const id of gone) { pushClosed(id); pinned.delete(id); mru = mru.filter((x) => x !== id); disposeProjectUi(id); } // before setActive(): the handler must not park a project that is gone
  open = open.filter((id) => !gone.includes(id));
  const next = !wasActive ? state.active : keep && open.includes(keep) ? keep : open[Math.min(Math.max(i, 0), open.length - 1)];
  render(hadFocus ? next : '');
  if (wasActive) setActive(next); else persist();
}
const closeTab = (id = state.active) => closeTabs([id]);

function inlineInput(inp, submit, finish) { // Enter = submit (errors stay inline and keep the field), Esc / blur = cancel
  let busy = false, done = false;
  const end = (how) => { if (done) return; done = true; showErr(null); finish(how); };
  inp.maxLength = 80; inp.spellcheck = false; inp.autocomplete = 'off';
  inp.oninput = () => showErr(null);
  inp.onblur = () => { if (!busy) end('blur'); };
  inp.onkeydown = async (e) => {
    e.stopPropagation(); // typing must never reach the tab-strip / global shortcut handlers
    if (e.key === 'Escape') { e.preventDefault(); end('esc'); return; }
    if (e.key !== 'Enter' || e.isComposing) return;
    e.preventDefault();
    if (busy) return;
    const v = inp.value.trim();
    if (!v) { showErr(inp, 'Name cannot be empty'); return; }
    busy = true; inp.readOnly = true;
    try { await submit(v); end('ok'); } catch (err) { busy = false; inp.readOnly = false; showErr(inp, err.message || 'Failed'); inp.focus(); }
  };
}

function startRename(id) {
  const t = strip.querySelector('.pb-tab' + sel(id)), nm = t?.querySelector('.nm');
  if (!nm) return;
  const inp = mk('input', 'rin'), old = nameOf(id);
  t.classList.add('ren'); // a pinned (icon-only) tab widens while its name is edited
  inp.value = old; inp.setAttribute('aria-label', 'Project name');
  nm.replaceWith(inp); inp.focus(); inp.select();
  inlineInput(inp, async (name) => {
    if (name === old) return;
    const j = await call('rename', id, { name }), m = j?.project ?? j, p = state.list.find((q) => q?.id === id);
    if (p) p.name = typeof m?.name === 'string' && m.name ? m.name : name;
  }, (how) => {
    if (how === 'ok') render(id); // names changed: rebuild
    else { t.classList.remove('ren'); inp.replaceWith(nm); if (how === 'esc') t.focus(); } // cancelled: put the label back in place (no rebuild, so a click on another tab still lands)
  });
}

async function createProject(name) { // returns the new project's id
  let j;
  if (name) j = await call('create', undefined, { name });
  else { // no name: ask the server to auto-name (name: null). If this server build rejects null, pick the next free "New Project N" here instead
    try { j = await call('create', undefined, { name: null }); }
    catch { await reloadList().catch(() => {}); const used = new Set(state.list.map((p) => String(p?.name).toLowerCase())); let n = 1, nm = 'New Project'; while (used.has(nm.toLowerCase())) nm = `New Project ${++n}`; j = await call('create', undefined, { name: nm }); }
  }
  const m = j?.project ?? j, before = new Set(state.list.map((p) => p?.id));
  let id = typeof m?.id === 'string' ? m.id : '';
  try { await reloadList(); } catch { if (id && !state.list.some((p) => p?.id === id)) state.list.push({ id, name: m.name || name || id }); }
  if (!id) id = state.list.find((p) => p?.id && !before.has(p.id))?.id || '';
  if (!id) throw new Error('The project was created, but its id could not be determined');
  return id;
}
let creating = false;
async function newProject() { // Step 1.4d-2: no name prompt; the server names it ("New Project", "New Project 2", ...) and seeds main.py
  toggleMenu(false);
  if (creating) return;
  creating = true; showErr(null);
  const add = document.getElementById('pb-add'); add.disabled = true;
  try {
    const id = await createProject('');
    window.dispatchEvent(new CustomEvent('qubit:open-file', { detail: { id, path: 'main.py' } })); // app.js opens main.py once the new project's tree is loaded
    activate(id);
  } catch (e) { showErr(add, e.message || 'Could not create the project'); setTimeout(() => showErr(null), 5000); }
  finally { creating = false; add.disabled = false; }
}

async function deleteProject(id) { // existing delete route, then drop its tab (+ activate a neighbour if it was the active one)
  const i = open.indexOf(id), wasActive = id === state.active;
  await call('remove', id);
  disposeProjectUi(id, true);
  pinned.delete(id); closed = closed.filter((x) => x !== id); mru = mru.filter((x) => x !== id);
  state.list = state.list.filter((p) => p?.id !== id);
  await reloadList().catch(() => {}); // sync with disk when possible
  open = open.filter((x) => state.list.some((p) => p?.id === x));
  if (!open.length && state.list.length) open.push(state.list[0].id);
  let next = state.active;
  if (wasActive || !open.includes(next)) next = open[Math.max(0, Math.min(i, open.length - 1))];
  render();
  if (next && next !== state.active) setActive(next); else persist();
}

function toggleMenu(force) {
  menuOpen = force ?? !menuOpen;
  menu.hidden = !menuOpen; menuBtn.setAttribute('aria-expanded', String(menuOpen));
  if (menuOpen) { showErr(null); menuClose(); hoverHide(); renderMenu(); refreshSoon(() => { if (menuOpen && !menu.querySelector('.ask')) renderMenu(); }); }
}
function renderMenu(confirmId = '', err = '') {
  menu.replaceChildren();
  for (const [label, fn, off, tip] of [['New Project', newProject], ['Open Project…', () => openProjectDialog()], ['Reopen closed tab', reopenClosed, !validClosed().length, 'Ctrl+Shift+T']]) { // Step 1.4d-2 / 1.4e-2
    const b = mk('button', 'pb-act', label); b.type = 'button'; b.disabled = !!off; if (tip) b.title = tip; b.onclick = () => { toggleMenu(false); fn(); }; menu.append(b);
  }
  menu.append(mk('hr', 'pb-sep'));
  if (!state.list.length) menu.append(mk('div', 'pb-empty', 'No projects'));
  for (const p of state.list) {
    const row = mk('div', 'pb-row');
    if (p.id === state.active) row.classList.add('on');
    if (p.id === confirmId) { // in-UI confirm: no window.confirm (may be blocked in pywebview)
      const yes = mk('button', 'pb-yes', 'Delete'), no = mk('button', 'pb-no', 'Cancel');
      yes.type = no.type = 'button';
      row.classList.add('ask');
      row.append(mk('span', 'pb-q', `Delete “${p.name}” and all its files?`), yes, no);
      if (err) row.append(mk('div', 'pb-rowerr', err));
      no.onclick = () => renderMenu();
      yes.onclick = async () => {
        yes.disabled = no.disabled = true;
        try { await deleteProject(p.id); renderMenu(); } catch (e) { renderMenu(p.id, e.message || 'Delete failed'); }
      };
      menu.append(row); yes.focus();
      continue;
    }
    const b = mk('button', 'pb-open'), d = mk('button', 'pb-del', 'Delete');
    b.type = d.type = 'button';
    const cd = cdot(p); if (cd) b.append(cd);
    b.append(mk('span', 'nm', p.name));
    if (open.includes(p.id)) b.append(mk('span', 'pb-tag', 'open'));
    b.title = p.name;
    d.title = state.list.length < 2 ? 'The last project cannot be deleted' : `Delete ${p.name}`; d.disabled = state.list.length < 2;
    b.onclick = () => { toggleMenu(false); activate(p.id); };
    d.onclick = () => renderMenu(p.id);
    row.append(b, d); menu.append(row);
  }
}

const isRun = (x) => !!x && (x.status === 'running' || x.state === 'running' || x.running === true);
const anyRunning = (j) => Array.isArray(j) ? j.some(isRun) : Array.isArray(j?.runs) ? j.runs.some(isRun) : isRun(j);
function trackRuns(id, j) { // Step 1.4c-4: keep ui[id].out (running flag, live run id) fresh for background projects; tell results.js when a project's run list changed
  const list = Array.isArray(j) ? j : Array.isArray(j?.runs) ? j.runs : null;
  if (!list || !hasUi(id)) return;
  const o = getUi(id).out, live = list.find(isRun), sig = list.map((m) => `${m?.id}:${isRun(m) ? 1 : 0}`).join(','), prev = o.sig;
  o.running = !!live; o.sig = sig;
  if (live) o.runId = live.id; else if (list[0]) o.runId = list[0].id; // not running: the newest run (just finished) is what the project shows when switched back to
  if (prev == null || prev === sig) return; // first poll only learns the baseline
  if (id !== state.active) o.stale = true;
  window.dispatchEvent(new CustomEvent('qubit:runs', { detail: { id } }));
}
async function pollRuns() { // one GET per OPEN project (explicit project override), every POLL_MS, paused while the window is hidden
  if (document.hidden || polling || runsMissing || !open.length) return;
  polling = true;
  try {
    const ids = [...open];
    const res = await Promise.all(ids.map(async (id) => {
      try {
        const r = await api(RUNS_URL, {}, id), j = await r.json().catch(() => null);
        if (r.status === 405 || (r.status === 404 && (j == null || j.detail === 'Not Found'))) return 'missing';
        if (r.ok) trackRuns(id, j);
        return r.ok && anyRunning(j);
      } catch { return false; }
    }));
    if (res.every((v) => v === 'missing')) { runsMissing = true; console.warn(`Qubit: ${RUNS_URL} does not exist on the server; running dots are disabled (see RUNS_URL in projects.js)`); }
    running = new Set(ids.filter((_, k) => res[k] === true));
    paint();
  } finally { polling = false; }
}

// ---- Step 1.4d-2: Open Project modal + the one shared Import Folder flow ----
const inPywebview = () => typeof window.pywebview?.api?.pick_folder === 'function';
const when = (v) => { const d = dateOf(v); return d ? d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }) : ''; };
function metaLine(p) { // whatever /api/projects returns: a file count if present, else the last-modified date
  const n = ['file_count', 'files_count', 'n_files', 'files'].map((k) => p?.[k]).find((v) => Number.isInteger(v)), d = when(p?.last_modified ?? (p?.updated_at || p?.created_at));
  return [n != null ? `${n} file${n === 1 ? '' : 's'}` : '', d ? `Modified ${d}` : ''].filter(Boolean).join(' · ');
}
let importing = false;
async function importFolder(h) { // THE import flow. h = host UI from importBlock(): welcome screen and modal both use it
  if (importing) return;
  let path = '';
  if (inPywebview()) {
    try { path = await window.pywebview.api.pick_folder(); } catch (e) { h.say(`Could not open the folder picker: ${e?.message || e}`, true); return; }
    if (!path) return; // picker cancelled
  } else { path = h.typed(); if (!path) { h.reveal(); return; } } // browsers cannot give real paths: paste one
  importing = true; h.busy(true); h.say('Copying…', false, true);
  try {
    const r = await api('/api/projects/import', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path }) });
    const j = await r.json().catch(() => null);
    if (!r.ok) throw new Error(errText(j, r));
    const m = j?.project ?? j, before = new Set(state.list.map((p) => p?.id));
    let id = typeof m?.id === 'string' ? m.id : '';
    try { await reloadList(); } catch { if (id && !state.list.some((p) => p?.id === id)) state.list.push({ id, name: m.name || id }); }
    if (!id) id = state.list.find((p) => p?.id && !before.has(p.id))?.id || '';
    if (!id) throw new Error('The folder was copied, but the new project could not be found');
    h.say(''); h.done(); activate(id); toast('Copied into Qubit projects', 'ok');
  } catch (e) { h.say(e.message || 'Import failed', true); } // a 400 keeps the host open with the server's message
  finally { importing = false; h.busy(false); }
}
function importBlock(scope) { // inline status line + (browser mode) a path box. scope: element whose buttons/inputs are disabled while copying
  const el = mk('div', 'imp'), row = mk('div', 'imp-row'), inp = mk('input', 'imp-in'), go = mk('button', 'btn primary', 'Copy'), msg = mk('div', 'imp-msg');
  inp.type = 'text'; inp.spellcheck = false; inp.autocomplete = 'off'; inp.placeholder = 'Paste a folder path, e.g. D:\\Work\\my-project'; inp.setAttribute('aria-label', 'Folder path to import');
  go.type = 'button'; row.hidden = msg.hidden = true; msg.setAttribute('role', 'status'); row.append(inp, go); el.append(row, msg);
  const h = {
    el, done: () => {}, typed: () => inp.value.trim(), trigger: () => importFolder(h),
    reveal: () => { row.hidden = false; inp.focus(); },
    say: (t, bad = false, spin = false) => { msg.textContent = t; msg.hidden = !t; msg.classList.toggle('bad', bad); msg.classList.toggle('spin', spin); },
    busy: (on) => { for (const b of scope().querySelectorAll('button, input')) b.disabled = on; if (!on) inp.focus?.(); },
  };
  go.onclick = () => h.trigger();
  inp.onkeydown = (e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); h.trigger(); } };
  inp.oninput = () => { if (msg.classList.contains('bad')) h.say(''); };
  return h;
}

let dlgEl = null;
function openProjectDialog({ importNow = false } = {}) {
  if (dlgEl) { dlgEl.close(); }
  const d = dlgEl = mk('dialog', 'pj'), head = mk('div', 'pj-h'), imp = mk('button', 'btn pj-imp', 'Import Folder'), q = mk('input', 'pj-q'), grid = mk('div', 'pj-grid');
  imp.type = 'button'; q.type = 'search'; q.placeholder = 'Search projects…'; q.spellcheck = false; q.autocomplete = 'off'; q.setAttribute('aria-label', 'Search projects');
  grid.setAttribute('role', 'listbox'); grid.setAttribute('aria-label', 'Projects');
  const title = mk('h2', '', 'Open Project'); title.id = 'pj-t'; d.setAttribute('aria-labelledby', 'pj-t');
  const h = importBlock(() => d); h.done = () => d.close();
  head.append(title, imp); d.append(head, q, h.el, grid);
  let shown = [], at = 0;
  const mark = () => { [...grid.children].forEach((c, i) => { c.setAttribute('aria-selected', String(i === at)); if (i === at) c.scrollIntoView?.({ block: 'nearest' }); }); };
  const pick = (p) => { d.close(); activate(p.id); };
  function draw() {
    const t = q.value.trim().toLowerCase();
    shown = state.list.filter((p) => p && (!t || String(p.name).toLowerCase().includes(t) || String(p.id).toLowerCase().includes(t)));
    at = Math.max(0, Math.min(at, shown.length - 1));
    grid.replaceChildren(...shown.map((p) => {
      const c = mk('button', 'pj-card'), top = mk('span', 'pj-top');
      c.type = 'button'; c.tabIndex = -1; c.setAttribute('role', 'option'); c.title = p.name;
      const cd = cdot(p); if (cd) top.append(cd);
      top.append(mk('span', 'nm', p.name));
      if (open.includes(p.id)) top.append(mk('span', 'pj-tag', p.id === state.active ? 'active' : 'open'));
      c.append(top, mk('span', 'pj-meta', metaLine(p) || p.id));
      c.onclick = () => pick(p);
      return c;
    }));
    if (!shown.length) grid.append(mk('div', 'pj-none', state.list.length ? 'No project matches your search' : 'No projects'));
    mark();
  }
  q.oninput = () => { at = 0; draw(); };
  q.onkeydown = (e) => {
    e.stopPropagation(); // typing never reaches the global shortcuts
    const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: 2, ArrowUp: -2 }[e.key]; // two columns
    if (step) { e.preventDefault(); if (shown.length) { at = Math.max(0, Math.min(shown.length - 1, at + step)); mark(); } }
    else if (e.key === 'Enter' && !e.isComposing && shown[at]) { e.preventDefault(); pick(shown[at]); }
  };
  imp.onclick = () => h.trigger();
  d.addEventListener('cancel', (e) => { if (importing) e.preventDefault(); }); // Esc: closes, except while copying
  d.addEventListener('mousedown', (e) => { if (e.target === d && !importing) d.close(); }); // backdrop click
  d.addEventListener('close', () => { d.remove(); if (dlgEl === d) dlgEl = null; });
  document.body.append(d); d.showModal(); draw(); q.focus();
  reloadList().then(draw).catch(() => {}); // fresh counts / dates
  if (importNow) h.trigger();
}

// ---- Window controls (frameless pywebview window). Hidden in a browser and with QUBIT_NATIVE_FRAME=1 (no JS bridge then) ----
function initWindowControls() {
  const wc = document.getElementById('wc');
  if (!wc || winInited) return;
  winInited = true;
  const api = () => window.pywebview?.api, ready = () => typeof api()?.toggle_maximize === 'function';
  const mx = document.getElementById('wc-max');
  const sync = async () => {
    try {
      const m = !!(await api().is_maximized());
      wc.toggleAttribute('data-max', m);
      const l = m ? 'Restore' : 'Maximize'; mx.title = l; mx.setAttribute('aria-label', l);
    } catch { /* bridge gone (window closing) */ }
  };
  const toggle = async () => { try { const m = !!(await api().toggle_maximize()); wc.toggleAttribute('data-max', m); sync(); } catch { /* ignore */ } };
  const show = () => { if (!ready()) return; wc.hidden = false; sync(); };
  if (window.pywebview) show();
  addEventListener('pywebviewready', show);
  document.getElementById('wc-min').addEventListener('click', () => { try { api().minimize(); } catch { /* ignore */ } });
  mx.addEventListener('click', toggle);
  document.getElementById('wc-close').addEventListener('click', () => { try { api().close(); } catch { /* ignore */ } });
  let rz = 0; addEventListener('resize', () => { if (!ready()) return; clearTimeout(rz); rz = setTimeout(sync, 150); }); // Win+Up, edge snapping, ...
  // double-click on the drag region = maximize / restore. Detected on mousedown pairs: pywebview starts a native move on the first press, which can swallow the "dblclick" event
  let last = { t: 0, x: 0, y: 0 }, done = 0;
  const twice = (e) => {
    if (!ready() || !e.target.closest?.('.pywebview-drag-region')) return;
    if (e.type === 'dblclick') { if (performance.now() - done > 600) { done = performance.now(); toggle(); } return; }
    if (e.button !== 0) return;
    const now = performance.now(), hit = now - last.t < 450 && Math.abs(e.clientX - last.x) < 6 && Math.abs(e.clientY - last.y) < 6;
    last = hit ? { t: 0, x: 0, y: 0 } : { t: now, x: e.clientX, y: e.clientY };
    if (hit) { done = now; toggle(); }
  };
  document.addEventListener('mousedown', twice); document.addEventListener('dblclick', twice);
}

// ---- Step 1.4e-2: advanced project tabs. Pinned tabs, colour label, context menu, reopen closed tab, project switcher, hover card, MRU cycling.
// Names and paths are only ever shown through textContent (mk). Server contract (Step 1.4e-1): PATCH /api/projects/{id} {color}, POST .../duplicate, GET .../export; desktop_state carries pinned + closed_stack.
const COLORS = ['red', 'orange', 'yellow', 'green', 'teal', 'blue', 'purple', 'pink'], MAX_CLOSED = 10, SVGNS = 'http://www.w3.org/2000/svg';
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
const colorOf = (p) => { // CSS colour for a project's label: a palette name -> its theme token; a #hex is accepted as is; anything else = no colour (CSS shows the neutral default label)
  const c = typeof p?.color === 'string' ? p.color.trim().toLowerCase() : '';
  return COLORS.includes(c) ? `var(--pc-${c})` : /^#[0-9a-f]{3,8}$/.test(c) ? c : '';
};
function tint(el, p) { const c = colorOf(p); if (c) { el.style.setProperty('--pc', c); el.dataset.pc = ''; } else { el.style.removeProperty('--pc'); delete el.dataset.pc; } }
function cdot(p) { const c = colorOf(p); if (!c) return null; const d = mk('i', 'cdot'); d.style.setProperty('--pc', c); return d; }
function pinIcon(cls) { const s = mk('span', cls), v = document.createElementNS(SVGNS, 'svg'), p = document.createElementNS(SVGNS, 'path'); v.setAttribute('viewBox', '0 0 16 16'); v.setAttribute('aria-hidden', 'true'); p.setAttribute('d', 'M6.2 2h3.6l-.4 4.3L12 8.6V10H4V8.6l2.6-2.3zM8 10v4.5'); v.append(p); s.append(v); return s; }
const dateOf = (v) => { // ISO string, epoch seconds or epoch milliseconds -> Date | null
  if (v == null || v === '') return null;
  const n = typeof v === 'string' && /^\d+(\.\d+)?$/.test(v) ? Number(v) : v, d = new Date(typeof n === 'number' ? (n < 1e12 ? n * 1000 : n) : n);
  return isNaN(d) ? null : d;
};
const fmtSize = (n) => n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : n < 1073741824 ? `${(n / 1048576).toFixed(1)} MB` : `${(n / 1073741824).toFixed(2)} GB`;
const normalize = () => { open = [...open.filter((id) => pinned.has(id)), ...open.filter((id) => !pinned.has(id))]; }; // pinned tabs are always the leftmost
const validClosed = () => closed.filter((id) => projOf(id) && !open.includes(id));
const tabOf = (id) => strip.querySelector('.pb-tab' + sel(id));
const flash = (anchor, msg) => { showErr(anchor || menuBtn, msg); setTimeout(() => showErr(null), 5000); };
function refreshSoon(cb) { // non-blocking refresh of the cached project list (file counts, sizes, colours), at most every 10 s
  if (Date.now() - listAt < 10000) return;
  listAt = Date.now();
  reloadList().then(() => { paint(); cb?.(); }).catch(() => {});
}

function togglePin(id) {
  if (!open.includes(id)) return;
  if (pinned.has(id)) pinned.delete(id); else pinned.add(id);
  open = open.filter((x) => x !== id); // a newly pinned tab goes to the end of the pinned group, an unpinned one to its start
  open.splice(open.filter((x) => pinned.has(x)).length, 0, id);
  render(strip.contains(document.activeElement) ? id : ''); persist();
}
function pushClosed(id) { // newest last, max MAX_CLOSED, deleted projects are never remembered
  if (!projOf(id)) return;
  closed = closed.filter((x) => x !== id); closed.push(id);
  if (closed.length > MAX_CLOSED) closed = closed.slice(-MAX_CLOSED);
}
function reopenClosed() {
  let id;
  while ((id = closed.pop())) if (projOf(id) && !open.includes(id)) break; // skips projects deleted (or reopened) meanwhile
  if (!id) { persist(); toast('No closed tab to reopen', 'info'); return; }
  activate(id);
}

async function setColorLabel(id, c) { // c: palette name | null. Optimistic, rolled back when the server refuses
  const p = projOf(id);
  if (!p) return;
  const old = p.color; p.color = c; paint();
  try {
    const r = await api(pu(id), { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ color: c }) }), j = await r.json().catch(() => null);
    if (!r.ok) throw new Error(errText(j, r));
    const m = j?.project ?? j, q = projOf(id);
    if (q && m && typeof m === 'object' && 'color' in m) q.color = m.color;
  } catch (e) { const q = projOf(id); if (q) q.color = old; flash(tabOf(id), e.message || 'Could not save the colour'); }
  paint();
}
let duping = false;
async function duplicate(id) {
  if (duping) return;
  duping = true; showErr(null);
  try {
    const before = new Set(state.list.map((p) => p?.id));
    const r = await api(pu(id) + '/duplicate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}) }), j = await r.json().catch(() => null);
    if (!r.ok) throw new Error(errText(j, r));
    const m = j?.project ?? j;
    let nid = typeof m?.id === 'string' ? m.id : '';
    try { await reloadList(); } catch { if (nid && !projOf(nid)) state.list.push({ id: nid, name: m.name || nid }); }
    if (!nid) nid = state.list.find((p) => p?.id && !before.has(p.id))?.id || '';
    if (!nid) throw new Error('The project was duplicated, but the copy could not be found');
    if (!open.includes(nid)) open.splice(Math.max(0, open.indexOf(id)) + 1, 0, nid); // the copy opens right next to its source
    normalize(); activate(nid);
  } catch (e) { flash(tabOf(id), e.message || 'Could not duplicate the project'); }
  finally { duping = false; }
}
const pwApi = () => window.pywebview?.api, pwHas = (n) => typeof pwApi()?.[n] === 'function';
async function exportZip(id) {
  try {
    if (pwHas('save_project_zip')) { // desktop: the native save dialog lives in WindowApi
      const r = await pwApi().save_project_zip(id);
      if (r && typeof r === 'object' && r.error) throw new Error(String(r.error));
      if (r && !(typeof r === 'object' && (r.cancelled || r.canceled))) toast('Project exported', 'ok'); // an empty result = dialog cancelled
      return;
    }
    const r = await api(pu(id) + '/export'); // browser: fetched with the session token, then saved through a temporary link
    if (!r.ok) throw new Error(errText(await r.json().catch(() => null), r));
    const blob = await r.blob(), cd = r.headers.get('Content-Disposition') || '', m = /filename\*=UTF-8''([^;]+)/i.exec(cd) || /filename="?([^";]+)"?/i.exec(cd);
    let name = ''; try { name = m ? decodeURIComponent(m[1]) : ''; } catch { name = m ? m[1] : ''; }
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name || `${nameOf(id).replace(/[\\/:*?"<>|]+/g, '_')}.zip`;
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  } catch (e) { flash(tabOf(id), e.message || 'Export failed'); }
}
async function revealFolder(id) { try { await pwApi().reveal_project(id); } catch (e) { flash(tabOf(id), e?.message || 'Could not open the folder'); } }
async function copyText(v) {
  try { await navigator.clipboard.writeText(v); return true; } catch { /* no clipboard permission: fall back to a hidden textarea */ }
  const ta = document.createElement('textarea'); ta.value = v; ta.setAttribute('readonly', ''); ta.className = 'sr'; document.body.append(ta); ta.select();
  let ok = false; try { ok = document.execCommand('copy'); } catch { /* ignore */ }
  ta.remove(); return ok;
}
async function copyPath(id) {
  try {
    const v = pwHas('get_project_path') ? await pwApi().get_project_path(id) : projOf(id)?.path;
    if (typeof v !== 'string' || !v) throw new Error('The project path is not available');
    if (!(await copyText(v))) throw new Error('Could not copy to the clipboard');
    toast('Path copied', 'ok');
  } catch (e) { flash(tabOf(id), e?.message || 'Could not copy the path'); }
}

// ---- context menu (tabs and the empty strip): .cm look from ctxmenu.js, own controller. Esc / outside click / window blur close it; arrows, Home/End move, Right opens Color, Left/Esc leaves it ----
let cm = null, cmSub = null, cmAc = null, cmFrom = null;
function menuClose(refocus) {
  const from = cmFrom;
  cmAc?.abort(); cmAc = null; cmSub?.remove(); cmSub = null; cm?.remove(); cm = null; cmFrom = null;
  if (refocus && from?.isConnected) from.focus();
}
function subClose(back) {
  const b = cm?.querySelector('[aria-expanded=true]');
  cmSub?.remove(); cmSub = null;
  if (b) { b.setAttribute('aria-expanded', 'false'); if (back) b.focus(); }
}
function subOpen(b, it, focus) { // Color: 8 swatches + "No color"
  subClose();
  const s = mk('div', 'cm pb-cm pb-sub'), row = mk('div', 'pb-sw'), none = mk('button', 'cm-i', 'No color'), pick = (c) => { menuClose(); it.pick(c); };
  s.setAttribute('role', 'menu'); s.setAttribute('aria-label', 'Color');
  for (const c of COLORS) {
    const sw = mk('button', 'sw'); sw.type = 'button'; sw.tabIndex = -1; sw.setAttribute('role', 'menuitemradio'); sw.setAttribute('aria-checked', String(it.cur === c)); sw.setAttribute('aria-label', cap(c)); sw.title = cap(c);
    sw.style.setProperty('--pc', `var(--pc-${c})`); sw.onclick = () => pick(c); row.append(sw);
  }
  none.type = 'button'; none.tabIndex = -1; none.setAttribute('role', 'menuitemradio'); none.setAttribute('aria-checked', String(!it.cur)); none.onclick = () => pick(null);
  s.append(row, none); s.addEventListener('contextmenu', (e) => e.preventDefault());
  document.body.append(s); cmSub = s; b.setAttribute('aria-expanded', 'true');
  const r = b.getBoundingClientRect(), w = s.offsetWidth, h = s.offsetHeight;
  s.style.left = Math.max(4, r.right + w + 4 > innerWidth ? r.left - w - 2 : r.right + 2) + 'px'; s.style.top = Math.max(4, Math.min(r.top - 4, innerHeight - h - 4)) + 'px';
  if (focus) (s.querySelector('.sw[aria-checked=true]') || s.querySelector('.sw')).focus();
}
function menuKey(e) {
  if (!cm) return;
  const inSub = !!cmSub?.contains(document.activeElement), host = inSub ? cmSub : cm; // a submenu opened by hover keeps the focus in the main menu
  const list = [...host.querySelectorAll(inSub ? '.sw, .cm-i' : '.cm-i:not([aria-disabled=true])')], i = list.indexOf(document.activeElement), k = e.key, n = list.length, cur = list[i];
  if (!n) return;
  if (k === 'Escape') { if (inSub) subClose(true); else menuClose(true); }
  else if (k === 'Tab') menuClose(true);
  else if (k === 'ArrowDown' || (inSub && k === 'ArrowRight')) list[(i + 1) % n]?.focus();
  else if (k === 'ArrowUp' || (inSub && k === 'ArrowLeft' && i > 0)) list[i <= 0 ? n - 1 : i - 1]?.focus();
  else if (inSub && k === 'ArrowLeft') subClose(true);
  else if (k === 'ArrowRight' && cur?.getAttribute('aria-haspopup')) cur.click();
  else if (k === 'Home') list[0]?.focus();
  else if (k === 'End') list[n - 1]?.focus();
  else return; // Enter / Space stay native button activation
  e.preventDefault(); e.stopPropagation();
}
function menuShow(x, y, items, from, kb) {
  menuClose(); hoverHide(); toggleMenu(false); showErr(null);
  const m = mk('div', 'cm pb-cm'), ac = new AbortController(), o = { signal: ac.signal };
  m.setAttribute('role', 'menu'); m.tabIndex = -1;
  for (const it of items) {
    if (it.sep) { m.append(mk('hr')); continue; }
    const b = mk('button', 'cm-i'); b.type = 'button'; b.tabIndex = -1; b.setAttribute('role', 'menuitem'); b.append(mk('span', 'cm-l', it.l));
    if (it.dot) { const d = mk('i', 'cdot'); d.style.setProperty('--pc', it.dot); b.append(d); }
    if (it.sub) { b.append(mk('span', 'cm-sub', '▸')); b.setAttribute('aria-haspopup', 'menu'); b.setAttribute('aria-expanded', 'false'); }
    if (it.k) b.append(mk('kbd', '', it.k));
    if (it.bad) b.classList.add('bad');
    if (it.off) b.setAttribute('aria-disabled', 'true');
    b.onmouseenter = () => { if (it.sub && !it.off) subOpen(b, it); else subClose(); if (!it.off) b.focus({ preventScroll: true }); };
    b.onclick = () => { if (it.off) return; if (it.sub) { subOpen(b, it, true); return; } menuClose(); it.run(); };
    m.append(b);
  }
  document.body.append(m); cm = m; cmAc = ac; cmFrom = from || document.activeElement;
  const w = m.offsetWidth, h = m.offsetHeight;
  m.style.left = Math.max(4, Math.min(x, innerWidth - w - 4)) + 'px'; m.style.top = Math.max(4, Math.min(y, innerHeight - h - 4)) + 'px';
  (kb ? m.querySelector('.cm-i:not([aria-disabled=true])') || m : m).focus();
  m.addEventListener('contextmenu', (e) => e.preventDefault());
  m.addEventListener('focusout', (e) => { const nx = e.relatedTarget; if (nx && !m.contains(nx) && !cmSub?.contains(nx)) menuClose(); }, o);
  document.addEventListener('pointerdown', (e) => { if (!m.contains(e.target) && !cmSub?.contains(e.target)) menuClose(); }, { signal: ac.signal, capture: true });
  addEventListener('keydown', menuKey, { signal: ac.signal, capture: true });
  addEventListener('blur', () => menuClose(), o); addEventListener('resize', () => menuClose(), o);
}
function tabItems(id) {
  const p = projOf(id), pin = pinned.has(id), rest = open.filter((x) => x !== id && !pinned.has(x)), right = open.slice(open.indexOf(id) + 1).filter((x) => !pinned.has(x)); // pinned tabs are skipped by Close Others / Close to the Right
  const items = [
    { l: 'Rename', k: 'F2', run: () => startRename(id) },
    { l: 'Duplicate', run: () => duplicate(id) },
    { l: pin ? 'Unpin Tab' : 'Pin Tab', run: () => togglePin(id) },
    { l: 'Color', sub: true, dot: colorOf(p), cur: typeof p?.color === 'string' ? p.color.toLowerCase() : '', pick: (c) => setColorLabel(id, c) },
    { sep: 1 },
    { l: 'Close', k: id === state.active ? 'Ctrl+Alt+W' : '', off: open.length < 2, run: () => closeTab(id) },
    { l: 'Close Others', off: !rest.length, run: () => closeTabs(rest, id) },
    { l: 'Close Tabs to the Right', off: !right.length, run: () => closeTabs(right, id) },
    { sep: 1 },
  ];
  if (pwHas('reveal_project')) items.push({ l: 'Reveal Folder', run: () => revealFolder(id) });
  items.push({ l: 'Export as ZIP', run: () => exportZip(id) });
  if (pwHas('get_project_path') || typeof p?.path === 'string') items.push({ l: 'Copy Path', run: () => copyPath(id) }); // browser: only when the project list carries a path
  return items;
}
const stripItems = () => [
  { l: 'New Project', k: 'Ctrl+Alt+T', run: newProject },
  { l: 'Reopen closed tab', k: 'Ctrl+Shift+T', off: !validClosed().length, run: reopenClosed },
];

// ---- hover card: 500 ms after the pointer rests on a tab; reads state.list (cached), refreshes it in the background, never awaits anything ----
let hv = { tab: null, timer: 0, el: null };
function hoverHide() { clearTimeout(hv.timer); hv.timer = 0; hv.tab = null; hv.el?.remove(); hv.el = null; }
function hoverFill(id) {
  const el = hv.el, p = projOf(id);
  if (!el) return;
  const d = dateOf(p?.last_modified), kv = (k, v) => [mk('dt', '', k), mk('dd', '', v)], dl = mk('dl', 'hv-d');
  dl.append(...kv('Files', Number.isInteger(p?.file_count) ? String(p.file_count) : '—'), ...kv('Size', Number.isFinite(p?.size_bytes) ? fmtSize(p.size_bytes) : '—'),
    ...kv('Modified', d ? d.toLocaleString() : '—'), ...kv('Status', running.has(id) ? 'Running' : 'Idle'));
  el.replaceChildren(mk('div', 'hv-n', nameOf(id)), dl);
}
function hoverPlace(tab) { const r = tab.getBoundingClientRect(); hv.el.style.left = Math.max(4, Math.min(r.left, innerWidth - hv.el.offsetWidth - 4)) + 'px'; hv.el.style.top = r.bottom + 4 + 'px'; }
function hoverShow(tab) {
  hv.timer = 0;
  if (!tab.isConnected || cm || drag || cyc) return;
  const id = tab.dataset.id, el = mk('div'); el.id = 'pb-hv'; el.setAttribute('role', 'tooltip'); hv.el = el;
  document.body.append(el); hoverFill(id); hoverPlace(tab);
  refreshSoon(() => { if (hv.el === el && tab.isConnected) { hoverFill(id); hoverPlace(tab); } });
}
function hoverIn(e) {
  const t = e.target.closest('.pb-tab:not(.new)');
  if (!t || t === hv.tab) return;
  hoverHide();
  if (drag || cm || t.querySelector('input')) return;
  hv.tab = t; hv.timer = setTimeout(() => hoverShow(t), 500);
}
function hoverOut(e) { const t = e.target.closest('.pb-tab:not(.new)'); if (t && !(e.relatedTarget && t.contains(e.relatedTarget))) hoverHide(); }

// ---- project switcher (Ctrl+Shift+A): every project, open or not ----
let swEl = null;
function rank(name, q) { // -1 no match | 1 prefix | 2 every word is a substring | 3 letters in order (fuzzy)
  if (!q) return 0;
  const n = name.toLowerCase(), w = q.split(/\s+/).filter(Boolean);
  if (w.every((x) => n.includes(x))) return n.startsWith(w[0]) ? 1 : 2;
  let i = 0;
  for (const ch of q.replace(/\s+/g, '')) { i = n.indexOf(ch, i); if (i < 0) return -1; i++; }
  return 3;
}
function switcherOpen() {
  if (swEl) { swEl.close(); return; }
  if (document.querySelector('dialog[open]') || !state.list.length) return;
  hoverHide(); menuClose(); toggleMenu(false);
  const d = swEl = mk('dialog', 'ovl'), q = mk('input'), list = mk('div', 'ovl-l');
  q.type = 'text'; q.placeholder = 'Switch to project…'; q.spellcheck = false; q.autocomplete = 'off'; q.setAttribute('role', 'combobox'); q.setAttribute('aria-expanded', 'true'); q.setAttribute('aria-controls', 'psw-list'); q.setAttribute('aria-label', 'Switch project');
  list.id = 'psw-list'; list.setAttribute('role', 'listbox'); list.setAttribute('aria-label', 'Projects'); d.setAttribute('aria-label', 'Switch project'); d.append(q, list);
  let shown = [], at = 0;
  const order = () => { // open tabs most recently used first, then the closed projects by name
    const o = [...mru.filter((id) => open.includes(id)), ...open.filter((id) => !mru.includes(id))];
    return [...o.map(projOf), ...state.list.filter((p) => p?.id && !open.includes(p.id)).sort((a, b) => String(a.name).localeCompare(String(b.name)))].filter(Boolean);
  };
  const mark = () => { [...list.children].forEach((c, i) => { c.setAttribute('aria-selected', String(i === at)); if (i === at) { c.scrollIntoView?.({ block: 'nearest' }); q.setAttribute('aria-activedescendant', c.id); } }); };
  const pick = (p) => { d.close(); activate(p.id); };
  function draw() {
    const t = q.value.trim().toLowerCase();
    shown = order().map((p, k) => ({ p, k, s: rank(String(p.name), t) })).filter((x) => x.s >= 0).sort((a, b) => a.s - b.s || a.k - b.k).map((x) => x.p);
    at = Math.max(0, Math.min(at, shown.length - 1));
    list.replaceChildren(...shown.map((p, i) => {
      const r = mk('div', 'ovl-i ps'), isOpen = open.includes(p.id);
      r.id = `psw-${i}`; r.setAttribute('role', 'option'); r.append(cdot(p) || mk('i', 'cdot none'), mk('span', 'nm', p.name));
      if (pinned.has(p.id)) r.append(pinIcon('pinic'));
      if (running.has(p.id)) { const rn = mk('i', 'dot rn'); rn.setAttribute('role', 'img'); rn.setAttribute('aria-label', 'running'); r.append(rn); }
      r.append(mk('span', 'pb-tag', isOpen ? 'open' : 'closed'));
      r.onclick = () => pick(p); r.onmousemove = () => { if (at !== i) { at = i; mark(); } };
      return r;
    }));
    if (!shown.length) list.append(mk('div', 'ovl-e', 'No project matches'));
    mark();
  }
  q.oninput = () => { at = 0; draw(); };
  q.onkeydown = (e) => {
    e.stopPropagation(); // typing never reaches the global shortcuts
    const step = { ArrowDown: 1, ArrowUp: -1, PageDown: 8, PageUp: -8 }[e.key];
    if (step) { e.preventDefault(); if (shown.length) { at = Math.max(0, Math.min(shown.length - 1, at + step)); mark(); } }
    else if (e.key === 'Home' || e.key === 'End') { if (!q.value) { e.preventDefault(); at = e.key === 'Home' ? 0 : Math.max(0, shown.length - 1); mark(); } }
    else if (e.key === 'Enter' && !e.isComposing && shown[at]) { e.preventDefault(); pick(shown[at]); }
  };
  d.addEventListener('mousedown', (e) => { if (e.target === d) d.close(); }); // backdrop click
  d.addEventListener('close', () => { d.remove(); if (swEl === d) swEl = null; });
  document.body.append(d); d.showModal(); draw(); q.focus();
  refreshSoon(() => { if (swEl === d) draw(); });
}

// ---- Ctrl+Tab / Ctrl+Shift+Tab: cycle the open project tabs most recently used first. The target is only highlighted while Ctrl is held; releasing Ctrl switches (Esc / window blur cancels) ----
let cyc = null;
function cycEnd(commit) {
  const c = cyc; cyc = null;
  if (!c) return;
  c.ac.abort(); strip.querySelector('.cyc')?.classList.remove('cyc');
  const id = c.ids[c.i];
  if (commit && id !== state.active && open.includes(id)) activate(id);
}
function cycStep(dir) {
  if (!cyc) {
    const ids = [...mru.filter((id) => open.includes(id)), ...open.filter((id) => !mru.includes(id))];
    if (ids.length < 2) return;
    const ac = new AbortController();
    cyc = { ids, i: 0, ac };
    addEventListener('keyup', (e) => { if (e.key === 'Control') cycEnd(true); }, { signal: ac.signal, capture: true });
    addEventListener('blur', () => cycEnd(false), { signal: ac.signal });
  }
  hoverHide();
  cyc.i = (cyc.i + dir + cyc.ids.length) % cyc.ids.length;
  strip.querySelector('.cyc')?.classList.remove('cyc');
  const t = tabOf(cyc.ids[cyc.i]); t?.classList.add('cyc'); t?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
}
function shortcuts(e) { // capture phase: Monaco must not swallow these. Ctrl+Shift+T reopen | Ctrl+Shift+A switcher | Ctrl(+Shift)+Tab cycle
  if (hv.el || hv.timer) hoverHide();
  if (e.isComposing || e.altKey || e.getModifierState?.('AltGraph')) return;
  if (cyc && e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cycEnd(false); return; }
  if (e.target?.closest?.('.rin, .imp-in')) return; // editing a name / a path: leave the keys alone
  const k = e.key.toLowerCase(), mod = e.ctrlKey || e.metaKey;
  if (mod && e.shiftKey && (e.code === 'KeyA' || k === 'a')) { e.preventDefault(); e.stopPropagation(); switcherOpen(); return; }
  if (document.querySelector('dialog[open]')) return;
  if (mod && e.shiftKey && (e.code === 'KeyT' || k === 't')) { e.preventDefault(); e.stopPropagation(); reopenClosed(); }
  else if (e.ctrlKey && !e.metaKey && e.key === 'Tab' && open.length > 1) { e.preventDefault(); e.stopPropagation(); cycStep(e.shiftKey ? -1 : 1); }
}

// ---- Step 1.4f: Project Launcher. Replaces the project tab strip: the app starts on a full-window project screen (open / create / import / rename / colour / duplicate / delete); choosing a project enters its workspace. One project is shown at a time;
// the header only carries a chip with the current project (click = back to the launcher). The tab internals above stay (parked editor state, run polling, pinned/closed bookkeeping) but their strip is hidden by CSS. Names only via textContent (mk). ----
let chipEl = null, lcEl = null, lcGrid = null, lcQ = null, lcCount = null, lcOpen = false, lcEntered = false, lcWant = false, lcQuery = '';
function syncChip() {
  if (!chipEl) return;
  const p = projOf(state.active), dot = chipEl.querySelector('.cdot'), c = colorOf(p);
  chipEl.querySelector('.nm').textContent = lcOpen ? 'Projects' : p?.name || state.active || 'Projects';
  if (c && !lcOpen) dot.style.setProperty('--pc', c); else dot.style.removeProperty('--pc');
  chipEl.setAttribute('aria-expanded', String(lcOpen));
}
function showLauncher() {
  if (!lcEl || lcOpen) return;
  lcOpen = true; lcEl.hidden = false; hoverHide(); menuClose(); showErr(null);
  const m = document.getElementById('main'); if (m) m.inert = true; // nothing behind the launcher can take keystrokes
  if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
  lcQuery = ''; lcQ.value = ''; lcDraw(); syncChip(); lcQ.focus();
  reloadList().then(() => { if (lcOpen) lcDraw(); }).catch(() => {}); // fresh counts / dates
}
function hideLauncher() {
  if (!lcOpen) return;
  lcOpen = false; lcEntered = true; lcEl.hidden = true; syncChip();
  const m = document.getElementById('main'); if (m) m.inert = false;
  window.dispatchEvent(new CustomEvent('qubit:launcher', { detail: { open: false } }));
}
function lcEnter(id) { activate(id); hideLauncher(); }
async function lcNew() { lcWant = true; try { await newProject(); } finally { lcWant = false; } } // newProject() activates the new project; the qubit:project handler then closes the launcher
async function lcDup(id) { lcWant = true; try { await duplicate(id); } finally { lcWant = false; } }
function lcRename(p, card, main) {
  const inp = mk('input', 'lc-rin'), old = p.name;
  inp.value = old; inp.setAttribute('aria-label', 'Project name'); main.replaceWith(inp); inp.focus(); inp.select();
  inlineInput(inp, async (name) => {
    if (name === old) return;
    const j = await call('rename', p.id, { name }), m = j?.project ?? j;
    p.name = typeof m?.name === 'string' && m.name ? m.name : name;
  }, () => { lcDraw(); syncChip(); });
}
function lcColor(p, card) {
  const had = card.querySelector('.lc-sw'); had?.remove(); if (had) return;
  const row = mk('div', 'lc-sw'), cur = typeof p.color === 'string' ? p.color.trim().toLowerCase() : '';
  row.setAttribute('role', 'group'); row.setAttribute('aria-label', 'Label colour');
  const none = mk('button', 'lc-b', 'Default'); none.type = 'button'; none.setAttribute('aria-pressed', String(!COLORS.includes(cur))); none.onclick = async () => { await setColorLabel(p.id, null); lcDraw(); };
  row.append(none);
  for (const c of COLORS) {
    const sw = mk('button', 'sw'); sw.type = 'button'; sw.setAttribute('aria-label', cap(c)); sw.title = cap(c); sw.setAttribute('aria-checked', String(cur === c));
    sw.style.setProperty('--pc', `var(--pc-${c})`); sw.onclick = async () => { await setColorLabel(p.id, c); lcDraw(); }; row.append(sw);
  }
  card.append(row);
}
function lcDel(p, card) {
  const ask = mk('div', 'lc-ask'), yes = mk('button', 'pb-yes', 'Delete'), no = mk('button', 'pb-no', 'Cancel'), err = mk('div', 'pb-rowerr');
  yes.type = no.type = 'button'; err.hidden = true;
  ask.append(mk('span', 'pb-q', `Delete “${p.name}” and all its files?`), yes, no, err);
  card.replaceChildren(ask); yes.focus();
  no.onclick = () => lcDraw();
  yes.onclick = async () => {
    yes.disabled = no.disabled = true;
    try { await deleteProject(p.id); lcDraw(); } catch (e) { err.textContent = e.message || 'Delete failed'; err.hidden = false; yes.disabled = no.disabled = false; }
  };
}
function lcCard(p) {
  const card = mk('div', 'lc'), main = mk('button', 'lc-main'), top = mk('span', 'lc-top'), acts = mk('div', 'lc-acts'), dot = mk('i', 'cdot'), col = colorOf(p);
  if (col) dot.style.setProperty('--pc', col);
  main.type = 'button'; main.title = p.name; card.dataset.id = p.id;
  if (p.id === state.active) card.classList.add('cur');
  top.append(dot, mk('span', 'nm', p.name));
  if (p.id === state.active) top.append(mk('span', 'lc-tag', lcEntered ? 'Current' : 'Last opened'));
  main.append(top, mk('span', 'lc-meta', metaLine(p) || p.id));
  main.onclick = () => lcEnter(p.id);
  const acts2 = [['Rename', () => lcRename(p, card, main)], ['Color', () => lcColor(p, card)], ['Duplicate', () => lcDup(p.id)], ['Delete', () => lcDel(p, card), state.list.length < 2]];
  for (const [label, fn, off] of acts2) {
    const b = mk('button', 'lc-b' + (label === 'Delete' ? ' bad' : ''), label); b.type = 'button'; b.disabled = !!off;
    if (off) b.title = 'The last project cannot be deleted';
    b.onclick = fn; acts.append(b);
  }
  card.append(main, acts); return card;
}
function lcDraw() {
  const t = lcQuery.trim().toLowerCase();
  const hit = state.list.filter((p) => p && (!t || String(p.name).toLowerCase().includes(t) || String(p.id).toLowerCase().includes(t)));
  const list = [...hit.filter((p) => p.id === state.active), ...hit.filter((p) => p.id !== state.active)]; // the current / last opened project first
  lcGrid.replaceChildren(...list.map(lcCard));
  if (!list.length) lcGrid.append(mk('div', 'lc-none', state.list.length ? 'No project matches your search' : 'No projects yet. Create one to get started.'));
  lcCount.textContent = state.list.length ? `${list.length} of ${state.list.length} project${state.list.length === 1 ? '' : 's'}` : '';
}
function lcBuild() {
  const el = lcEl = mk('section', ''), wrap = mk('div', 'lc-wrap'), head = mk('div', 'lc-head'), bar = mk('div', 'lc-bar');
  el.id = 'launcher'; el.hidden = true; el.setAttribute('role', 'region'); el.setAttribute('aria-label', 'Projects');
  const h1 = mk('h1', '', 'Projects'); lcCount = mk('span', 'lc-count');
  head.append(h1, lcCount, mk('p', 'lc-sub', 'Choose a project to open its workspace. One project is open at a time.'));
  lcQ = mk('input', 'lc-q'); lcQ.type = 'search'; lcQ.placeholder = 'Search projects…'; lcQ.spellcheck = false; lcQ.autocomplete = 'off'; lcQ.setAttribute('aria-label', 'Search projects');
  const imp = mk('button', 'btn', 'Import Folder'), add = mk('button', 'btn primary', 'New Project'), h = importBlock(() => el);
  imp.type = add.type = 'button'; h.done = () => {};
  imp.onclick = () => { lcWant = true; Promise.resolve(importFolder(h)).finally(() => { lcWant = false; }); };
  add.onclick = lcNew;
  bar.append(lcQ, imp, add);
  lcGrid = mk('div', 'lc-grid');
  wrap.append(head, bar, h.el, lcGrid); el.append(wrap); app.append(el);
  lcQ.oninput = () => { lcQuery = lcQ.value; lcDraw(); };
  lcQ.onkeydown = (e) => { if (e.key === 'Enter' && !e.isComposing) { const f = lcGrid.querySelector('.lc-main'); if (f) { e.preventDefault(); f.click(); } } };
  el.addEventListener('keydown', (e) => { if (e.key === 'Escape' && lcEntered && !importing && !e.target.closest?.('.lc-rin')) { e.preventDefault(); e.stopPropagation(); hideLauncher(); chipEl?.focus(); } });
  chipEl.addEventListener('click', () => { if (lcOpen && lcEntered) hideLauncher(); else showLauncher(); });
}

export async function initProjectBar() { // call once, after loadProjects(). Never throws.
  try {
    initWindowControls(); // independent of projects: also runs on a legacy server
    bar = document.getElementById('top'); app = document.getElementById('app');
    if (!bar || !app || inited) return;
    strip = document.getElementById('pb-tabs'); wrapEl = document.getElementById('pb-wrap'); navL = document.getElementById('pb-l'); navR = document.getElementById('pb-r');
    menu = document.getElementById('pb-menu'); menuBtn = document.getElementById('pb-all'); errBox = document.getElementById('pb-err');
    const add = document.getElementById('pb-add');
    if (!state.list.length) { for (const e of [wrapEl, add, menuBtn, document.getElementById('pb-cur')]) if (e) e.hidden = true; return; } // legacy server without projects: title row without tabs
    inited = true;
    const box = document.getElementById('wl-box'); // welcome screen buttons (Step 1.4d-2)
    if (box) { // welcome screen: only "Open Project" (the import button lives inside that modal)
      document.getElementById('wl-open').onclick = () => openProjectDialog();
      box.hidden = false;
    }
    let saved = null;
    try { const r = await api('/api/projects/state'); if (r.ok) saved = await r.json(); } catch { /* fall back to the active project only */ }
    const ids = new Set(state.list.map((p) => p?.id));
    open = [...new Set((Array.isArray(saved?.open) ? saved.open : []).filter((id) => ids.has(id)))];
    if (ids.has(state.active) && !open.includes(state.active)) open.push(state.active);
    if (!open.length) open.push(state.list[0].id);
    const pin = new Set(Array.isArray(saved?.pinned) ? saved.pinned : []);
    pinned = new Set(open.filter((id) => pin.has(id))); normalize(); // pinned tabs first
    closed = (Array.isArray(saved?.closed_stack) ? saved.closed_stack : []).filter((id, i, a) => typeof id === 'string' && ids.has(id) && !open.includes(id) && a.indexOf(id) === i).slice(-MAX_CLOSED);
    if (!ids.has(state.active)) setActive(open[0]); // e.g. the remembered "default" no longer exists
    mru = [state.active];

    strip.addEventListener('click', (e) => {
      if (swallowClick) { e.stopPropagation(); return; }
      const t = e.target.closest('.pb-tab:not(.new)');
      if (!t) return;
      if (e.target.closest('.x')) closeTab(t.dataset.id); else activate(t.dataset.id);
    });
    strip.addEventListener('pointerdown', dragDown);
    strip.addEventListener('mousedown', (e) => { if (e.button === 1) e.preventDefault(); }); // no middle-click autoscroll cursor
    strip.addEventListener('auxclick', (e) => { const t = e.button === 1 && e.target.closest('.pb-tab:not(.new)'); if (t) { e.preventDefault(); if (!pinned.has(t.dataset.id)) closeTab(t.dataset.id); } }); // same rules as ×: the last tab stays, pinned tabs have no ×
    strip.addEventListener('scroll', navUpdate, { passive: true });
    wrapEl.addEventListener('wheel', (e) => { // wheel scrolls the strip sideways while it overflows
      if (strip.scrollWidth <= strip.clientWidth + 1) return;
      const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
      if (!d) return;
      e.preventDefault(); strip.scrollLeft += e.deltaMode === 1 ? d * 32 : d;
    }, { passive: false });
    navL.addEventListener('click', () => strip.scrollBy({ left: -Math.max(120, strip.clientWidth * 0.6), behavior: 'smooth' }));
    navR.addEventListener('click', () => strip.scrollBy({ left: Math.max(120, strip.clientWidth * 0.6), behavior: 'smooth' }));
    if (typeof ResizeObserver === 'function') new ResizeObserver(navUpdate).observe(strip); else addEventListener('resize', navUpdate);
    strip.addEventListener('dblclick', (e) => { const t = e.target.closest('.pb-tab:not(.new)'); if (t && !e.target.closest('.x')) startRename(t.dataset.id); });
    strip.addEventListener('keydown', (e) => {
      const t = e.target.closest?.('.pb-tab:not(.new)');
      if (!t || e.target !== t) return;
      const sib = { ArrowLeft: t.previousElementSibling, ArrowRight: t.nextElementSibling }[e.key];
      if (e.key === 'F2') { e.preventDefault(); startRename(t.dataset.id); }
      else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); activate(t.dataset.id); }
      else if (sib?.classList.contains('pb-tab')) { e.preventDefault(); sib.focus(); }
    });
    add.addEventListener('click', newProject);
    menuBtn.addEventListener('click', () => toggleMenu());
    menu.addEventListener('keydown', (e) => { if (e.key === 'Escape') { toggleMenu(false); menuBtn.focus(); } });
    document.addEventListener('pointerdown', (e) => { if (menuOpen && !menu.contains(e.target) && !menuBtn.contains(e.target)) toggleMenu(false); }, true);
    addEventListener('qubit:project', (e) => {
      const id = e.detail?.id;
      if (!id) return;
      if (!open.includes(id)) open.push(id);
      mru = [id, ...mru.filter((x) => x !== id)];
      if (lcOpen && lcWant) hideLauncher(); // a project was created / imported / duplicated from the launcher: enter it
      if (sameTabs()) paint(); else render();
      reveal(id); persist();
    });
    addEventListener('keydown', (e) => { // Ctrl+Alt+T / Ctrl+Alt+W: capture phase (Monaco must not swallow them); not used by app.js (its Alt shortcuts require no Ctrl)
      if (!e.ctrlKey || !e.altKey || e.shiftKey || e.metaKey || e.isComposing || e.getModifierState?.('AltGraph') || document.querySelector('dialog[open]')) return;
      const k = e.key.toLowerCase(), go = e.code === 'KeyT' || k === 't' ? newProject : e.code === 'KeyW' || k === 'w' ? () => closeTab() : null;
      if (go) { e.preventDefault(); e.stopPropagation(); go(); }
    }, true);
    // ---- Step 1.4e-2 wiring: context menu, hover card, shortcuts ----
    bar.addEventListener('contextmenu', (e) => {
      if (e.target.closest('input')) return; // the rename field keeps the native cut/copy/paste menu
      const t = e.target.closest('.pb-tab:not(.new)');
      if (!t && !e.target.closest('.tb-drag, #pb-wrap')) return;
      e.preventDefault();
      const kb = e.button !== 2, r = (t || e.target).getBoundingClientRect(); // keyboard (ContextMenu key / Shift+F10; Chromium sends button -1): anchor to the tab and focus its first item
      menuShow(kb ? r.left : e.clientX, kb ? r.bottom : e.clientY, t ? tabItems(t.dataset.id) : stripItems(), t, kb);
    });
    strip.addEventListener('mouseover', hoverIn); strip.addEventListener('mouseout', hoverOut); strip.addEventListener('scroll', hoverHide, { passive: true });
    document.addEventListener('pointerdown', hoverHide, true);
    addEventListener('keydown', shortcuts, true);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) pollRuns(); });
    setInterval(pollRuns, POLL_MS);

    render(); reveal(state.active); pollRuns();
    chipEl = document.getElementById('pb-cur'); lcBuild(); showLauncher(); // Step 1.4f: every start begins on the project launcher
    if (JSON.stringify([saved?.open, saved?.active ?? null, saved?.pinned, saved?.closed_stack]) !== JSON.stringify([open, state.active || null, open.filter((id) => pinned.has(id)), closed])) persist(); // normalise what the server remembers
  } catch (e) { console.warn('Qubit: project bar failed to start:', e); }
}
