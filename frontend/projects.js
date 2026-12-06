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

export function api(url, opts = {}) { // fetch() + project header (+ session token unless the caller set one); returns the Response
  const headers = new Headers(opts.headers || {}), t = token();
  if (t && !headers.has('X-Qubit-Token')) headers.set('X-Qubit-Token', t);
  if (state.active && !isGlobal(url)) headers.set('X-Qubit-Project', state.active);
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
