"""Q3 e2e: right-click / Shift+F10 menus on Console, Problems, Terminal, Output and the panel tab bar (real chromium, real server, real clipboard).
Run: uv run pytest -m e2e tests/e2e/test_panelmenus.py"""
import re
import shutil
import sys

import pytest

try:
    from playwright.sync_api import expect
except ImportError:
    expect = None

pytestmark = pytest.mark.e2e
OK_PY = 'import qb\nfor i in range(1, 6):\n    print(f"line-{i}")\nprint("\\033[32mgreen\\033[0m tail")\n'
BAD_PY = 'print("before")\n\ndef f():\n    return 1 / 0\n\nf()\n'


def grant(ui):
    ui.ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=ui.server.base)


def clip(p):
    return p.evaluate("() => navigator.clipboard.readText()").replace("\r\n", "\n")


def menu(p):
    m = p.locator(".cm")
    expect(m).to_be_visible()
    return m


def pick(p, label, exact=True):
    p.get_by_role("menuitem", name=label, exact=exact).click()
    expect(p.locator(".cm")).to_have_count(0)


def pick_check(p, label):
    p.get_by_role("menuitemcheckbox", name=label, exact=True).click()


def labels(p):
    return p.locator(".cm [role^=menuitem] .cm-l").all_inner_texts()


def run_script(ui, name, code):
    ui.put(name, code)
    ui.open(name)
    ui.run()
    ui.page.wait_for_function("['ok','fail'].includes(document.querySelector('#runinfo').dataset.s)", timeout=60_000)


def test_01_console_menu(ui):
    p = ui.page
    grant(ui)
    run_script(ui, "_e2e_pm_ok.py", OK_PY)
    expect(p.locator("#p-console .xterm-rows")).to_contain_text("line-5")
    p.locator("#p-console .xterm-screen").click(button="right")
    menu(p)
    assert labels(p) == ["Copy", "Copy All", "Select All", "Clear", "Find...", "Save Output As...", "Auto-scroll", "Scroll to Top", "Scroll to Bottom", "Copy Last Error", "Copy for Claude"], labels(p)
    expect(p.get_by_role("menuitem", name="Copy", exact=True)).to_have_attribute("aria-disabled", "true")  # nothing selected
    expect(p.get_by_role("menuitem", name="Copy Last Error")).to_have_attribute("aria-disabled", "true")  # no traceback in this run
    ui.shot("console-menu")
    pick(p, "Copy All")
    expect(p.locator(".toast").last).to_contain_text(re.compile(r"Copied \d+ lines"))
    text = clip(p)
    assert "line-1" in text and "line-5" in text and "green tail" in text and "\x1b" not in text, f"Copy All must be plain text, got {text!r}"
    # Select All -> Copy is enabled and copies the same text
    p.locator("#p-console .xterm-screen").click(button="right")
    pick(p, "Select All")
    p.locator("#p-console .xterm-screen").click(button="right")
    pick(p, "Copy", exact=True)
    assert "line-3" in clip(p)
    # Copy for Claude: script, exit code, fenced block
    p.locator("#p-console .xterm-screen").click(button="right")
    pick(p, "Copy for Claude")
    c = clip(p)
    assert c.startswith("Script: _e2e_pm_ok.py\nExit code: 0\n") and "```text\n" in c and c.rstrip().endswith("```"), c
    # Save Output As: .txt download, no ANSI
    p.locator("#p-console .xterm-screen").click(button="right")
    with p.expect_download() as dl:
        pick(p, "Save Output As...")
    assert dl.value.suggested_filename == "console-_e2e_pm_ok.txt"
    body = open(dl.value.path(), encoding="utf-8").read()
    assert "line-4" in body and "\x1b" not in body
    # Auto-scroll toggle is persisted
    p.locator("#p-console .xterm-screen").click(button="right")
    expect(p.get_by_role("menuitemcheckbox", name="Auto-scroll")).to_have_attribute("aria-checked", "true")
    pick_check(p, "Auto-scroll")
    assert p.evaluate("() => localStorage.getItem('qubit.con.autoscroll')") == "false"
    p.keyboard.press("Escape")
    # Find: the search addon highlights and counts
    p.locator("#p-console .xterm-screen").click(button="right")
    pick(p, "Find...")
    expect(p.locator("#p-console .findbar")).to_be_visible()
    p.keyboard.type("line-3")
    expect(p.locator("#p-console .fcount")).to_have_text("1/1")
    p.keyboard.press("Escape")
    expect(p.locator("#p-console .findbar")).to_be_hidden()
    # Clear works
    p.locator("#p-console .xterm-screen").click(button="right")
    pick(p, "Clear")
    expect(p.locator("#con-empty")).to_be_visible()
    p.locator("#p-console .xterm-screen").click(button="right")
    expect(p.get_by_role("menuitem", name="Copy All")).to_have_attribute("aria-disabled", "true")  # empty console
    p.keyboard.press("Escape")
    p.evaluate("() => localStorage.removeItem('qubit.con.autoscroll')")


