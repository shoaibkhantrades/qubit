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
let bar, app, errBox, inited = false, winInited = false;
let open = [], running = new Set(), runsMissing = false, polling = false, saveChain = Promise.resolve();
// Step 1.4e-2: pinned = subset of open (always the leftmost tabs) | closed = closed project ids, newest last, max MAX_CLOSED | mru = most recently used first | listAt = last project list refresh
let pinned = new Set(), closed = [], mru = [], listAt = 0;
// Step 1.4h-2: lcs = live project-manager components (launcher page + Open Project modal) | trash cache shared by them
const lcs = new Set();
let plSeq = 0, trashList = [], trashErr = '', trashBusy = false;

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
  for (const c of lcs) c.render();
}

function showErr(anchor, msg) { // one inline error bubble under the bar, aligned to the input it belongs to
  if (!anchor || !msg) { errBox.hidden = true; return; }
  const host = anchor.closest?.('dialog') || app; // a modal <dialog> sits in the top layer: the bubble must live inside it to be visible
  if (errBox.parentNode !== host) host.append(errBox);
  errBox.textContent = msg; errBox.hidden = false;
  const b = host.getBoundingClientRect(), a = anchor.getBoundingClientRect();
  errBox.style.left = Math.max(0, Math.min(a.left - b.left, b.width - errBox.offsetWidth - 8)) + 'px';
  errBox.style.top = host === app ? '' : Math.max(0, a.bottom - b.top + 4) + 'px';
}

function paint() { // running dots / open markers on the manager rows + the header chip (no rebuild: keeps an open rename field)
  for (const c of lcs) c.light();
  syncChip();
}

function activate(id) { // open (if needed) and activate; setActive() fires "qubit:project", whose handler repaints + persists
  const added = !open.includes(id);
  if (added) { open.push(id); closed = closed.filter((x) => x !== id); } // a reopened project leaves the closed stack
  if (id !== state.active) setActive(id);
  else if (added) persist();
}
function closeTabs(ids, keep) { // closes tabs only (projects stay on disk); at least one tab always stays. keep: the tab to activate if the active one is among them
  const gone = ids.filter((id, k) => open.includes(id) && ids.indexOf(id) === k);
  if (!gone.length || gone.length >= open.length) return;
  const wasActive = gone.includes(state.active), i = open.indexOf(state.active);
  for (const id of gone) { pushClosed(id); pinned.delete(id); mru = mru.filter((x) => x !== id); disposeProjectUi(id); } // before setActive(): the handler must not park a project that is gone
  open = open.filter((id) => !gone.includes(id));
  const next = !wasActive ? state.active : keep && open.includes(keep) ? keep : open[Math.min(Math.max(i, 0), open.length - 1)];
  if (wasActive) setActive(next); else { paint(); persist(); }
}
const closeTab = (id = state.active) => closeTabs([id]);

function inlineInput(inp, submit, finish) { // Enter = submit (errors stay inline and keep the field), Esc / blur = cancel
  let busy = false, done = false;
  const end = (how) => { if (done) return; done = true; showErr(null); finish(how); };
  inp.maxLength = 80; inp.spellcheck = false; inp.autocomplete = 'off';
  inp.oninput = () => showErr(null);
  inp.onblur = () => { if (!busy) end('blur'); };
  inp.onkeydown = async (e) => {
    e.stopPropagation(); // typing must never reach the global shortcut handlers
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
  if (creating) return;
  creating = true; showErr(null);
  try {
    const id = await createProject('');
    window.dispatchEvent(new CustomEvent('qubit:open-file', { detail: { id, path: 'main.py' } })); // app.js opens main.py once the new project's tree is loaded
    activate(id);
  } catch (e) { showErr(chipEl, e.message || 'Could not create the project'); setTimeout(() => showErr(null), 5000); }
  finally { creating = false; }
}

async function forgetProjects(ids) { // projects are already gone on the server (soft delete): drop their UI state + activate a neighbour if the active one went
  const i = open.indexOf(state.active), wasActive = ids.includes(state.active);
  for (const id of ids) { disposeProjectUi(id, true); pinned.delete(id); }
  closed = closed.filter((x) => !ids.includes(x)); mru = mru.filter((x) => !ids.includes(x));
  state.list = state.list.filter((p) => !ids.includes(p?.id));
  await reloadList().catch(() => {}); // sync with disk when possible
  open = open.filter((x) => state.list.some((p) => p?.id === x));
  if (!open.length && state.list.length) open.push(state.list[0].id);
  let next = state.active;
  if (wasActive || !open.includes(next)) next = open[Math.max(0, Math.min(i, open.length - 1))];
  paint();
  if (next && next !== state.active) setActive(next); else persist();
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
function openProjectDialog({ importNow = false } = {}) { // Step 1.4h-2: the same project manager as the launcher page, inside a modal
  if (dlgEl) { dlgEl.close(); }
  const d = dlgEl = mk('dialog', 'pj'), title = mk('h2', '', 'Open Project'), c = createLauncher({ mode: 'modal', enter: (id) => { d.close(); activate(id); }, onImported: () => d.close() });
  title.id = 'pj-t'; d.setAttribute('aria-labelledby', 'pj-t'); d.append(title, c.el);
  d.addEventListener('cancel', (e) => { if (importing || c.busy()) e.preventDefault(); }); // Esc: closes, except while copying / working
  d.addEventListener('mousedown', (e) => { if (e.target === d && !importing) d.close(); }); // backdrop click
  d.addEventListener('close', () => { c.destroy(); if (errBox?.parentNode === d) app.append(errBox); d.remove(); if (dlgEl === d) dlgEl = null; });
  document.body.append(d); d.showModal(); c.reset(); c.focusSearch();
  if (importNow) c.h.trigger();
}

// ---- Window controls (frameless pywebview window). Hidden in a browser and with QUBIT_NATIVE_FRAME=1 (no JS bridge then) ----
// Frameless window: 8 invisible resize handles (4 edges 6px, 4 corners 12px). WebView2 / pywebview give a frameless window no resize border, so the page
// drags the edges itself: new bounds come from SCREEN coordinates and go through WindowApi.get_bounds() / set_bounds(). pywebview reports bounds in physical
// pixels on a scaled display but pointer events are CSS px: k (1 or devicePixelRatio, whichever the reported width is closer to) converts the deltas.
function initResize() {
  const api = () => window.pywebview?.api, MIN = [900, 600], DIRS = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'];
  if (document.getElementById('rz') || typeof api()?.get_bounds !== 'function' || typeof api()?.set_bounds !== 'function') return;
  const box = mk('div'); box.id = 'rz'; box.setAttribute('aria-hidden', 'true');
  for (const d of DIRS) { const el = mk('i', 'rz-' + d); el.dataset.d = d; box.append(el); }
  document.body.append(box);
  let st = null, want = null, raf = 0, busy = false;
  const flush = async () => {
    raf = 0; if (!want || busy) return;
    const b = want; want = null; busy = true;
    try { await api().set_bounds(b.x, b.y, b.w, b.h); } catch { /* window closing */ }
    busy = false; if (want) raf = requestAnimationFrame(flush); // newest rect only: never a queue of stale ones
  };
  box.addEventListener('pointerdown', (e) => {
    const d = e.target.dataset?.d;
    if (!d || e.button !== 0) return;
    e.preventDefault(); e.target.setPointerCapture(e.pointerId);
    const me = st = { d, sx: e.screenX, sy: e.screenY, b: null, el: e.target, id: e.pointerId };
    Promise.resolve(api().get_bounds()).then((b) => { if (st === me && b) me.b = b; }).catch(() => { st = null; });
    document.body.classList.add('dragging');
  });
  box.addEventListener('pointermove', (e) => {
    if (!st || e.pointerId !== st.id || !st.b) return;
    const { d, b } = st, r = b.width / innerWidth, k = Math.abs(r - devicePixelRatio) < Math.abs(r - 1) ? devicePixelRatio : 1;
    const dx = (e.screenX - st.sx) * k, dy = (e.screenY - st.sy) * k, minW = MIN[0] * k, minH = MIN[1] * k;
    let { x, y, width: w, height: h } = b;
    if (d.includes('e')) w = Math.max(minW, b.width + dx);
    if (d.includes('s')) h = Math.max(minH, b.height + dy);
    if (d.includes('w')) { w = Math.max(minW, b.width - dx); x = b.x + b.width - w; } // the opposite edge stays where it was, also when the minimum clamps
    if (d.includes('n')) { h = Math.max(minH, b.height - dy); y = b.y + b.height - h; }
    want = { x: Math.round(x), y: Math.round(y), w: Math.round(w), h: Math.round(h) };
    raf ||= requestAnimationFrame(flush);
  });
  const end = (e) => { if (!st || e.pointerId !== st.id) return; try { st.el.releasePointerCapture(e.pointerId); } catch { /* already released */ } st = null; document.body.classList.remove('dragging'); };
  box.addEventListener('pointerup', end); box.addEventListener('pointercancel', end);
}

function initWindowControls() {
  const wc = document.getElementById('wc');
  if (!wc || winInited) return;
  winInited = true;
  const api = () => window.pywebview?.api, ready = () => typeof api()?.toggle_maximize === 'function';
  const mx = document.getElementById('wc-max');
  const sync = async () => {
    try {
      const m = !!(await api().is_maximized());
      wc.toggleAttribute('data-max', m); document.documentElement.toggleAttribute('data-max', m); // html[data-max] hides the resize handles
      const l = m ? 'Restore' : 'Maximize'; mx.title = l; mx.setAttribute('aria-label', l);
    } catch { /* bridge gone (window closing) */ }
  };
  const toggle = async () => { try { const m = !!(await api().toggle_maximize()); wc.toggleAttribute('data-max', m); document.documentElement.toggleAttribute('data-max', m); sync(); } catch { /* ignore */ } };
  const show = () => { if (!ready()) return; wc.hidden = false; sync(); initResize(); };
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
function cdot(p) { const c = colorOf(p); if (!c) return null; const d = mk('i', 'cdot'); d.style.setProperty('--pc', c); return d; }
function ico(cls, d) { const s = mk('span', cls), v = document.createElementNS(SVGNS, 'svg'), p = document.createElementNS(SVGNS, 'path'); v.setAttribute('viewBox', '0 0 16 16'); v.setAttribute('aria-hidden', 'true'); p.setAttribute('d', d); v.append(p); s.append(v); return s; }
const pinIcon = (cls) => ico(cls, 'M6.2 2h3.6l-.4 4.3L12 8.6V10H4V8.6l2.6-2.3zM8 10v4.5');
const dateOf = (v) => { // ISO string, epoch seconds or epoch milliseconds -> Date | null
  if (v == null || v === '') return null;
  const n = typeof v === 'string' && /^\d+(\.\d+)?$/.test(v) ? Number(v) : v, d = new Date(typeof n === 'number' ? (n < 1e12 ? n * 1000 : n) : n);
  return isNaN(d) ? null : d;
};
const normalize = () => { open = [...open.filter((id) => pinned.has(id)), ...open.filter((id) => !pinned.has(id))]; }; // pinned tabs are always the leftmost
const validClosed = () => closed.filter((id) => projOf(id) && !open.includes(id));
const cardOf = (id) => document.querySelector('.pr' + sel(id));
const flash = (anchor, msg) => { showErr(anchor || chipEl, msg); setTimeout(() => showErr(null), 5000); };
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
  paint(); persist();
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
  } catch (e) { const q = projOf(id); if (q) q.color = old; flash(cardOf(id), e.message || 'Could not save the colour'); }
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
  } catch (e) { flash(cardOf(id), e.message || 'Could not duplicate the project'); }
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
    await saveResponse(r, `${nameOf(id).replace(/[\\/:*?"<>|]+/g, '_')}.zip`);
  } catch (e) { flash(cardOf(id), e.message || 'Export failed'); }
}
async function saveResponse(r, fallback) { // browser download of a fetched file (name from Content-Disposition)
  const blob = await r.blob(), cd = r.headers.get('Content-Disposition') || '', m = /filename\*=UTF-8''([^;]+)/i.exec(cd) || /filename="?([^";]+)"?/i.exec(cd);
  let name = ''; try { name = m ? decodeURIComponent(m[1]) : ''; } catch { name = m ? m[1] : ''; }
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name || fallback;
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}
async function revealFolder(id) { try { await pwApi().reveal_project(id); } catch (e) { flash(cardOf(id), e?.message || 'Could not open the folder'); } }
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
  } catch (e) { flash(cardOf(id), e?.message || 'Could not copy the path'); }
}

