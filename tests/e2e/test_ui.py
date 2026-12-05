"""Browser E2E (P9a): the real UI in headless chromium against a real server. Run: uv run pytest -m e2e. Screenshots: tests/e2e/shots/.
Every test fails with one clear message; unexpected console/network problems fail the test at teardown (see conftest `ui`)."""
import re
import shutil
import sys

import pytest

try:
    from playwright.sync_api import expect
except ImportError:  # default `pytest` without the e2e group: tests are skipped, the import must not break collection
    expect = None

pytestmark = pytest.mark.e2e
TOKENS = {"dark": {"--accent": "#00c2ff", "--bg": "#131b2e", "--panel": "#0a0f1c", "--loss": "#ff3b4e", "--amber": "#ffb020"},
          "light": {"--accent": "#0077a8", "--bg": "#ffffff", "--panel": "#f5f7fb", "--amber": "#9a6200"}}
UNRESOLVED = re.compile(r'"#?@(gain|loss|accent|amber|violet|dim|text|grid|bg)(/\d+)?"')
CONTRAST = """(sel) => { const el = document.querySelector(sel); if (!el) return null;
  const rgb = (s) => (s.startsWith('rgb') ? s.match(/[\\d.]+/g).map(Number) : null);
  const L = ([r, g, b]) => { const f = (c) => { c /= 255; return c <= .03928 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4; }; return .2126 * f(r) + .7152 * f(g) + .0722 * f(b); };
  let bg = null, n = el; while (n) { const a = rgb(getComputedStyle(n).backgroundColor); if (a && (a.length < 4 || a[3] > .5)) { bg = a; break; } n = n.parentElement; }
  const fg = rgb(getComputedStyle(el).color); if (!fg || !bg) return null;
  const [a, b] = [L(fg), L(bg)].sort((x, y) => y - x); return (a + .05) / (b + .05); }"""


def token(page, name):
    return page.evaluate("(n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim().toLowerCase()", name)


def console_text(page):
    return page.locator("#p-console .xterm-rows").inner_text()


def set_code(page, text, line=None):
    page.evaluate("([t, l]) => { const e = monaco.editor.getEditors()[0]; e.setValue(t); e.focus(); if (l) e.setPosition({ lineNumber: l, column: 1 }); }", [text, line])


def test_01_boot(ui):
    p = ui.page
    assert p.title() == "Qubit", "page title"
    for k, v in TOKENS["dark"].items():
        assert token(p, k) == v, f"brand token {k} should be {v} in dark mode, got {token(p, k)!r}"
    expect(p.locator("html")).to_have_attribute("data-theme", "dark")
    expect(p.locator(".brand.wm b")).to_have_text("Q")
    expect(p.locator("#run")).to_be_enabled()
    expect(p.locator("#stop")).to_be_disabled()
    assert p.evaluate("!!window.monaco && monaco.editor.getEditors !== undefined"), "Monaco did not initialise"
    expect(p.locator("#tree .row").first).to_be_visible()
    ui.shot("boot")


def test_02_hello_run_and_stop(ui):
    p = ui.page
    ui.put("_e2e_hello.py", 'import qb\nprint("Hello from Qubit")\nprint("\\033[32mgreen\\033[0m unicode: \u2713 \u03bb")\nprint("qb version:", qb.__version__)\n')
    ui.open("_e2e_hello.py")
    ui.run()
    ui.finished()
    expect(p.locator("#runtxt")).to_contain_text(re.compile("finished", re.I))
    expect(p.locator("#p-console .xterm-rows")).to_contain_text("Hello from Qubit")
    assert "\u2713 \u03bb" in console_text(p) and "[32m" not in console_text(p), "ANSI must be rendered, unicode kept"
    ui.shot("hello-finished")
    ui.open("examples/hello.py")  # long loop: Stop must kill it
    ui.run()
    expect(p.locator("#p-console .xterm-rows")).to_contain_text("tick 2/")
    p.click("#stop")
    p.wait_for_function("document.querySelector('#runinfo').dataset.s === 'stopped'")
    ui.shot("hello-stopped")