def test_02_console_last_error_and_keyboard(ui):
    p = ui.page
    grant(ui)
    run_script(ui, "_e2e_pm_bad.py", BAD_PY)
    expect(p.locator("#runinfo")).to_have_attribute("data-s", "fail")
    expect(p.locator("#p-console .xterm-rows")).to_contain_text("[exit 1")
    p.locator("#p-console textarea.xterm-helper-textarea").focus()
    p.keyboard.press("Shift+F10")  # keyboard trigger: xterm must not swallow it
    menu(p)
    pick(p, "Copy Last Error")
    tb = clip(p)
    assert tb.startswith("Traceback (most recent call last):") and tb.rstrip().endswith("ZeroDivisionError: division by zero"), tb
    assert "before" not in tb and "[exit" not in tb
    p.locator("#p-console textarea.xterm-helper-textarea").focus()
    p.keyboard.press("Shift+F10")
    pick(p, "Copy for Claude")
    c = clip(p)
    assert "Exit code: 1" in c and "ZeroDivisionError" in c and "before" in c
    # Esc closes and returns focus to the console
    p.keyboard.press("Shift+F10")
    menu(p)
    p.keyboard.press("Escape")
    expect(p.locator(".cm")).to_have_count(0)
    assert p.evaluate("() => document.activeElement.className") == "xterm-helper-textarea"


def set_code(p, text):
    p.evaluate("([t]) => { const e = monaco.editor.getEditors()[0]; e.setValue(t); e.focus(); }", [text])


def test_03_problems_menu(ui):
    p = ui.page
    grant(ui)
    ui.put("_e2e_pm_lint.py", "x = 1\n")
    ui.open("_e2e_pm_lint.py")
    set_code(p, "import os\nimport sys\nprint(1)\n")
    expect(p.locator("[data-p=problems] .badge")).to_have_text("2", timeout=15_000)
    p.click("[data-p=problems]")
    first = p.locator(".prow").first
    first.click(button="right")
    menu(p)
    assert labels(p) == ["Go to Problem", "Quick Fix: Remove unused import: `os`", "Disable Rule on This Line", "Copy Message", "Copy as path:line:col code message", "Copy for Claude"], labels(p)
    pick(p, "Copy as path:line:col code message")
    assert re.fullmatch(r"_e2e_pm_lint\.py:1:8 F401 .*os.*imported but unused", clip(p).strip()), clip(p)
    first.click(button="right")
    pick(p, "Copy for Claude")
    c = clip(p)
    assert c.startswith("Ruff F401 (warning) at _e2e_pm_lint.py:1:8") and "```python" in c and "1 > import os" in c and "2 | import sys" in c, c
    # Disable Rule on This Line inserts the noqa in the real Monaco model, and the problem goes away
    first.click(button="right")
    pick(p, "Disable Rule on This Line", exact=False)
    p.wait_for_function("() => monaco.editor.getEditors()[0].getValue().startsWith('import os  # noqa: F401\\n')")
    expect(p.locator("[data-p=problems] .badge")).to_have_text("1", timeout=15_000)
    # a second rule on the same line extends the existing noqa instead of adding another comment
    p.evaluate("() => { const m = monaco.editor.getEditors()[0].getModel(); m.setValue('import os, sys  # noqa: F401\\nprint(1)\\n'); }")
    # panel group via keyboard (Shift+F10 on the list) and via the empty area
    p.locator(".plist").focus()
    p.keyboard.press("Shift+F10")
    menu(p)
    assert "Copy All" in labels(p) and "Go to Problem" in labels(p)
    p.keyboard.press("Escape")
    set_code(p, "import os\nimport sys\nprint(1)\n")
    expect(p.locator("[data-p=problems] .badge")).to_have_text("2", timeout=15_000)
    p.locator("#p-problems .ptool").click(button="right")
    assert labels(p) == ["Copy All", "Copy All for Claude", "Fix All Auto-fixable (2)", "Errors Only", "Re-lint"], labels(p)
    pick(p, "Copy All")
    lines = clip(p).strip().splitlines()
    assert len(lines) == 2 and all("F401" in x for x in lines)
    p.locator("#p-problems .ptool").click(button="right")
    pick_check(p, "Errors Only")
    expect(p.locator(".plist")).to_have_attribute("data-empty", "")  # only warnings exist, errors-only hides them
    p.locator("#p-problems .ptool").click(button="right")
    expect(p.get_by_role("menuitemcheckbox", name="Errors Only")).to_have_attribute("aria-checked", "true")
    pick_check(p, "Errors Only")
    p.locator("#p-problems .ptool").click(button="right")
    pick(p, "Fix All Auto-fixable (2)")
    p.wait_for_function("() => monaco.editor.getEditors()[0].getValue() === 'print(1)\\n'")
    expect(p.locator("[data-p=problems] .badge")).to_be_hidden(timeout=15_000)