// ---- context menu (launcher cards and the empty title bar): .cm look from ctxmenu.js, own controller. Esc / outside click / window blur close it; arrows, Home/End move, Right opens Color, Left/Esc leaves it ----
let cm = null, cmSub = null, cmAc = null, cmFrom = null, cmHost = document.body;
const hostOff = (h) => { if (h === document.body) return { l: 0, t: 0 }; const r = h.getBoundingClientRect(); return { l: r.left + h.clientLeft, t: r.top + h.clientTop }; }; // inside a modal <dialog> (contain: layout) fixed = relative to the dialog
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
  cmHost.append(s); cmSub = s; b.setAttribute('aria-expanded', 'true');
  const r = b.getBoundingClientRect(), w = s.offsetWidth, h = s.offsetHeight, off = hostOff(cmHost);
  s.style.left = Math.max(4, r.right + w + 4 > innerWidth ? r.left - w - 2 : r.right + 2) - off.l + 'px'; s.style.top = Math.max(4, Math.min(r.top - 4, innerHeight - h - 4)) - off.t + 'px';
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
  menuClose(); showErr(null);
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
  cmHost = from?.closest?.('dialog[open]') || document.body; cmHost.append(m); cm = m; cmAc = ac; cmFrom = from || document.activeElement;
  const w = m.offsetWidth, h = m.offsetHeight, off = hostOff(cmHost);
  m.style.left = Math.max(4, Math.min(x, innerWidth - w - 4)) - off.l + 'px'; m.style.top = Math.max(4, Math.min(y, innerHeight - h - 4)) - off.t + 'px';
  (kb ? m.querySelector('.cm-i:not([aria-disabled=true])') || m : m).focus();
  m.addEventListener('contextmenu', (e) => e.preventDefault());
  m.addEventListener('focusout', (e) => { const nx = e.relatedTarget; if (nx && !m.contains(nx) && !cmSub?.contains(nx)) menuClose(); }, o);
  document.addEventListener('pointerdown', (e) => { if (!m.contains(e.target) && !cmSub?.contains(e.target)) menuClose(); }, { signal: ac.signal, capture: true });
  addEventListener('keydown', menuKey, { signal: ac.signal, capture: true });
  addEventListener('blur', () => menuClose(), o); addEventListener('resize', () => menuClose(), o);
}
const barItems = () => [
  { l: 'New Project', k: 'Ctrl+Alt+T', run: newProject },
  { l: 'Reopen closed project', k: 'Ctrl+Shift+T', off: !validClosed().length, run: reopenClosed },
];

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
  menuClose();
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
  c.ac.abort(); chipEl?.classList.remove('cyc'); syncChip();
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
  cyc.i = (cyc.i + dir + cyc.ids.length) % cyc.ids.length;
  if (chipEl) { chipEl.classList.add('cyc'); chipEl.querySelector('.nm').textContent = nameOf(cyc.ids[cyc.i]); } // the target shows in the header chip while Ctrl is held
}
function shortcuts(e) { // capture phase: Monaco must not swallow these. Ctrl+Shift+T reopen | Ctrl+Shift+A switcher | Ctrl(+Shift)+Tab cycle
  if (e.isComposing || e.altKey || e.getModifierState?.('AltGraph')) return;
  if (cyc && e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cycEnd(false); return; }
  if (e.target?.closest?.('.rin, .imp-in, .pr-rin')) return; // editing a name / a path: leave the keys alone
  const k = e.key.toLowerCase(), mod = e.ctrlKey || e.metaKey;
  if (mod && e.shiftKey && (e.code === 'KeyA' || k === 'a')) { e.preventDefault(); e.stopPropagation(); switcherOpen(); return; }
  if (document.querySelector('dialog[open]')) return;
  if (mod && e.shiftKey && (e.code === 'KeyT' || k === 't')) { e.preventDefault(); e.stopPropagation(); reopenClosed(); }
  else if (e.ctrlKey && !e.metaKey && e.key === 'Tab' && open.length > 1) { e.preventDefault(); e.stopPropagation(); cycStep(e.shiftKey ? -1 : 1); }
}

