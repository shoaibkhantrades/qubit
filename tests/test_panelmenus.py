"""Q3 panel context menus: pure builders (traceback, noqa, fences, Markdown) under real Node when present; static wiring, security and asset-pin rules always."""
import json, re, shutil, subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FE = ROOT / "frontend"
JS = r"""
import { fence, stripAnsi, bufferText, lastTraceback, claudeRun, probLine, probClaude, addNoqa, mdTable, summaryMd, nlines } from './panelmenus.js';
const rows = [['hello ', false], ['world', true], ['next', false], ['', false]]; // first two rows are one wrapped logical line
const buf = { length: rows.length, getLine: (i) => ({ isWrapped: rows[i][1], translateToString: (trim) => (trim ? rows[i][0].trimEnd() : rows[i][0]) }) };
const tb = 'out\nTraceback (most recent call last):\n  File "a.py", line 3, in <module>\n    f()\nZeroDivisionError: division by zero\n\n[exit 1 after 0.1s]';
const chained = 'Traceback (most recent call last):\n  File "a", line 1\nKeyError: 1\n\nDuring handling of the above exception, another exception occurred:\n\nTraceback (most recent call last):\n  File "a", line 2\nValueError: bad\n  continued\n\n[exit 1]';
const two = 'Traceback (most recent call last):\n  File "a", line 1\nKeyError: 1\nTraceback (most recent call last):\n  File "b", line 2\nValueError: last';
const d = { code: 'F401', sev: 'warning', line: 2, col: 8, message: '`os` imported but unused' };
console.log(JSON.stringify({
  fence: [fence('a\n'), fence('x ``` y'), fence('p', 'python')], ansi: stripAnsi('\x1b[91mred\x1b[0m \x1b]0;t\x07ok'), buf: bufferText(buf), n: [nlines(''), nlines('a'), nlines('a\nb\n')],
  tb: lastTraceback(tb), chain: lastTraceback(chained), two: lastTraceback(two), syn: lastTraceback('  File "x.py", line 1\n    foo bar\n        ^^^\nSyntaxError: invalid syntax\n[exit 1]'), none: lastTraceback('hello\nworld'),
  claude: [claudeRun({ path: 'a.py', code: 1, text: 'boom' }), claudeRun({ path: 'a.py', stopped: true, text: 't', sel: true }).split('\n').slice(0, 3), claudeRun({ text: 'x' }).split('\n').slice(0, 2)],
  prob: [probLine({ d, p: 'a.py' }), probClaude({ d, p: 'a.py' }, [{ n: 1, text: 'import sys' }, { n: 2, text: 'import os' }, { n: 10, text: 'x' }])],
  noqa: [addNoqa('import os', 'F401'), addNoqa('import os  # noqa: E501', 'F401'), addNoqa('import os  # noqa: F401', 'F401'), addNoqa('import os  # noqa', 'F401'), addNoqa('x = 1  # type: ignore  ', 'B006'), addNoqa('x', 'E999'), addNoqa('x', 'weird'), addNoqa('a  # NOQA:E501,W291 trailing', 'F401')],
  md: [mdTable(['a|b', 'c'], [[1, 'x\ny'], [null, 2]]), summaryMd({ run: 7, path: 'a.py', cards: [] }), summaryMd({ run: 7, path: 'a.py', cards: [{ kind: 'metrics', title: 'KPIs', md: '| m |' }, { kind: 'plot', title: 'Equity' }, { kind: 'echarts', title: '' }] })],
}));
"""


@pytest.fixture(scope="module")
def js():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    r = subprocess.run([node, "--input-type=module", "-e", JS], cwd=FE, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_fences_ansi_buffer(js):
    assert js["fence"] == ["```\na\n```", "````\nx ``` y\n````", "```python\np\n```"], "longer fence when the text holds backticks"
    assert js["ansi"] == "red ok"
    assert js["buf"] == "hello world\nnext", "wrapped rows are joined without losing the space at the wrap"
    assert js["n"] == [0, 1, 2]


def test_last_traceback(js):
    assert js["tb"] == 'Traceback (most recent call last):\n  File "a.py", line 3, in <module>\n    f()\nZeroDivisionError: division by zero'
    assert js["chain"].startswith("Traceback") and "KeyError: 1" in js["chain"] and js["chain"].endswith("ValueError: bad\n  continued"), "chained exceptions are kept whole"
    assert js["two"] == 'Traceback (most recent call last):\n  File "b", line 2\nValueError: last', "only the newest traceback"
    assert js["syn"] == '  File "x.py", line 1\n    foo bar\n        ^^^\nSyntaxError: invalid syntax'
    assert js["none"] == ""


def test_claude_and_problem_text(js):
    assert js["claude"][0] == "Script: a.py\nExit code: 1\nConsole output:\n```text\nboom\n```"
    assert js["claude"][1] == ["Script: a.py", "Exit code: stopped by user", "Console output (selection):"]
    assert js["claude"][2] == ["Script: (unknown)", "Exit code: unknown (still running?)"]
    assert js["prob"][0] == "a.py:2:8 F401 `os` imported but unused"
    assert js["prob"][1] == "Ruff F401 (warning) at a.py:2:8\n`os` imported but unused\n\n```python\n 1 | import sys\n 2 > import os\n10 | x\n```"


def test_noqa(js):
    a = js["noqa"]
    assert a[0] == "import os  # noqa: F401"
    assert a[1] == "import os  # noqa: E501, F401", "extends the existing noqa"
    assert a[2] is None and a[3] is None, "already suppressed (specific or blanket)"
    assert a[4] == "x = 1  # type: ignore  # noqa: B006"
    assert a[5] is None and a[6] is None, "E999 and malformed codes are never suppressed"
    assert a[7] == "a  # NOQA:E501,W291, F401 trailing"


def test_markdown(js):
    assert js["md"][0] == "| a\\|b | c |\n| --- | --- |\n| 1 | x y |\n|  | 2 |"
    assert js["md"][1] == "# Qubit run #7: a.py\n\n_No results._"
    assert js["md"][2] == "# Qubit run #7: a.py\n\n## KPIs\n\n| m |\n\n## Charts\n\n- Equity (plot)\n- (untitled) (echarts)"


def test_static_rules():
    for f in ("panelmenus.js", "ctxmenu.js"):
        src = (FE / f).read_text("utf-8")
        assert "innerHTML" not in src and "eval(" not in src, f
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", src.replace("# noqa", "").replace("# %%", "")), f"{f}: no ad hoc colours"
    html = (FE / "index.html").read_text("utf-8")
    assert html.index("addon-search.js") < html.index("monaco-editor/min/vs/loader.js"), "xterm addons load BEFORE the Monaco AMD loader"
    app = (FE / "app.js").read_text("utf-8")
    assert "/static/panelmenus.js" in app and app.count("allowProposedApi: true") == 2 and app.count("rightClickSelectsWord: false") == 2
    assert "searchbox" not in html  # the find bar is built by JS on demand


def test_search_addon_pinned_and_locked():
    cfg, lock = json.loads((ROOT / "config/assets.json").read_text()), json.loads((ROOT / "config/assets.lock.json").read_text())
    ver = cfg["@xterm/addon-search"]["version"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", ver), "exact pin, no range"
    e = lock[f"@xterm/addon-search@{ver}"]
    assert e["integrity"].startswith("sha512-") and e["tarball"].endswith(f"addon-search-{ver}.tgz")
    assert "@xterm/addon-search" in (ROOT / "THIRD_PARTY_LICENSES.md").read_text("utf-8")