def test_03_results_demo_cards(ui):
    p = ui.page
    ui.open("examples/results_demo.py")
    ui.run()
    ui.finished(90_000)
    kinds = {"text": 1, "metrics": 2, "table": 1, "plot": 5, "html": 1}  # About | Key metrics + Steps | 100k trades | 5 plots | HTML item
    got = {k: p.locator(f"#results-body .card.k-{k}").count() for k in kinds}
    assert got == kinds, f"card counts per kind: expected {kinds}, got {got}"
    assert ui.cards.count() == 10, f"expected 10 cards, got {ui.cards.count()}"
    tabs = set(p.locator(".rtabs .rtab").all_inner_texts())
    assert {"Summary", "Distribution", "Trades", "Live"} <= tabs, f"tab bar: {tabs}"
    expect(p.locator(".rtabs")).to_be_visible()
    expect(p.locator(".k-plot .js-plotly-plot svg.main-svg").first).to_be_visible()
    sb = p.locator(".k-html iframe").get_attribute("sandbox")
    assert sb == "allow-scripts", f"html iframe sandbox must be exactly 'allow-scripts', got {sb!r}"
    ui.shot("results-summary")
    p.locator(".rtabs .rtab", has_text="Trades").click()
    rows = p.locator(".k-table .tr")
    expect(rows.first).to_be_visible()
    assert 5 < rows.count() < 200, f"table must be virtual (100k rows), DOM rows = {rows.count()}"
    first = p.locator(".k-table .tr").first.locator(".td").first
    before = first.inner_text()
    p.locator(".k-table .th .tl").first.click()  # sort by id ascending (initial sort is -pnl)
    expect(p.locator(".k-table .th").first).to_have_attribute("aria-sort", "ascending")
    expect(first).to_have_text("0")
    assert before != "0", "sort click did not change the first row"
    ui.shot("results-table-sorted")


def _scan(p, card):  # plotly / echarts state of one card -> (kind-specific ready, unresolved token strings)
    return card.evaluate("""(el) => {
      const g = el.querySelector('.js-plotly-plot'), e = el.querySelector('.rplot,.cb'); let dump = '', ready = false;
      if (g) { dump = JSON.stringify([g.data, g.layout]); ready = !!g._fullLayout; }
      else if (window.echarts && e) { const i = echarts.getInstanceByDom(e) || echarts.getInstanceByDom(e.firstElementChild || e); if (i) { dump = JSON.stringify(i.getOption()); ready = true; } }
      const dom = [...el.querySelectorAll('[style],[fill],[stroke]')].map((n) => n.getAttribute('style') + n.getAttribute('fill') + n.getAttribute('stroke')).join(' ');
      return { ready, dump: dump + dom, canvas: !!el.querySelector('canvas'), svg: !!el.querySelector('svg'), err: !!el.querySelector('.rerr') || el.classList.contains('err') }; }""")


@pytest.mark.parametrize("script", ["examples/chart_gallery_b.py", "examples/chart_gallery_c.py", "examples/chart_gallery_d.py"])
def test_04_chart_galleries(ui, script):
    p = ui.page
    ui.open(script)
    ui.run()
    ui.finished(180_000)
    tabs = p.locator(".rtabs .rtab")
    bad, total = [], 0
    for t in range(tabs.count()):
        tabs.nth(t).click()
        cards = p.locator("#results-body .card:not([hidden])")
        for i in range(cards.count()):
            c = cards.nth(i)
            c.scroll_into_view_if_needed()  # plots draw lazily (IntersectionObserver)
            kind = re.search(r"k-(\w+)", c.get_attribute("class")).group(1)
            if kind not in ("plot", "echarts", "d3"):
                continue
            total += 1
            label = c.get_attribute("aria-label") or f"card {i}"
            try:
                p.wait_for_function("(el) => !!el.querySelector('.js-plotly-plot, canvas, svg.main-svg, .rplot svg :is(path,circle,text,rect,line), .rerr')", arg=c.element_handle(), timeout=15_000)
            except Exception:
                bad.append(f"{label}: never rendered")
                continue
            s = _scan(p, c)
            if s["err"]:
                bad.append(f"{label}: error card")
            if kind in ("echarts", "d3") and not (s["canvas"] or s["svg"]):
                bad.append(f"{label}: echarts has no canvas/svg")
            if UNRESOLVED.search(s["dump"]):
                bad.append(f"{label}: unresolved colour token {UNRESOLVED.search(s['dump']).group(0)}")
    assert total >= 2 and not bad, f"{script}: {total} chart cards checked, problems:\n  " + "\n  ".join(bad)
    ui.shot("gallery-" + script.split("_")[-1][:-3])


