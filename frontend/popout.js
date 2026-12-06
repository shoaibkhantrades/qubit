// Pop-out Output window: the same mount() as the main panel. The session token is NEVER in the URL: the opener hands it over by
// postMessage (same origin, source === opener). Live results/theme arrive over a same-origin BroadcastChannel from the main window.
import { $, C, ic, toast, ask, menu } from '/static/ui.js';
import { mount } from '/static/results.js';
for (const e of document.querySelectorAll('i[data-i]')) e.replaceWith(ic(e.dataset.i, e.className));
const bc = new BroadcastChannel('qubit-results'), root = document.documentElement; let results = null;
$('#dock').onclick = () => window.close();
addEventListener('message', (e) => {
  if (results || e.origin !== location.origin || e.source !== opener || e.data?.type !== 'qubit-popout-init' || typeof e.data.token !== 'string') return;
  results = mount($('#results-body'), { token: e.data.token, C, ic, menu, toast, ask, runsel: $('#runsel'), colsBtn: $('#cols'), moreBtn: $('#rmore') });
  (e.data.live ? results.follow(e.data.live.run, e.data.live.path) : results.restore()).catch((x) => toast(x.message));
});
bc.onmessage = ({ data: m }) => {
  if (!results) return;
  if (m.t === 'started') results.runStarted(m.run, m.path); else if (m.t === 'result') results.add(m.item); else if (m.t === 'clear') results.clear();
  else if (m.t === 'exit') results.runEnded(); else if (m.t === 'theme') { root.dataset.theme = m.mode; results.theme(); } else if (m.t === 'bye') toast('Main window closed: live updates stopped', 'info');
};
if (opener) opener.postMessage({ type: 'qubit-popout-hello' }, location.origin);
setTimeout(() => { if (!results) $('#results-body').firstChild.firstChild.textContent = 'Not connected: open this window from the Qubit pop-out button'; }, 3000);