// ---- Step 1.4f: Project Launcher. Replaces the project tab strip: the app starts on a full-window project screen (open / create / import / rename / colour / duplicate / delete); choosing a project enters its workspace. One project is shown at a time;
// the header only carries a chip with the current project (click = back to the launcher). Bookkeeping above (open / pinned / closed / MRU lists, run polling) feeds the launcher and the shortcuts. Names only via textContent (mk). ----
let chipEl = null, lcEl = null, lcComp = null, lcOpen = false, lcEntered = false, lcWant = false;
function syncChip() {
  if (!chipEl) return;
  const p = projOf(state.active), dot = chipEl.querySelector('.cdot'), c = colorOf(p);
  chipEl.querySelector('.nm').textContent = cyc ? nameOf(cyc.ids[cyc.i]) : lcOpen ? 'Projects' : p?.name || state.active || 'Projects';
  chipEl.toggleAttribute('data-run', [...running].some((id) => id !== state.active)); // another project is running in the background
  if (c && !lcOpen) dot.style.setProperty('--pc', c); else dot.style.removeProperty('--pc');
  chipEl.setAttribute('aria-expanded', String(lcOpen));
}
function showLauncher() {
  if (!lcEl || lcOpen) return;
  lcOpen = true; lcEl.hidden = false; menuClose(); showErr(null);
  const m = document.getElementById('main'); if (m) m.inert = true; // nothing behind the launcher can take keystrokes
  if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
  lcComp.reset(); syncChip(); lcComp.focusSearch();
}
function hideLauncher() {
  if (!lcOpen) return;
  lcOpen = false; lcEntered = true; lcEl.hidden = true; syncChip();
  const m = document.getElementById('main'); if (m) m.inert = false;
  window.dispatchEvent(new CustomEvent('qubit:launcher', { detail: { open: false } }));
}
function lcEnter(id) { activate(id); hideLauncher(); }