def test_05_theme_toggle_contrast(ui):
    p = ui.page
    ui.open("examples/results_demo.py")
    ui.run()
    ui.finished(90_000)
    sels = ["#tree .row", "#explorer .bar > span", "#status span", "#btabs .btab.on", "#runtxt"]
    for mode in ("dark", "light"):
        if mode == "light":
            p.click("#theme")
        expect(p.locator("html")).to_have_attribute("data-theme", mode)
        for k, v in TOKENS[mode].items():
            assert token(p, k) == v, f"{mode}: token {k} should be {v}, got {token(p, k)!r}"
        p.wait_for_function("() => document.querySelector('.k-plot .js-plotly-plot svg.main-svg')")
        bg = p.evaluate("getComputedStyle(document.querySelector('.k-plot .cb')).backgroundColor")
        lum = sum(w * float(x) for w, x in zip((.2126, .7152, .0722), re.findall(r"[\d.]+", bg)[:3]))
        assert lum < 60, f"{mode}: chart panel must stay dark in both modes (brand rule), background {bg}"
        for s in sels:
            r = p.evaluate(CONTRAST, s)
            assert r is None or r >= 3, f"{mode}: low contrast {r:.2f} on {s}"
        ui.shot("theme-" + mode)


TABLE = "import qb\nqb.table({'g': ['a', 'b', 'a', 'c'] * 50, 'v': [float(i) for i in range(200)]}, title='T', tab='Data')\nqb.chart('histogram', {'v': [float(i % 17) for i in range(300)]}, x='v', title='H', tab='Data', id='hist')\n"


def test_06_chart_dialog_and_edit(ui):
    p = ui.page
    ui.put("_e2e_chart.py", TABLE)
    ui.open("_e2e_chart.py")
    ui.run()
    ui.finished()
    n = ui.cards.count()
    assert n == 2, f"expected table + chart, got {n} cards"
    p.locator(".k-table [aria-label='Plot from table']").click()  # table -> chart dialog
    dlg = p.locator("dialog.cdlg[open]")
    expect(dlg).to_be_visible()
    dlg.locator(".cd-it", has_text="histogram").first.click()
    expect(dlg.locator(".cd-pv .js-plotly-plot")).to_be_visible()
    dlg.get_by_role("button", name="Add as card").click()
    expect(dlg).to_have_count(0)
    assert ui.cards.count() == n + 1, "Add as card must append a local chart card"
    ui.shot("chart-dialog-added")
    p.locator(".card.k-plot [aria-label='Edit chart']").first.click()  # Edit chart on the script's qb.chart
    dlg = p.locator("dialog.cdlg[open]")
    expect(dlg.locator("header b")).to_have_text("Edit chart")
    dlg.locator(".cd-it", has_text="ecdf").first.click()
    expect(dlg.locator(".cd-pv .js-plotly-plot")).to_be_visible()
    dlg.get_by_role("button", name="Apply").click()
    expect(p.locator("#toasts")).to_contain_text("Chart updated")
    assert ui.cards.count() == n + 1, "Edit chart must replace the card in place, not add one"
    ui.shot("chart-edited")


