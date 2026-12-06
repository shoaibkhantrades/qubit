// Qubit frontend: project plumbing (Step 1.4a). Holds the active project id and attaches it to every scoped request.
// REST: api() adds the X-Qubit-Project header. WebSocket / <a href> / window.open / img+iframe src cannot send headers: use withProject(url).
// An empty id keeps the legacy (unscoped) behaviour. /api/projects*, /api/assets* and /api/health are global and never get the project.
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
const nameOf = (id) => state.list.find((p) => p?.id === id)?.name || id;
const sel = (id) => `[data-id="${CSS.escape(id)}"]`;
let bar, app, strip, wrapEl, navL, navR, menu, menuBtn, errBox, inited = false, winInited = false;
let open = [], running = new Set(), runsMissing = false, polling = false, menuOpen = false, saveChain = Promise.resolve();

function persist() { // open tabs + active id -> desktop_state; serialized so the last write wins
  const body = { open: [...open], active: state.active || null };
  saveChain = saveChain.then(() => call('state', undefined, body)).catch((e) => console.warn('Qubit: could not save the open project tabs:', e.message));
}
async function reloadList() { // GET /api/projects -> state.list
  const r = await api('/api/projects');
  if (!r.ok) throw new Error(r.statusText);
  const j = await r.json();
  state.list = Array.isArray(j) ? j : Array.isArray(j?.projects) ? j.projects : [];
}

function showErr(anchor, msg) { // one inline error bubble under the bar, aligned to the input it belongs to
  if (!anchor || !msg) { errBox.hidden = true; return; }
  errBox.textContent = msg; errBox.hidden = false;
  const b = app.getBoundingClientRect(), a = anchor.getBoundingClientRect();
  errBox.style.left = Math.max(0, Math.min(a.left - b.left, b.width - errBox.offsetWidth - 8)) + 'px';
}