// ---- Step 1.4h-2: the project manager. ONE component renders both the full-window launcher (mode "page") and the Open Project modal (mode "modal"): search (fuzzy, Ctrl+F), filter chips, sort, list / grid,
// multi-select, bulk action bar, trash. Rows are rendered lazily (only the visible window is in the DOM). Names only via textContent (mk). Server: POST /api/projects/bulk, /api/projects/trash*. ----
const LS_VIEW = 'qubit.launcher.view', LS_SORT = 'qubit.launcher.sort', TRASH_DAYS = 30; // TRASH_DAYS: only used when a trash entry carries no days_left / purge date
const LIST_H = 38, GRID_H = 96, GAP = 10, PAD = 4, MINW = 250, BUF = 4;
const SORTS = [['opened', 'Last opened'], ['name', 'Name'], ['created', 'Created'], ['modified', 'Last modified'], ['size', 'Size']];
const lsGet = (k) => { try { return localStorage.getItem(k) || ''; } catch { return ''; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch { /* storage blocked */ } };
const prefs = (() => { const [k, d] = lsGet(LS_SORT).split(':'); return { view: lsGet(LS_VIEW) === 'grid' ? 'grid' : 'list', sort: SORTS.some((x) => x[0] === k) ? k : 'opened', dir: d === 'asc' ? 'asc' : 'desc' }; })();
const ts = (v) => dateOf(v)?.getTime() ?? null;
const ago = (v) => { const d = dateOf(v); if (!d) return '–'; const s = (Date.now() - d.getTime()) / 1000; if (s < 45) return 'just now'; if (s < 3600) return `${Math.round(s / 60)}m ago`; if (s < 86400) return `${Math.round(s / 3600)}h ago`; if (s < 2592000) return `${Math.floor(s / 86400)}d ago`; return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }); };
const bytes = (n) => !Number.isFinite(n) ? '–' : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB` : n < 1073741824 ? `${(n / 1048576).toFixed(n < 10485760 ? 1 : 0)} MB` : `${(n / 1073741824).toFixed(1)} GB`;
const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
const colorName = (p) => { const c = typeof p?.color === 'string' ? p.color.trim().toLowerCase() : ''; return COLORS.includes(c) ? c : ''; };

// trash entries: tolerant of the exact field names (trash_id | id, name, deleted_at, days_left | purge_at | expires_at)
const tidOf = (t) => String(t?.trash_id ?? t?.id ?? '');
const tNameOf = (t) => String(t?.name ?? t?.original_name ?? t?.project_id ?? t?.id ?? 'Project');
const tDays = (t) => {
  const n = t?.days_left ?? t?.days_remaining;
  if (Number.isFinite(n)) return Math.max(0, Math.ceil(n));
  const end = dateOf(t?.purge_at ?? t?.expires_at ?? t?.purge_on), del = dateOf(t?.deleted_at), at = end ? end.getTime() : del ? del.getTime() + TRASH_DAYS * 864e5 : NaN;
  return Number.isFinite(at) ? Math.max(0, Math.ceil((at - Date.now()) / 864e5)) : null;
};
const tUrl = (tid) => `/api/projects/trash/${encodeURIComponent(tid)}`;
async function plJson(method, url, body) { // JSON request, parsed body or throws Error(server message)
  const r = await api(url, { method, headers: body !== undefined ? { 'Content-Type': 'application/json' } : {}, body: body !== undefined ? JSON.stringify(body) : undefined }), j = await r.json().catch(() => null);
  if (!r.ok) throw new Error(errText(j, r));
  return j;
}
async function trashFetch() { const j = await plJson('GET', '/api/projects/trash'); return Array.isArray(j) ? j : [j?.items, j?.trash, j?.projects].find(Array.isArray) || []; }
async function loadTrash() {
  trashBusy = true; for (const c of lcs) c.render();
  try { trashList = await trashFetch(); trashErr = ''; } catch (e) { trashErr = e.message || 'Could not load the trash'; }
  trashBusy = false; for (const c of lcs) c.render();
}
async function bulk(action, ids, value) { // POST /api/projects/bulk -> [{id, ok, error?}]
  const body = { action, ids }; if (value !== undefined) body.value = value;
  const j = await plJson('POST', '/api/projects/bulk', body);
  return Array.isArray(j) ? j : Array.isArray(j?.results) ? j.results : [];
}
function tally(ids, res) { // -> {ok: ids that worked, lines: "name: error" for the others}
  const by = new Map(res.map((r) => [r?.id, r])), ok = [], lines = [];
  for (const id of ids) { const r = by.get(id); if (r?.ok) ok.push(id); else lines.push(`${nameOf(id)}: ${r?.error || 'failed'}`); }
  return { ok, lines };
}
function ptoast({ msg, kind = 'info', lines = [], act, ms = 6000, host }) { // result / undo toast (own element: the shared toast() has no action button); inside a modal it lives in the dialog
  const box = host?.isConnected ? host : document.getElementById('toasts');
  if (!box) return;
  const t = mk('div', `toast ${kind} pl-t`), body = mk('div', 'pl-tb'); let timer = 0;
  t.setAttribute('role', kind === 'error' ? 'alert' : 'status'); body.append(mk('div', '', msg));
  if (lines.length) { const ul = mk('ul', 'pl-tl'); for (const l of lines.slice(0, 8)) ul.append(mk('li', '', l)); if (lines.length > 8) ul.append(mk('li', '', `and ${lines.length - 8} more`)); body.append(ul); }
  t.append(body);
  const end = () => { clearTimeout(timer); t.remove(); };
  if (act) { const b = mk('button', 'pl-ta', act.label); b.type = 'button'; b.onclick = (e) => { e.stopPropagation(); end(); act.run(); }; t.append(b); }
  t.onclick = end; timer = setTimeout(end, lines.length ? Math.max(ms, 9000) : ms); box.append(t);
}

function createLauncher(o) { // o: {mode: 'page' | 'modal', enter(id), onImported?()} -> {el, h, render, light, reset, focusSearch, busy, destroy}
  const uid = `pl${++plSeq}`, nodes = new Map(), S = { q: '', filter: 'all', sel: new Set(), anchor: '', cur: '', items: [], pos: new Map(), cols: 1, rowH: LIST_H, cellW: 0, edit: false, dirty: false, asking: false, lload: false, busy: false };
  const root = mk('div', 'pl'), tools = mk('div', 'pl-tools'), q = mk('input', 'pl-q'), sortB = mk('button', 'btn pl-sort'), dirB = mk('button', 'pl-ib pl-i'), seg = mk('span', 'pl-seg'), vList = mk('button', 'pl-ib pl-i'), vGrid = mk('button', 'pl-ib pl-i');
  const imp = mk('button', 'btn', 'Import Folder'), add = mk('button', 'btn primary', 'New Project'), chips = mk('div', 'pl-chips'), meta = mk('div', 'pl-meta'), count = mk('span', 'pl-count'), emptyB = mk('button', 'btn pl-empty-b', 'Empty trash');
  const bar = mk('div', 'pl-bar'), scroll = mk('div', 'pl-scroll'), spacer = mk('div', 'pl-sp'), empty = mk('div', 'pl-empty'), skel = mk('div', 'pl-skel'), toastHost = o.mode === 'modal' ? mk('div', 'pl-toasts') : null;
  const h = importBlock(() => tools); h.done = () => o.onImported?.();
  const say = (x) => ptoast({ ...x, host: toastHost });
  const want = async (fn) => { if (o.mode === 'page') lcWant = true; try { return await fn(); } finally { if (o.mode === 'page') lcWant = false; } }; // page: a project created / imported / duplicated here is entered (the qubit:project handler closes the launcher)
  h.trigger = () => want(() => importFolder(h));
  q.type = 'search'; q.placeholder = 'Search projects…'; q.spellcheck = false; q.autocomplete = 'off'; q.setAttribute('aria-label', 'Search projects (Ctrl+F)'); q.title = 'Search (Ctrl+F)';
  for (const b of [sortB, dirB, vList, vGrid, imp, add, emptyB]) b.type = 'button';
  vList.append(ico('', 'M2 4h12M2 8h12M2 12h12')); vList.setAttribute('aria-label', 'List view'); vList.title = 'List view';
  vGrid.append(ico('', 'M2.5 2.5h4.5v4.5h-4.5zM9 2.5h4.5v4.5h-4.5zM2.5 9h4.5v4.5h-4.5zM9 9h4.5v4.5h-4.5z')); vGrid.setAttribute('aria-label', 'Grid view'); vGrid.title = 'Grid view';
  seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', 'View'); seg.append(vList, vGrid);
  sortB.setAttribute('aria-haspopup', 'menu');
  tools.append(q, sortB, dirB, seg, imp); if (o.mode === 'page') tools.append(add);
  chips.setAttribute('role', 'group'); chips.setAttribute('aria-label', 'Filter projects'); count.setAttribute('role', 'status'); count.setAttribute('aria-live', 'polite'); emptyB.hidden = true; meta.append(count, emptyB);
  scroll.setAttribute('role', 'listbox'); scroll.setAttribute('aria-multiselectable', 'true'); scroll.setAttribute('aria-label', 'Projects'); scroll.tabIndex = 0;
  for (let i = 0; i < 7; i++) skel.append(mk('div', 'pl-sk')); skel.setAttribute('aria-hidden', 'true'); skel.hidden = true;
  scroll.append(spacer, empty, skel); bar.hidden = true; bar.setAttribute('role', 'toolbar'); bar.setAttribute('aria-label', 'Selected projects');
  root.append(tools, h.el, chips, meta, bar, scroll); if (toastHost) root.append(toastHost);

  // ---- bulk bar ----
  const bb = (label, cls, fn) => { const b = mk('button', 'pl-b ' + cls, label); b.type = 'button'; b.onclick = (ev) => fn(ev); bar.append(b); return b; };
  const openB = bb('Open', 'n', () => doOpen(selIds())), pinB = bb('Pin', 'n', () => doPin(selIds(), !selIds().every((id) => pinned.has(id)))), colB = bb('Color ▸', 'n', (ev) => colorMenu(colB, ev.detail === 0));
  const dupB = bb('Duplicate', 'n', () => doDup(selIds())), expB = bb('Export ZIP', 'n', () => doExport(selIds())), delB = bb('Delete', 'n bad', () => askDelete(selIds()));
  const resB = bb('Restore', 't', () => restore(selIds())), purB = bb('Delete forever', 't bad', () => askPurge(selIds()));
  bar.append(mk('span', 'sp')); bb('Clear', '', () => { clearSel(); scroll.focus({ preventScroll: true }); });

  // ---- data -> items ----
  const passes = (p) => { const f = S.filter; return f === 'all' || (f === 'open' ? open.includes(p.id) : f === 'pinned' ? pinned.has(p.id) : f === 'running' ? running.has(p.id) : f.startsWith('c:') ? colorName(p) === f.slice(2) : true); };
  function build() {
    const tr = S.filter === 'trash', t = S.q.trim().toLowerCase();
    if (S.filter.startsWith('c:') && !state.list.some((p) => colorName(p) === S.filter.slice(2))) S.filter = 'all';
    let a = tr ? trashList.map((x) => ({ id: tidOf(x), x, name: tNameOf(x) })) : state.list.filter((p) => p?.id && passes(p)).map((p) => ({ id: p.id, p, name: String(p.name ?? p.id) }));
    if (t) a = a.map((e) => { const r1 = rank(e.name, t), r2 = tr ? -1 : rank(e.id, t); e.r = r1 < 0 ? r2 : r2 < 0 ? r1 : Math.min(r1, r2); return e; }).filter((e) => e.r >= 0);
    const key = (e) => { const p = e.p; switch (prefs.sort) { case 'name': return e.name.toLowerCase(); case 'created': return ts(p.created_at); case 'modified': return ts(p.last_modified ?? p.updated_at); case 'size': return Number.isFinite(p.size_bytes) ? p.size_bytes : null; default: return ts(p.last_opened); } };
    const nm = (x, y) => x.name.localeCompare(y.name, undefined, { numeric: true });
    if (tr) a.sort((x, y) => (ts(y.x.deleted_at) ?? 0) - (ts(x.x.deleted_at) ?? 0) || nm(x, y));
    else {
      for (const e of a) { e.k = key(e); e.pin = pinned.has(e.id); }
      a.sort((x, y) => {
        if (t && x.r !== y.r) return x.r - y.r;
        if (x.pin !== y.pin) return x.pin ? -1 : 1; // pinned projects float to the top
        if (x.k == null || y.k == null) return x.k == null && y.k == null ? nm(x, y) : x.k == null ? 1 : -1; // unknown values always last
        const c = typeof x.k === 'string' ? x.k.localeCompare(y.k, undefined, { numeric: true }) : x.k - y.k;
        return (prefs.dir === 'desc' ? -c : c) || nm(x, y);
      });
    }
    S.items = a; S.pos = new Map(a.map((e, i) => [e.id, i]));
    S.sel = new Set([...S.sel].filter((id) => S.pos.has(id))); // never act on something that is not visible
    if (!S.pos.has(S.anchor)) S.anchor = ''; if (!S.pos.has(S.cur)) S.cur = '';
  }
  const selIds = () => S.items.filter((e) => S.sel.has(e.id)).map((e) => e.id);

  // ---- rendering (virtual window) ----
  function makeRow(e, i) {
    const el = mk('div', 'pr'), ck = mk('button', 'pr-ck'), n = mk('span', 'pr-n'), mt = mk('span', 'pr-meta'), tr = !e.p, src = e.p || e.x, dot = mk('i', 'cdot'), col = colorOf(src), nm = mk('span', 'pr-nm', e.name);
    const sp = (cls, text, label, title) => { const x = mk('span', cls, text); if (label) x.dataset.l = label; if (title) x.title = title; return x; };
    el.id = `${uid}-${i}`; el.dataset.id = e.id; el.setAttribute('role', 'option'); el.setAttribute('aria-posinset', String(i + 1)); el.setAttribute('aria-setsize', String(S.items.length)); el.classList.toggle('t', tr);
    ck.type = 'button'; ck.tabIndex = -1; ck.setAttribute('role', 'checkbox'); ck.setAttribute('aria-label', `Select ${e.name}`);
    if (col) dot.style.setProperty('--pc', col);
    nm.title = e.name; n.append(nm); if (!tr && pinned.has(e.id)) n.append(pinIcon('pinic'));
    n.append(mk('span', 'pr-run', 'Running'), mk('span', 'pr-tag'));
    mt.append(sp('pr-f', Number.isInteger(src?.file_count) ? plural(src.file_count, 'file') : '–', '', 'Files'), sp('pr-s', bytes(src?.size_bytes), '', 'Size'));
    if (tr) { const d = tDays(e.x); mt.append(sp('pr-m', ago(e.x.deleted_at), 'Deleted', dateOf(e.x.deleted_at)?.toLocaleString() || ''), sp('pr-o' + (d != null && d <= 3 ? ' warn' : ''), d == null ? '–' : d === 0 ? 'purges today' : `${plural(d, 'day')} left`, '', 'Days left before the trash is purged')); }
    else mt.append(sp('pr-m', ago(src.last_modified ?? src.updated_at), 'Modified', `Last modified ${dateOf(src.last_modified ?? src.updated_at)?.toLocaleString() || ''}`), sp('pr-o', ago(src.last_opened), 'Opened', `Last opened ${dateOf(src.last_opened)?.toLocaleString() || ''}`));
    el.append(ck, dot, n, mt);
    if (tr) { const x = mk('span', 'pr-x'), a = mk('button', 'pl-b pr-rs', 'Restore'), b = mk('button', 'pl-b bad pr-pg', 'Delete forever'); a.type = b.type = 'button'; a.tabIndex = b.tabIndex = -1; x.append(a, b); el.append(x); }
    rowState(el, e.id);
    const grid = prefs.view === 'grid', i2 = S.pos.get(e.id), r = Math.floor(i2 / S.cols), c = i2 % S.cols;
    el.style.top = (grid ? PAD + r * S.rowH : r * S.rowH) + 'px'; el.style.left = (grid ? PAD + c * (S.cellW + GAP) : PAD) + 'px'; el.style.width = S.cellW + 'px'; el.style.height = (grid ? GRID_H : LIST_H - 2) + 'px';
    return el;
  }
  function rowState(el, id) {
    const on = S.sel.has(id), tag = el.querySelector('.pr-tag');
    el.classList.toggle('sel', on); el.classList.toggle('foc', id === S.cur); el.setAttribute('aria-selected', String(on)); el.querySelector('.pr-ck').setAttribute('aria-checked', String(on));
    if (!el.classList.contains('t')) { el.toggleAttribute('data-run', running.has(id)); tag.textContent = id === state.active ? 'Active' : open.includes(id) ? 'Open' : ''; }
  }
  function paintRows() {
    if (!S.items.length || !S.cellW) return;
    const top = scroll.scrollTop, hh = scroll.clientHeight || 480, i0 = Math.max(0, Math.floor(top / S.rowH) - BUF) * S.cols, i1 = Math.min(S.items.length, (Math.ceil((top + hh) / S.rowH) + BUF) * S.cols);
    for (const [id, el] of nodes) { const i = S.pos.get(id); if (i == null || i < i0 || i >= i1) { el.remove(); nodes.delete(id); } }
    for (let i = i0; i < i1; i++) { const e = S.items[i]; if (nodes.has(e.id)) continue; const el = makeRow(e, i); nodes.set(e.id, el); spacer.append(el); }
  }
  function layout() {
    const grid = prefs.view === 'grid', w = scroll.clientWidth - 2 * PAD;
    root.dataset.view = prefs.view; if (w <= 0) return;
    root.toggleAttribute('data-compact', w < 560);
    S.cols = grid ? Math.max(1, Math.floor((w + GAP) / (MINW + GAP))) : 1; S.cellW = grid ? (w - (S.cols - 1) * GAP) / S.cols : w; S.rowH = grid ? GRID_H + GAP : LIST_H;
    spacer.style.height = Math.ceil(S.items.length / S.cols) * S.rowH + (grid ? PAD : 0) + 'px';
    for (const el of nodes.values()) el.remove(); nodes.clear();
    paintRows(); setCur(S.cur);
  }
  function emptyDraw() {
    const tr = S.filter === 'trash', load = (tr && trashBusy && !trashList.length) || (S.lload && !state.list.length);
    skel.hidden = !load; empty.replaceChildren();
    if (load || S.items.length) { empty.hidden = true; return; }
    empty.hidden = false;
    const msg = (b, s) => { empty.append(mk('b', '', b)); if (s) empty.append(mk('span', '', s)); };
    if (tr) { if (trashErr) msg('Could not load the trash', trashErr); else if (S.q.trim()) msg('No deleted project matches your search'); else msg('Trash is empty', 'Deleted projects stay here until they are purged.'); }
    else if (!state.list.length) msg('No projects yet', o.mode === 'page' ? 'Create one with New Project, or import a folder.' : 'Import a folder to get started.');
    else { msg(S.q.trim() ? 'No project matches your search' : 'No project matches this filter', 'Try another search or filter.'); const b = mk('button', 'btn', 'Clear search and filters'); b.type = 'button'; b.onclick = () => { S.q = q.value = ''; S.filter = 'all'; render(); }; empty.append(b); }
  }
  function chipsDraw() {
    const list = [['all', 'All'], ['open', 'Open'], ['pinned', 'Pinned'], ['running', 'Running']], cs = COLORS.filter((c) => state.list.some((p) => colorName(p) === c)), nodesC = [];
    const chip = (f, label, cls) => { const b = mk('button', 'pl-chip' + (cls ? ' ' + cls : ''), label); b.type = 'button'; b.setAttribute('aria-pressed', String(S.filter === f)); b.onclick = () => setFilter(f); return b; };
    for (const [f, l] of list) nodesC.push(chip(f, l));
    for (const c of cs) { const b = chip('c:' + c, '', 'c'), d = mk('i', 'cdot'); d.style.setProperty('--pc', `var(--pc-${c})`); b.append(d); b.setAttribute('aria-label', `Color ${c}`); b.title = cap(c); nodesC.push(b); }
    nodesC.push(chip('trash', trashList.length ? `Trash (${trashList.length})` : 'Trash', 'tr'));
    const had = chips.contains(document.activeElement); chips.replaceChildren(...nodesC);
    if (had) chips.querySelector('[aria-pressed=true]')?.focus({ preventScroll: true }); // the clicked chip was rebuilt: keep the keyboard focus on its successor
    const tr = S.filter === 'trash'; sortB.hidden = dirB.hidden = tr; emptyB.hidden = !(tr && trashList.length);
    const sl = SORTS.find((x) => x[0] === prefs.sort)[1]; sortB.replaceChildren('Sort: ', mk('b', '', sl), mk('span', '', '▾'));
    dirB.replaceChildren(ico('', prefs.dir === 'asc' ? 'M8 13V3M4 7l4-4 4 4' : 'M8 3v10M4 9l4 4 4-4')); dirB.setAttribute('aria-label', prefs.dir === 'asc' ? 'Ascending' : 'Descending'); dirB.title = prefs.dir === 'asc' ? 'Ascending (click to reverse)' : 'Descending (click to reverse)';
    vList.setAttribute('aria-pressed', String(prefs.view === 'list')); vGrid.setAttribute('aria-pressed', String(prefs.view === 'grid'));
  }
  function countDraw() {
    const tr = S.filter === 'trash', n = S.items.length, tot = tr ? trashList.length : state.list.length;
    let t = tr ? (n === tot ? `${n} in trash` : `${n} of ${tot} in trash`) : n === tot ? plural(n, 'project') : `${n} of ${tot} projects`;
    if (S.sel.size) t += ` · ${S.sel.size} selected`;
    count.textContent = tot || n ? t : '';
  }
  function barSync() {
    const n = S.sel.size, tr = S.filter === 'trash'; bar.hidden = !n; root.toggleAttribute('data-sel', n > 0);
    if (!n) return;
    for (const b of bar.querySelectorAll('.n')) b.hidden = tr;
    for (const b of bar.querySelectorAll('.t')) b.hidden = !tr;
    if (!tr) pinB.textContent = selIds().every((id) => pinned.has(id)) ? 'Unpin' : 'Pin';
  }
  function syncSel() { for (const [id, el] of nodes) rowState(el, id); barSync(); countDraw(); }
  function render() { // full refresh from state.list / trash cache; deferred while hidden or while a name is being edited
    if (!root.isConnected || !root.getClientRects().length || S.edit) { S.dirty = true; return; }
    S.dirty = false; build(); chipsDraw(); layout(); emptyDraw(); barSync(); countDraw();
  }

  // ---- selection / focus ----
  function setCur(id, go) {
    S.cur = id || '';
    if (go && id) { const i = S.pos.get(id); if (i != null) reveal(i); }
    for (const [k, el] of nodes) el.classList.toggle('foc', k === S.cur);
    const el = nodes.get(S.cur); if (el) scroll.setAttribute('aria-activedescendant', el.id); else scroll.removeAttribute('aria-activedescendant');
  }
  function reveal(i) { const top = Math.floor(i / S.cols) * S.rowH, bot = top + S.rowH + PAD; if (top < scroll.scrollTop) scroll.scrollTop = top; else if (bot > scroll.scrollTop + scroll.clientHeight) scroll.scrollTop = bot - scroll.clientHeight; paintRows(); }
  const pick = (id) => { S.sel = new Set([id]); S.anchor = id; syncSel(); };
  const toggle = (id) => { if (S.sel.has(id)) S.sel.delete(id); else S.sel.add(id); S.anchor = id; syncSel(); };
  const clearSel = () => { S.sel = new Set(); S.anchor = ''; syncSel(); };
  function range(id) {
    const a = S.pos.get(S.anchor || S.cur || id), b = S.pos.get(id);
    if (a == null || b == null) { pick(id); return; }
    if (!S.anchor) S.anchor = S.items[a].id;
    S.sel = new Set(S.items.slice(Math.min(a, b), Math.max(a, b) + 1).map((e) => e.id)); syncSel();
  }
  function setFilter(f) { S.filter = S.filter === f && f !== 'all' ? 'all' : f; S.sel = new Set(); S.anchor = ''; scroll.scrollTop = 0; if (S.filter === 'trash') loadTrash(); render(); }

  // ---- in-UI confirm (count + up to 5 names) ----
  function ask({ title, text, names = [], ok, danger = true }) {
    return new Promise((res) => {
      const ov = mk('div', 'pl-cf'), box = mk('div', 'pl-cb'), cancel = mk('button', 'btn', 'Cancel'), yes = mk('button', 'btn ' + (danger ? 'danger' : 'primary'), ok), act = mk('div', 'btns'), t = mk('h3', '', title), p = mk('p', '', text);
      t.id = `${uid}-ct`; p.id = `${uid}-cp`; box.setAttribute('role', 'alertdialog'); box.setAttribute('aria-modal', 'true'); box.setAttribute('aria-labelledby', t.id); box.setAttribute('aria-describedby', p.id);
      cancel.type = yes.type = 'button'; act.append(cancel, yes); box.append(t, p);
      if (names.length) { const ul = mk('ul', 'pl-cn'); for (const n of names.slice(0, 5)) ul.append(mk('li', '', n)); if (names.length > 5) ul.append(mk('li', 'more', `and ${names.length - 5} more`)); box.append(ul); }
      box.append(act); ov.append(box); S.asking = true;
      const lock = (v) => { for (const e of [tools, chips, meta, bar, scroll]) e.inert = v; };
      const done = (v) => { S.asking = false; lock(false); ov.remove(); scroll.focus({ preventScroll: true }); res(v); };
      cancel.onclick = () => done(false); yes.onclick = () => done(true);
      ov.addEventListener('mousedown', (e) => { if (e.target === ov) done(false); });
      ov.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); done(false); }
        else if (e.key === 'Tab') { e.preventDefault(); (document.activeElement === yes ? cancel : yes).focus(); }
        else e.stopPropagation();
      });
      lock(true); root.append(ov); yes.focus();
    });
  }
  async function guard(fn) { if (S.busy) return; S.busy = true; root.setAttribute('aria-busy', 'true'); try { await fn(); } finally { S.busy = false; root.removeAttribute('aria-busy'); if (!root.contains(document.activeElement)) scroll.focus({ preventScroll: true }); } } // a closed menu leaves the focus on <body>: bring it back so Delete / Esc / arrows keep working

  // ---- actions on projects ----
  function doOpen(ids) {
    ids = ids.filter(projOf); if (!ids.length) return;
    for (const id of ids.slice(1)) if (!open.includes(id)) { open.push(id); closed = closed.filter((x) => x !== id); } // the others become open tabs; the first one is entered
    if (ids.length > 1) { normalize(); persist(); }
    o.enter(ids[0]);
  }
  const doPin = (ids, on) => guard(async () => {
    if (ids.length === 1) { const id = ids[0]; if (pinned.has(id) !== on) { if (!open.includes(id)) { open.push(id); normalize(); } togglePin(id); } render(); return; }
    let res; try { res = await bulk(on ? 'pin' : 'unpin', ids); } catch (e) { say({ msg: e.message || 'Could not pin', kind: 'error' }); return; }
    const { ok, lines } = tally(ids, res);
    for (const id of ok) { if (on) { if (!open.includes(id)) open.push(id); pinned.add(id); } else pinned.delete(id); }
    normalize(); persist(); paint(); render();
    say(lines.length ? { msg: `${on ? 'Pinned' : 'Unpinned'} ${ok.length} of ${ids.length}`, kind: 'error', lines } : { msg: `${on ? 'Pinned' : 'Unpinned'} ${plural(ok.length, 'project')}`, kind: 'ok' });
  });
  const doColor = (ids, c) => guard(async () => {
    if (ids.length === 1) { await setColorLabel(ids[0], c); render(); return; }
    let res; try { res = await bulk('color', ids, c); } catch (e) { say({ msg: e.message || 'Could not set the colour', kind: 'error' }); return; }
    const { ok, lines } = tally(ids, res);
    for (const id of ok) { const p = projOf(id); if (p) p.color = c; }
    paint(); render();
    say(lines.length ? { msg: `Colour set on ${ok.length} of ${ids.length}`, kind: 'error', lines } : { msg: `Colour ${c ? 'set' : 'cleared'} on ${plural(ok.length, 'project')}`, kind: 'ok' });
  });
  const doDup = (ids) => guard(async () => {
    if (ids.length === 1) { await want(() => duplicate(ids[0])); render(); return; }
    const before = new Set(state.list.map((p) => p?.id));
    let res; try { res = await bulk('duplicate', ids); } catch (e) { say({ msg: e.message || 'Could not duplicate', kind: 'error' }); return; }
    const { ok, lines } = tally(ids, res);
    await reloadList().catch(() => {});
    const fresh = state.list.filter((p) => p?.id && !before.has(p.id)).map((p) => p.id);
    if (fresh.length && S.filter !== 'trash') { S.sel = new Set(fresh); S.anchor = fresh[0]; render(); const i = S.pos.get(fresh[0]); if (i != null) { setCur(fresh[0], true); } }
    say(lines.length ? { msg: `Duplicated ${ok.length} of ${ids.length}`, kind: 'error', lines } : { msg: `Duplicated ${plural(ok.length, 'project')}`, kind: 'ok' });
  });
  const doExport = (ids) => guard(async () => {
    if (ids.length === 1) { await exportZip(ids[0]); return; }
    try {
      if (pwHas('save_bulk_zip')) { // desktop: native save dialog in WindowApi
        const r = await pwApi().save_bulk_zip(ids);
        if (r && typeof r === 'object' && r.error) throw new Error(String(r.error));
        if (r && !(typeof r === 'object' && (r.cancelled || r.canceled))) say({ msg: `Exported ${plural(ids.length, 'project')}`, kind: 'ok' });
        return;
      }
      const r = await api('/api/projects/bulk', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'export', ids }) });
      if (!r.ok || /json/i.test(r.headers.get('Content-Type') || '')) { const j = await r.json().catch(() => null), res = Array.isArray(j) ? j : j?.results; if (r.ok && Array.isArray(res)) { const { lines } = tally(ids, res); say({ msg: 'Export failed', kind: 'error', lines }); return; } throw new Error(errText(j, r)); }
      await saveResponse(r, 'qubit-projects.zip'); say({ msg: `Exported ${plural(ids.length, 'project')}`, kind: 'ok' });
    } catch (e) { say({ msg: e.message || 'Export failed', kind: 'error' }); }
  });
  async function askDelete(ids) {
    if (!ids.length || S.busy) return;
    if (ids.length >= state.list.length) { say({ msg: 'The last project cannot be deleted', kind: 'error' }); return; }
    const yes = await ask({ title: `Delete ${plural(ids.length, 'project')}?`, text: 'They move to the Trash, where you can restore them.', names: ids.map(nameOf), ok: 'Delete' });
    if (yes) await guard(() => doDelete(ids));
  }
  async function doDelete(ids) {
    const before = await trashFetch().then((l) => new Set(l.map(tidOf)), () => null), names = ids.map(nameOf);
    let res;
    if (ids.length === 1) { try { await call('remove', ids[0]); res = [{ id: ids[0], ok: true }]; } catch (e) { res = [{ id: ids[0], ok: false, error: e.message }]; } }
    else { try { res = await bulk('delete', ids); } catch (e) { say({ msg: e.message || 'Delete failed', kind: 'error' }); return; } }
    const { ok, lines } = tally(ids, res);
    if (ok.length) await forgetProjects(ok);
    let made = [];
    try { trashList = await trashFetch(); made = before ? trashList.filter((t) => !before.has(tidOf(t))) : trashList.filter((t) => names.includes(tNameOf(t))); } catch { /* no undo without the trash list */ }
    S.sel = new Set(); render();
    say({ msg: lines.length ? `Deleted ${ok.length} of ${ids.length}` : `Deleted ${plural(ok.length, 'project')}`, kind: lines.length ? 'error' : 'ok', lines, ms: 8000, act: ok.length && made.length ? { label: 'Undo', run: () => restore(made.map(tidOf), true) } : null });
  }
  async function restore(tids, undo) {
    if (!tids.length) return;
    const lines = []; let n = 0;
    for (const tid of tids) { try { await plJson('POST', tUrl(tid) + '/restore'); n++; } catch (e) { const t = trashList.find((x) => tidOf(x) === tid); lines.push(`${t ? tNameOf(t) : tid}: ${e.message || 'failed'}`); } }
    await reloadList().catch(() => {}); try { trashList = await trashFetch(); } catch { /* keep the old list */ }
    S.sel = new Set(); paint(); for (const c of lcs) c.render();
    say(lines.length ? { msg: `Restored ${n} of ${tids.length}`, kind: 'error', lines } : { msg: `${undo ? 'Undone: restored' : 'Restored'} ${plural(n, 'project')}`, kind: 'ok' });
  }
  async function askPurge(tids) {
    if (!tids.length || S.busy) return;
    const names = tids.map((tid) => { const t = trashList.find((x) => tidOf(x) === tid); return t ? tNameOf(t) : tid; });
    if (!(await ask({ title: `Delete ${plural(tids.length, 'project')} forever?`, text: 'This cannot be undone.', names, ok: 'Delete forever' }))) return;
    await guard(async () => {
      const lines = []; let n = 0;
      for (const tid of tids) { try { await plJson('DELETE', tUrl(tid)); n++; } catch (e) { lines.push(`${names[tids.indexOf(tid)]}: ${e.message || 'failed'}`); } }
      try { trashList = await trashFetch(); } catch { /* keep */ }
      S.sel = new Set(); for (const c of lcs) c.render();
      say(lines.length ? { msg: `Deleted ${n} of ${tids.length} forever`, kind: 'error', lines } : { msg: `Deleted ${plural(n, 'project')} forever`, kind: 'ok' });
    });
  }
  async function askEmpty() {
    if (!trashList.length || S.busy) return;
    if (!(await ask({ title: 'Empty the trash?', text: `${plural(trashList.length, 'project')} will be deleted forever. This cannot be undone.`, names: trashList.map(tNameOf), ok: 'Empty trash' }))) return;
    await guard(async () => {
      try { await plJson('POST', '/api/projects/trash/empty'); trashList = await trashFetch().catch(() => []); S.sel = new Set(); for (const c of lcs) c.render(); say({ msg: 'Trash emptied', kind: 'ok' }); }
      catch (e) { say({ msg: e.message || 'Could not empty the trash', kind: 'error' }); }
    });
  }
  function rename(id) {
    const i = S.pos.get(id), p = projOf(id); if (i == null || !p) return;
    reveal(i); const nm = nodes.get(id)?.querySelector('.pr-nm'); if (!nm) return;
    const inp = mk('input', 'pr-rin'), old = p.name;
    inp.value = old; inp.setAttribute('aria-label', 'Project name'); nm.replaceWith(inp); S.edit = true; inp.focus(); inp.select();
    inlineInput(inp, async (name) => {
      if (name === old) return;
      const j = await call('rename', id, { name }), m = j?.project ?? j;
      p.name = typeof m?.name === 'string' && m.name ? m.name : name;
    }, () => { S.edit = false; render(); syncChip(); scroll.focus({ preventScroll: true }); });
  }

  // ---- menus ----
  function colorMenu(from, kb) {
    const r = from.getBoundingClientRect(), ids = selIds();
    menuShow(r.left, r.bottom + 4, [...COLORS.map((c) => ({ l: cap(c), dot: `var(--pc-${c})`, run: () => doColor(ids, c) })), { sep: 1 }, { l: 'No color', run: () => doColor(ids, null) }], from, kb);
  }
  function ctxItems(ids) { // one project: everything the old card menu had | several: the bulk actions
    const list = state.list;
    if (ids.length === 1) {
      const id = ids[0], p = projOf(id), pin = pinned.has(id);
      if (!p) return [];
      const items = [{ l: 'Open', run: () => doOpen([id]) }, { l: 'Rename', run: () => rename(id) }, { l: 'Duplicate', run: () => doDup([id]) }, { l: pin ? 'Unpin' : 'Pin to top', run: () => doPin([id], !pin) },
        { l: 'Color', sub: true, dot: colorOf(p), cur: colorName(p), pick: (c) => doColor([id], c) }, { sep: 1 }];
      if (pwHas('reveal_project')) items.push({ l: 'Reveal Folder', run: () => revealFolder(id) });
      items.push({ l: 'Export as ZIP', run: () => doExport([id]) });
      if (pwHas('get_project_path') || typeof p?.path === 'string') items.push({ l: 'Copy Path', run: () => copyPath(id) });
      items.push({ sep: 1 }, { l: 'Delete…', bad: 1, off: list.length < 2, run: () => askDelete([id]) });
      return items;
    }
    const all = ids.every((id) => pinned.has(id));
    return [{ l: `Open ${ids.length}`, run: () => doOpen(ids) }, { l: 'Duplicate', run: () => doDup(ids) }, { l: all ? 'Unpin' : 'Pin', run: () => doPin(ids, !all) },
      { l: 'Color', sub: true, dot: '', cur: '', pick: (c) => doColor(ids, c) }, { sep: 1 }, { l: 'Export ZIP', run: () => doExport(ids) }, { sep: 1 }, { l: `Delete ${ids.length}…`, bad: 1, off: ids.length >= list.length, run: () => askDelete(ids) }];
  }
  const trashItems = (ids) => [{ l: ids.length > 1 ? `Restore ${ids.length}` : 'Restore', run: () => restore(ids) }, { sep: 1 }, { l: 'Delete forever…', bad: 1, run: () => askPurge(ids) }];
  function sortMenu() {
    const r = sortB.getBoundingClientRect();
    menuShow(r.left, r.bottom + 4, SORTS.map(([k, l]) => ({ l, k: prefs.sort === k ? '✓' : '', run: () => { prefs.sort = k; prefs.dir = k === 'name' ? 'asc' : 'desc'; saveSort(); scroll.scrollTop = 0; render(); } })), sortB, false);
  }
  const saveSort = () => lsSet(LS_SORT, `${prefs.sort}:${prefs.dir}`);

  // ---- events ----
  q.oninput = () => { S.q = q.value; scroll.scrollTop = 0; render(); };
  q.addEventListener('keydown', (e) => {
    if (e.isComposing) return;
    if (e.key === 'ArrowDown' && S.items.length) { e.preventDefault(); scroll.focus(); setCur(S.cur || S.items[0].id, true); scroll.setAttribute('data-kb', ''); }
    else if (e.key === 'Enter' && S.items.length && S.filter !== 'trash') { e.preventDefault(); doOpen([S.cur && S.pos.has(S.cur) ? S.cur : S.items[0].id]); }
  });
  sortB.onclick = sortMenu;
  dirB.onclick = () => { prefs.dir = prefs.dir === 'asc' ? 'desc' : 'asc'; saveSort(); render(); };
  for (const [b, v] of [[vList, 'list'], [vGrid, 'grid']]) b.onclick = () => { if (prefs.view === v) return; prefs.view = v; lsSet(LS_VIEW, v); scroll.scrollTop = 0; render(); };
  imp.onclick = () => h.trigger(); add.onclick = () => want(newProject); emptyB.onclick = askEmpty;
  scroll.addEventListener('scroll', () => { if (!scroll._f) scroll._f = requestAnimationFrame(() => { scroll._f = 0; paintRows(); }); }, { passive: true });
  scroll.addEventListener('pointerdown', () => scroll.removeAttribute('data-kb'));
  scroll.addEventListener('focus', () => { if (!S.cur && S.items.length) setCur(S.items[0].id); });
  scroll.addEventListener('click', (ev) => {
    const row = ev.target.closest('.pr'); if (!row || ev.target.closest('.pr-rin')) return;
    const id = row.dataset.id;
    if (ev.target.closest('.pr-rs')) { restore([id]); return; }
    if (ev.target.closest('.pr-pg')) { askPurge([id]); return; }
    scroll.focus({ preventScroll: true });
    if (ev.target.closest('.pr-ck')) { if (ev.shiftKey) range(id); else toggle(id); }
    else if (ev.shiftKey) range(id); else if (ev.ctrlKey || ev.metaKey) toggle(id); else pick(id); // a plain click selects, it never opens
    setCur(id);
  });
  scroll.addEventListener('dblclick', (ev) => { const row = ev.target.closest('.pr'); if (row && !ev.target.closest('.pr-rin, .pr-ck, .pr-x') && S.filter !== 'trash') doOpen([row.dataset.id]); });
  scroll.addEventListener('contextmenu', (ev) => {
    if (ev.target.closest('input')) return; // the rename field keeps the native cut / copy / paste menu
    ev.preventDefault();
    const kb = ev.button !== 2; let id = ev.target.closest('.pr')?.dataset.id;
    if (!id) { if (!kb) return; id = S.cur; if (!id) return; }
    if (!S.sel.has(id)) pick(id);
    setCur(id);
    const ids = selIds(), r = (nodes.get(id) || scroll).getBoundingClientRect();
    menuShow(kb ? r.left + 16 : ev.clientX, kb ? r.bottom - 8 : ev.clientY, S.filter === 'trash' ? trashItems(ids) : ctxItems(ids), scroll, kb); // a row inside the selection acts on the whole selection
  });
  scroll.addEventListener('keydown', (ev) => {
    if (S.edit || S.asking || ev.target !== scroll || ev.isComposing || ev.altKey) return;
    const n = S.items.length, i = S.pos.get(S.cur) ?? -1, k = ev.key, page = Math.max(1, Math.floor(scroll.clientHeight / S.rowH)) * S.cols;
    const go = { ArrowDown: S.cols, ArrowUp: -S.cols, ArrowRight: S.cols > 1 ? 1 : 0, ArrowLeft: S.cols > 1 ? -1 : 0, PageDown: page, PageUp: -page }[k];
    if (go !== undefined || k === 'Home' || k === 'End') {
      ev.preventDefault(); if (!n || go === 0) return;
      const j = k === 'Home' ? 0 : k === 'End' ? n - 1 : Math.max(0, Math.min(n - 1, (i < 0 ? (go > 0 ? -1 : n) : i) + go));
      scroll.setAttribute('data-kb', ''); if (ev.shiftKey) { if (!S.anchor) S.anchor = S.items[Math.max(i, 0)].id; range(S.items[j].id); } setCur(S.items[j].id, true); return;
    }
    if (k === ' ' && S.cur) { ev.preventDefault(); toggle(S.cur); }
    else if (k === 'Enter' && n && S.filter !== 'trash') { ev.preventDefault(); const ids = S.sel.size > 1 && S.sel.has(S.cur) ? selIds() : [S.cur || S.items[0].id]; doOpen(ids); }
    else if (k === 'F2' && S.cur && S.filter !== 'trash') { ev.preventDefault(); rename(S.cur); }
  });
  root.addEventListener('keydown', (ev) => { // Ctrl+F search | Esc clears the selection, then the search | Ctrl+A select all visible | Delete deletes the selection (confirm)
    if (S.asking || ev.isComposing) return;
    const mod = ev.ctrlKey || ev.metaKey, k = ev.key, inInput = ev.target instanceof HTMLInputElement;
    if (mod && !ev.shiftKey && !ev.altKey && k.toLowerCase() === 'f') { ev.preventDefault(); ev.stopPropagation(); q.focus(); q.select(); return; }
    if (ev.target.closest?.('.pr-rin')) return;
    if (k === 'Escape') {
      if (S.sel.size) { ev.preventDefault(); ev.stopPropagation(); clearSel(); }
      else if (ev.target === q && q.value) { ev.preventDefault(); ev.stopPropagation(); S.q = q.value = ''; render(); }
      return;
    }
    if (inInput) return;
    if (mod && !ev.shiftKey && !ev.altKey && k.toLowerCase() === 'a') { ev.preventDefault(); S.sel = new Set(S.items.map((e) => e.id)); S.anchor = S.items[0]?.id || ''; syncSel(); }
    else if (k === 'Delete' && !mod) { const ids = S.sel.size ? selIds() : S.cur ? [S.cur] : []; if (ids.length) { ev.preventDefault(); if (S.filter === 'trash') askPurge(ids); else askDelete(ids); } }
  });
  const ro = new ResizeObserver(() => { if (ro._f) return; ro._f = requestAnimationFrame(() => { ro._f = 0; if (root.isConnected && root.getClientRects().length && Math.abs(scroll.clientWidth - 2 * PAD - (S.cellW * S.cols + (S.cols - 1) * (prefs.view === 'grid' ? GAP : 0))) > 1) layout(); else if (S.dirty) render(); }); });
  ro.observe(scroll);
  const api2 = {
    el: root, h, render, destroy: () => { lcs.delete(api2); ro.disconnect(); },
    light: () => { for (const [id, el] of nodes) rowState(el, id); },
    focusSearch: () => { q.focus(); q.select(); }, busy: () => S.busy || S.asking || S.sel.size > 0,
    reset: () => { S.q = q.value = ''; S.filter = 'all'; S.sel = new Set(); S.anchor = S.cur = ''; S.edit = false; scroll.scrollTop = 0; S.lload = !state.list.length; render(); loadTrash(); reloadList().catch(() => {}).finally(() => { S.lload = false; render(); }); },
  };
  lcs.add(api2);
  return api2;
}

function lcBuild() {
  const el = lcEl = mk('section', ''), wrap = mk('div', 'lc-wrap'), head = mk('div', 'lc-head');
  el.id = 'launcher'; el.hidden = true; el.setAttribute('role', 'region'); el.setAttribute('aria-label', 'Projects');
  head.append(mk('h1', '', 'Projects'), mk('p', 'lc-sub', 'Choose a project to open its workspace. One project is open at a time. Select several for bulk actions.'));
  lcComp = createLauncher({ mode: 'page', enter: lcEnter });
  wrap.append(head, lcComp.el); el.append(wrap); app.append(el);
  el.addEventListener('keydown', (e) => { if (e.key === 'Escape' && lcEntered && !importing && !e.target.closest?.('.pr-rin')) { e.preventDefault(); e.stopPropagation(); hideLauncher(); chipEl?.focus(); } }); // the component stops Esc while it clears a selection / search
  chipEl.addEventListener('click', () => { if (lcOpen && lcEntered) hideLauncher(); else showLauncher(); });
}

export async function initProjectBar() { // call once, after loadProjects(). Never throws.
  try {
    initWindowControls(); // independent of projects: also runs on a legacy server
    bar = document.getElementById('top'); app = document.getElementById('app'); errBox = document.getElementById('pb-err');
    if (!bar || !app || inited) return;
    if (!state.list.length) { for (const id of ['pb-cur', 'wl-open', 'wl-import']) { const e = document.getElementById(id); if (e) e.hidden = true; } return; } // legacy server without projects: no project buttons
    inited = true;
    const wo = document.getElementById('wl-open'), wi = document.getElementById('wl-import'); // welcome screen buttons (New File is wired in welcome.js)
    if (wo) wo.onclick = () => openProjectDialog();
    if (wi) wi.onclick = () => openProjectDialog({ importNow: true });
    let saved = null;
    try { const r = await api('/api/projects/state'); if (r.ok) saved = await r.json(); } catch { /* fall back to the active project only */ }
    const ids = new Set(state.list.map((p) => p?.id));
    open = [...new Set((Array.isArray(saved?.open) ? saved.open : []).filter((id) => ids.has(id)))];
    if (ids.has(state.active) && !open.includes(state.active)) open.push(state.active);
    if (!open.length) open.push(state.list[0].id);
    const pin = new Set(Array.isArray(saved?.pinned) ? saved.pinned : []);
    pinned = new Set(open.filter((id) => pin.has(id))); normalize(); // pinned first
    closed = (Array.isArray(saved?.closed_stack) ? saved.closed_stack : []).filter((id, i, a) => typeof id === 'string' && ids.has(id) && !open.includes(id) && a.indexOf(id) === i).slice(-MAX_CLOSED);
    if (!ids.has(state.active)) setActive(open[0]); // e.g. the remembered "default" no longer exists
    mru = [state.active];

    addEventListener('qubit:project', (e) => {
      const id = e.detail?.id;
      if (!id) return;
      if (!open.includes(id)) open.push(id);
      mru = [id, ...mru.filter((x) => x !== id)];
      if (lcOpen && lcWant) hideLauncher(); // a project was created / imported / duplicated from the launcher: enter it
      paint(); persist();
    });
    addEventListener('keydown', (e) => { // Ctrl+Alt+T / Ctrl+Alt+W: capture phase (Monaco must not swallow them); not used by app.js (its Alt shortcuts require no Ctrl)
      if (!e.ctrlKey || !e.altKey || e.shiftKey || e.metaKey || e.isComposing || e.getModifierState?.('AltGraph') || document.querySelector('dialog[open]')) return;
      const k = e.key.toLowerCase(), go = e.code === 'KeyT' || k === 't' ? newProject : e.code === 'KeyW' || k === 'w' ? () => closeTab() : null;
      if (go) { e.preventDefault(); e.stopPropagation(); go(); }
    }, true);
    bar.addEventListener('contextmenu', (e) => { // empty title bar: New Project / Reopen closed project (a launcher card has its own menu)
      if (e.target.closest('input') || !e.target.closest('.tb-drag, .brand')) return;
      e.preventDefault();
      const kb = e.button !== 2, r = e.target.getBoundingClientRect(); // keyboard (ContextMenu key / Shift+F10; Chromium sends button -1): anchor to the element and focus the first item
      menuShow(kb ? r.left : e.clientX, kb ? r.bottom : e.clientY, barItems(), null, kb);
    });
    addEventListener('keydown', shortcuts, true);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) pollRuns(); });
    setInterval(pollRuns, POLL_MS);

    chipEl = document.getElementById('pb-cur'); lcBuild(); showLauncher(); paint(); pollRuns(); // Step 1.4f: every start begins on the project launcher
    if (JSON.stringify([saved?.open, saved?.active ?? null, saved?.pinned, saved?.closed_stack]) !== JSON.stringify([open, state.active || null, open.filter((id) => pinned.has(id)), closed])) persist(); // normalise what the server remembers
  } catch (e) { console.warn('Qubit: project bar failed to start:', e); }
}