def test_07_editor_tooling(ui):
    p = ui.page
    ui.put("_e2e_edit.py", "x = 1\n")
    ui.open("_e2e_edit.py")
    set_code(p, "print(nope)\n")  # lint: undefined name F821
    expect(p.locator("[data-p=problems] .badge")).to_have_text("1", timeout=15_000)
    set_code(p, "import qb\nqb.loa", 2)  # completion: the prefix narrows the list (Monaco renders only ~12 rows); Jedi may need its warm-up, so retry the trigger
    for _ in range(4):
        p.evaluate("() => { const e = monaco.editor.getEditors()[0]; e.setPosition({ lineNumber: 2, column: 7 }); e.trigger('e2e', 'editor.action.triggerSuggest', {}); }")
        try:
            expect(p.locator(".suggest-widget.visible")).to_contain_text("load", timeout=8_000)
            break
        except AssertionError:
            continue
    else:
        pytest.fail("completion popup for `qb.` never offered `load` (Jedi/lang API)")
    ui.shot("editor-completion")
    p.keyboard.press("Escape")
    set_code(p, "x=[1,2]\n")  # format (Ruff)
    p.evaluate("() => monaco.editor.getEditors()[0].getAction('editor.action.formatDocument').run()")
    p.wait_for_function("() => monaco.editor.getEditors()[0].getValue() === 'x = [1, 2]\\n'", timeout=15_000)


def test_08_session_cells(ui):
    p = ui.page
    ui.put("_e2e_cells.py", "# %%\nanswer = 41\n# %%\nprint('value', answer + 1)\n")
    ui.open("_e2e_cells.py")
    set_code(p, "# %%\nanswer = 41\n# %%\nprint('value', answer + 1)\n", 2)
    p.keyboard.press("Shift+Enter")  # cell 1, cursor advances to cell 2
    expect(p.locator(".card[aria-label='Variables']")).to_contain_text("answer", timeout=60_000)
    p.keyboard.press("Shift+Enter")
    expect(p.locator("#p-console .xterm-rows")).to_contain_text("value 42", timeout=30_000)
    ui.shot("session-variables")
    p.click("#st-sess")
    p.locator("#ctx [role=menuitem]", has_text="Restart").click()
    p.wait_for_function("() => !document.querySelector('#st-sess').textContent.includes('busy')")
    p.evaluate("() => { const e = monaco.editor.getEditors()[0]; e.focus(); e.setPosition({ lineNumber: 4, column: 1 }); }")
    p.keyboard.press("Shift+Enter")  # `answer` must be gone after the restart
    expect(p.locator("#p-console .xterm-rows")).to_contain_text("NameError", timeout=60_000)


def test_09_terminal(ui):
    if sys.platform == "win32" and not shutil.which("git"):
        pytest.skip("Windows without Git Bash: the Terminal tab needs Git Bash (or PowerShell); skipped by design")
    p = ui.page
    p.click("[data-p=terminal]")
    term = p.locator("#p-terminal .xterm")
    expect(term).to_be_visible()
    term.click()
    p.keyboard.type("echo qubit-e2e", delay=20)
    p.keyboard.press("Enter")
    try:
        p.wait_for_function("() => (document.querySelector('#p-terminal .xterm-rows').innerText.match(/qubit-e2e/g) || []).length >= 2", timeout=30_000)  # typed line + its output
    except Exception:
        shown = p.evaluate("() => (document.querySelector('#p-terminal .xterm-rows') || {}).innerText || ''")
        pytest.fail(f"terminal never echoed `qubit-e2e` twice (typed line + output). xterm shows: {shown[:400]!r}; server log tail: {''.join(ui.server.log[-8:])[-600:]!r}")
    ui.shot("terminal")


def test_10_popout(ui):
    p = ui.page
    ui.put("_e2e_pop.py", "import qb\nqb.text('popout-card-ok', title='Pop card')\n")
    ui.open("_e2e_pop.py")
    ui.run()
    ui.finished()
    with p.expect_popup() as info:
        p.click("#popout")
    pop = info.value
    expect(pop.locator(".card", has_text="popout-card-ok")).to_be_visible(timeout=20_000)
    expect(p.locator("#app")).to_have_attribute("data-off", re.compile("results"))  # main Output collapses while the pop-out lives
    ui.shot("popout-main")
    pop.close()


