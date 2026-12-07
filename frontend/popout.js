// Pop-out Output window: the same mount() as the main panel. The session token is NEVER in the URL: a browser pop-out gets it from the opener by
// postMessage (same origin, source === opener); an app (pywebview) pop-out has no opener and asks its own bridge (window.pywebview.api.get_token).
// ?project=<id> selects whose runs are shown. Live results/theme arrive over a same-origin BroadcastChannel from the main window.
import { $, C, ic, toast, ask, menu } from '/static/ui.js';
import { mount } from '/static/results.js';
import { setActive } from '/static/projects.js';
for (const e of document.querySelectorAll('i[data-i]')) e.replaceWith(ic(e.dataset.i, e.className));
const bc = new BroadcastChannel('qubit-results'), root = document.documentElement; let results = null, onInit = null;
const pid = new URLSearchParams(location.search).get('project'); if (pid) setActive(pid); // before mount(): every request names this project
const pw = () => window.pywebview?.api;
$('#dock').onclick = () => { if (typeof pw()?.close === 'function') pw().close(); else window.close(); }; // window.close() does nothing in an app window
const start = (token, live) => {
  if (results) return;
  results = mount($('#results-body'), { token, C, ic, menu, toast, ask, runsel: $('#runsel'), colsBtn: $('#cols'), moreBtn: $('#rmore') });
  (live ? results.follow(live.run, live.path) : results.restore()).catch((x) => toast(x.message));
};
addEventListener('message', (e) => {
  if (results || e.origin !== location.origin || e.source !== opener || e.data?.type !== 'qubit-popout-init' || typeof e.data.token !== 'string') return;
  start(e.data.token, e.data.live);
});
let bridging = false;
async function viaBridge() { // app window: token from the bridge, then ask the main window whether a run is live
  if (results || bridging || typeof pw()?.get_token !== 'function') return;
  bridging = true;
  try {
    const token = await pw().get_token();
    if (typeof token !== 'string' || !token) return;
    const live = await new Promise((res) => { const t = setTimeout(() => res(null), 500); onInit = (l) => { clearTimeout(t); res(l); }; bc.postMessage({ t: 'hello' }); });
    start(token, live);
  } catch (x) { toast(x.message || 'Could not connect to Qubit'); } finally { bridging = false; }
}
bc.onmessage = ({ data: m }) => {
  if (m.t === 'init') { onInit?.(m.live || null); onInit = null; return; }
  if (!results) return;
  if (m.t === 'started') results.runStarted(m.run, m.path); else if (m.t === 'result') results.add(m.item); else if (m.t === 'clear') results.clear();
  else if (m.t === 'exit') results.runEnded(); else if (m.t === 'theme') { root.dataset.theme = m.mode; results.theme(); } else if (m.t === 'bye') toast('Main window closed: live updates stopped', 'info');
};
if (opener) opener.postMessage({ type: 'qubit-popout-hello' }, location.origin);
else { if (pw()) viaBridge(); addEventListener('pywebviewready', viaBridge); }
setTimeout(() => { if (!results && !bridging) $('#results-body').firstChild.firstChild.textContent = 'Not connected: open this window from the Qubit pop-out button'; }, 3000);