function tabEl(id) {
  const name = nameOf(id), t = mk('div', 'pb-tab'), x = mk('button', 'x', '×');
  t.dataset.id = id; t.setAttribute('role', 'tab'); t.title = name;
  x.type = 'button'; x.tabIndex = -1; x.setAttribute('aria-label', 'Close tab'); x.title = 'Close tab (Ctrl+Alt+W)';
  t.append(mk('i', 'dot'), mk('span', 'nm', name), x);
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
  }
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
  const t = drag.t, w = t.offsetWidth, want = Math.max(r.left, Math.min(r.right - w, drag.left0 + e.clientX - drag.x0));
  t.style.transform = '';
  for (let n = tabsOnly().length; n-- > 0;) { // swap with a neighbour once the dragged centre passes its centre
    const c = want + w / 2, p = t.previousElementSibling, nx = t.nextElementSibling;
    if (p?.classList.contains('pb-tab') && c < midOf(p)) strip.insertBefore(t, p);
    else if (nx?.classList.contains('pb-tab') && !nx.classList.contains('new') && c > midOf(nx)) nx.after(t);
    else break;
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
  if (added) open.push(id);
  if (id !== state.active) setActive(id);
  else if (added) { render(); persist(); }
  reveal(id);
}
function closeTab(id = state.active) { // closes the tab only; the project stays on disk. The last open tab cannot be closed
  const i = open.indexOf(id);
  if (i < 0 || open.length < 2) return;
  const hadFocus = strip.contains(document.activeElement);
  open.splice(i, 1);
  disposeProjectUi(id); // before setActive(): the handler must not park a project that is gone
  const next = id === state.active ? open[Math.min(i, open.length - 1)] : state.active;
  render(hadFocus ? next : '');
  if (id === state.active) setActive(next); else persist();
}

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
  inp.value = old; inp.setAttribute('aria-label', 'Project name');
  nm.replaceWith(inp); inp.focus(); inp.select();
  inlineInput(inp, async (name) => {
    if (name === old) return;
    const j = await call('rename', id, { name }), m = j?.project ?? j, p = state.list.find((q) => q?.id === id);
    if (p) p.name = typeof m?.name === 'string' && m.name ? m.name : name;
  }, (how) => {
    if (how === 'ok') render(id); // names changed: rebuild
    else { inp.replaceWith(nm); if (how === 'esc') t.focus(); } // cancelled: put the label back in place (no rebuild, so a click on another tab still lands)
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
  if (menuOpen) { showErr(null); renderMenu(); }
}
function renderMenu(confirmId = '', err = '') {
  menu.replaceChildren();
  for (const [label, fn] of [['New Project', newProject], ['Open Project…', () => openProjectDialog()], ['Import Folder…', () => openProjectDialog({ importNow: true })]]) { // Step 1.4d-2
    const b = mk('button', 'pb-act', label); b.type = 'button'; b.onclick = () => { toggleMenu(false); fn(); }; menu.append(b);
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
const when = (iso) => { const d = new Date(iso); return isNaN(d) ? '' : d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }); };
function metaLine(p) { // whatever /api/projects returns: a file count if present, else the last-modified date
  const n = ['file_count', 'files_count', 'n_files', 'files'].map((k) => p?.[k]).find((v) => Number.isInteger(v)), d = when(p?.updated_at || p?.created_at);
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

export async function initProjectBar() { // call once, after loadProjects(). Never throws.
  try {
    initWindowControls(); // independent of projects: also runs on a legacy server
    bar = document.getElementById('top'); app = document.getElementById('app');
    if (!bar || !app || inited) return;
    strip = document.getElementById('pb-tabs'); wrapEl = document.getElementById('pb-wrap'); navL = document.getElementById('pb-l'); navR = document.getElementById('pb-r');
    menu = document.getElementById('pb-menu'); menuBtn = document.getElementById('pb-all'); errBox = document.getElementById('pb-err');
    const add = document.getElementById('pb-add');
    if (!state.list.length) { for (const e of [wrapEl, add, menuBtn]) if (e) e.hidden = true; return; } // legacy server without projects: title row without tabs
    inited = true;
    const box = document.getElementById('wl-box'); // welcome screen buttons (Step 1.4d-2)
    if (box) {
      const wh = importBlock(() => box); document.getElementById('wl-host').append(wh.el);
      document.getElementById('wl-open').onclick = () => openProjectDialog();
      document.getElementById('wl-imp').onclick = () => wh.trigger();
      addEventListener('qubit:project', () => wh.say('')); // a message belongs to the project screen it was shown on
      box.hidden = false;
    }
    let saved = null;
    try { const r = await api('/api/projects/state'); if (r.ok) saved = await r.json(); } catch { /* fall back to the active project only */ }
    const ids = new Set(state.list.map((p) => p?.id));
    open = [...new Set((Array.isArray(saved?.open) ? saved.open : []).filter((id) => ids.has(id)))];
    if (ids.has(state.active) && !open.includes(state.active)) open.push(state.active);
    if (!open.length) open.push(state.list[0].id);
    if (!ids.has(state.active)) setActive(open[0]); // e.g. the remembered "default" no longer exists

    strip.addEventListener('click', (e) => {
      if (swallowClick) { e.stopPropagation(); return; }
      const t = e.target.closest('.pb-tab:not(.new)');
      if (!t) return;
      if (e.target.closest('.x')) closeTab(t.dataset.id); else activate(t.dataset.id);
    });
    strip.addEventListener('pointerdown', dragDown);
    strip.addEventListener('mousedown', (e) => { if (e.button === 1) e.preventDefault(); }); // no middle-click autoscroll cursor
    strip.addEventListener('auxclick', (e) => { const t = e.button === 1 && e.target.closest('.pb-tab:not(.new)'); if (t) { e.preventDefault(); closeTab(t.dataset.id); } }); // same rules as ×: the last tab stays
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
      if (sameTabs()) paint(); else render();
      reveal(id); persist();
    });
    addEventListener('keydown', (e) => { // Ctrl+Alt+T / Ctrl+Alt+W: capture phase (Monaco must not swallow them); not used by app.js (its Alt shortcuts require no Ctrl)
      if (!e.ctrlKey || !e.altKey || e.shiftKey || e.metaKey || e.isComposing || e.getModifierState?.('AltGraph') || document.querySelector('dialog[open]')) return;
      const k = e.key.toLowerCase(), go = e.code === 'KeyT' || k === 't' ? newProject : e.code === 'KeyW' || k === 'w' ? () => closeTab() : null;
      if (go) { e.preventDefault(); e.stopPropagation(); go(); }
    }, true);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) pollRuns(); });
    setInterval(pollRuns, POLL_MS);

    render(); reveal(state.active); pollRuns();
    if (JSON.stringify(saved?.open) !== JSON.stringify(open) || saved?.active !== state.active) persist(); // normalise what the server remembers
  } catch (e) { console.warn('Qubit: project bar failed to start:', e); }
}