SWEEP = """import numpy as np, qb
from qb.verify import synthetic

@qb.kernel
def k(o, h, l, c, v, ts, n):
    m = qb.nb.sma(c, n)
    return np.where(c > m, 1.0, 0.0)

sw = qb.sweep(k, synthetic(1500, seed=2), grid={'n': range(5, 45)}, name='e2e')
sw.show()
"""


def test_11_sweep_views(ui):
    p = ui.page
    ui.put("_e2e_sweep.py", SWEEP)
    ui.open("_e2e_sweep.py")
    ui.run()
    ui.finished(150_000)  # QB_NOJIT=1 (conftest): plain Python, no numba compile, so no retry is needed
    tabs = set(p.locator(".rtabs .rtab").all_inner_texts())
    assert {"Overview", "Top"} <= tabs, f"sweep view tabs: {tabs}"
    assert ui.cards.count() >= 4, f"sweep cards: {ui.cards.count()}"
    p.locator(".rtabs .rtab", has_text="Top").click()
    expect(p.locator(".card.k-table:not([hidden])").first).to_be_visible()
    ui.shot("sweep-top")


STUDIO = """import qb
qb.plot({"data": [{"type": "scatter", "mode": "lines", "x": list(range(40)), "y": [i * i % 17 for i in range(40)]}], "layout": {}},
        title="Alpha plot", tab="Studio", id="a", studio=dict(title="Alpha title", subtitle="40 bars", note="synthetic"))
qb.metrics({"sharpe": 1.5, "trades": 40}, title="Beta metrics", tab="Studio", id="b", studio=dict(title="Beta title"))
"""


def test_12_studio(ui):
    """P8a: open from the header button, edit + persist the title, arrow navigation, Esc, export 4K PNG size, metrics export message."""
    p = ui.page
    ui.put("_e2e_studio.py", STUDIO)
    ui.open("_e2e_studio.py")
    ui.run()
    ui.finished()
    p.click("#studio")
    dlg = p.locator("dialog.stu")
    expect(dlg).to_be_visible()
    expect(dlg.locator(".stu-t")).to_have_text("Alpha title")
    expect(dlg.locator(".stu-s")).to_have_text("40 bars")
    ui.shot("studio-alpha")
    dlg.locator(".stu-t").click()
    p.keyboard.press("End")
    p.keyboard.type(" v2")
    p.keyboard.press("Escape")  # leaves the field only
    expect(dlg).to_be_visible()
    with p.expect_download(timeout=60_000) as dl:
        dlg.get_by_label("Export image").select_option("4k")
    path = dl.value.path()
    head = open(path, "rb").read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n" and int.from_bytes(head[16:20], "big") == 3840 and int.from_bytes(head[20:24], "big") == 2160
    dlg.get_by_label("Aspect ratio").select_option("9:16")
    with p.expect_download(timeout=60_000) as dl:
        dlg.get_by_label("Export image").select_option("png")
    head = open(dl.value.path(), "rb").read(24)
    assert (int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")) == (1080, 1920)
    dlg.focus()
    p.keyboard.press("ArrowRight")
    expect(dlg.locator(".stu-t")).to_have_text("Beta title")
    dlg.get_by_label("Export image").select_option("svg")
    expect(dlg.locator(".toast").last).to_contain_text("record the screen")  # tables and metrics: clear message, no file
    dlg.focus()
    p.keyboard.press("ArrowLeft")
    expect(dlg.locator(".stu-t")).to_have_text("Alpha title v2")
    p.keyboard.press("Escape")
    expect(dlg).to_have_count(0)
    p.keyboard.press("Alt+Shift+S")  # shortcut reopens it on the current tab's first card; the edited title persisted
    expect(p.locator("dialog.stu .stu-t")).to_have_text("Alpha title v2")
    p.keyboard.press("Escape")
