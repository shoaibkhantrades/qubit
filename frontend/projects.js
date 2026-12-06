// Qubit frontend: project plumbing (Step 1.4a). Holds the active project id and attaches it to every scoped request.
// REST: api() adds the X-Qubit-Project header. WebSocket / <a href> / window.open / img+iframe src cannot send headers: use withProject(url).
// An empty id keeps the legacy (unscoped) behaviour. /api/projects*, /api/assets* and /api/health are global and never get the project.
export const state = { list: [], active: '' };
export const getActive = () => state.active;
export function setActive(pid) {
  pid = typeof pid === 'string' ? pid : '';
  if (pid === state.active) return;
  state.active = pid;
  window.dispatchEvent(new CustomEvent('qubit:project', { detail: { id: pid } }));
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

export function withProject(url) { // append ?project=<id> / &project=<id> (before any #fragment)
  const s = String(url);
  if (!state.active || isGlobal(s)) return url;
  const i = s.indexOf('#'), base = i < 0 ? s : s.slice(0, i), hash = i < 0 ? '' : s.slice(i);
  const sep = /[?&]$/.test(base) ? '' : base.includes('?') ? '&' : '?';
  return `${base}${sep}project=${encodeURIComponent(state.active)}${hash}`;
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

// ---- Project tab bar (Step 1.4b): open-project tabs, "+", All Projects menu, running dots. Only chrome: switching the content is Step 1.4c ----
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
let bar, strip, menu, menuBtn, errBox, inited = false;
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
  const b = bar.getBoundingClientRect(), a = anchor.getBoundingClientRect();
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
  paint();
  if (focusId) strip.querySelector('.pb-tab' + sel(focusId))?.focus();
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
  const j = await call('create', undefined, { name }), m = j?.project ?? j, before = new Set(state.list.map((p) => p?.id));
  let id = typeof m?.id === 'string' ? m.id : '';
  try { await reloadList(); } catch { if (id && !state.list.some((p) => p?.id === id)) state.list.push({ id, name: m.name || name }); }
  if (!id) id = state.list.find((p) => p?.id && !before.has(p.id))?.id || '';
  if (!id) throw new Error('The project was created, but its id could not be determined');
  return id;
}
function startNew() {
  toggleMenu(false);
  const cur = strip.querySelector('.new input');
  if (cur) { cur.focus(); return; }
  const ph = mk('div', 'pb-tab new'), inp = mk('input', 'rin');
  inp.placeholder = 'Project name'; inp.setAttribute('aria-label', 'New project name');
  ph.append(inp); strip.append(ph); ph.scrollIntoView?.({ inline: 'nearest' }); inp.focus();
  inlineInput(inp, async (name) => { activate(await createProject(name)); }, () => ph.remove());
}

async function deleteProject(id) { // existing delete route, then drop its tab (+ activate a neighbour if it was the active one)
  const i = open.indexOf(id), wasActive = id === state.active;
  await call('remove', id);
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
async function pollRuns() { // one GET per OPEN project (explicit project override), every POLL_MS, paused while the window is hidden
  if (document.hidden || polling || runsMissing || !open.length) return;
  polling = true;
  try {
    const ids = [...open];
    const res = await Promise.all(ids.map(async (id) => {
      try {
        const r = await api(RUNS_URL, {}, id), j = await r.json().catch(() => null);
        if (r.status === 405 || (r.status === 404 && (j == null || j.detail === 'Not Found'))) return 'missing';
        return r.ok && anyRunning(j);
      } catch { return false; }
    }));
    if (res.every((v) => v === 'missing')) { runsMissing = true; console.warn(`Qubit: ${RUNS_URL} does not exist on the server; running dots are disabled (see RUNS_URL in projects.js)`); }
    running = new Set(ids.filter((_, k) => res[k] === true));
    paint();
  } finally { polling = false; }
}

export async function initProjectBar() { // call once, after loadProjects(). Never throws.
  try {
    bar = document.getElementById('project-bar');
    if (!bar || inited) return;
    strip = document.getElementById('pb-tabs'); menu = document.getElementById('pb-menu'); menuBtn = document.getElementById('pb-all'); errBox = document.getElementById('pb-err');
    const add = document.getElementById('pb-add');
    if (!state.list.length) { bar.hidden = true; document.getElementById('app')?.style.setProperty('--pb-h', '0px'); return; } // legacy server without projects: no bar
    inited = true;
    let saved = null;
    try { const r = await api('/api/projects/state'); if (r.ok) saved = await r.json(); } catch { /* fall back to the active project only */ }
    const ids = new Set(state.list.map((p) => p?.id));
    open = [...new Set((Array.isArray(saved?.open) ? saved.open : []).filter((id) => ids.has(id)))];
    if (ids.has(state.active) && !open.includes(state.active)) open.push(state.active);
    if (!open.length) open.push(state.list[0].id);
    if (!ids.has(state.active)) setActive(open[0]); // e.g. the remembered "default" no longer exists

    strip.addEventListener('click', (e) => {
      const t = e.target.closest('.pb-tab:not(.new)');
      if (!t) return;
      if (e.target.closest('.x')) closeTab(t.dataset.id); else activate(t.dataset.id);
    });
    strip.addEventListener('dblclick', (e) => { const t = e.target.closest('.pb-tab:not(.new)'); if (t && !e.target.closest('.x')) startRename(t.dataset.id); });
    strip.addEventListener('keydown', (e) => {
      const t = e.target.closest?.('.pb-tab:not(.new)');
      if (!t || e.target !== t) return;
      const sib = { ArrowLeft: t.previousElementSibling, ArrowRight: t.nextElementSibling }[e.key];
      if (e.key === 'F2') { e.preventDefault(); startRename(t.dataset.id); }
      else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); activate(t.dataset.id); }
      else if (sib?.classList.contains('pb-tab')) { e.preventDefault(); sib.focus(); }
    });
    add.addEventListener('click', startNew);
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
      const k = e.key.toLowerCase(), go = e.code === 'KeyT' || k === 't' ? startNew : e.code === 'KeyW' || k === 'w' ? () => closeTab() : null;
      if (go) { e.preventDefault(); e.stopPropagation(); go(); }
    }, true);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) pollRuns(); });
    setInterval(pollRuns, POLL_MS);

    render(); reveal(state.active); pollRuns();
    if (JSON.stringify(saved?.open) !== JSON.stringify(open) || saved?.active !== state.active) persist(); // normalise what the server remembers
  } catch (e) { console.warn('Qubit: project bar failed to start:', e); }
}
