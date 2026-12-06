"""Refresh the README images in docs/img/ from the REAL Qubit UI (headless chromium via Playwright). Never mock-ups.

    uv sync --group e2e && uv run playwright install chromium && uv run python -m qubit assets   # once
    uv run python tools/screenshots.py                  # social.png + 6 UI screenshots (1600x1000)
    uv run python tools/screenshots.py --only social    # or a comma list: social,editor,perf,sweep,verify,charts,table

Deterministic: the server runs with an EMPTY temporary data folder (so nothing stored on your machine leaks in; the examples fall back
to their SYNTHETIC data) and a temporary sweeps folder; every script below uses qb.data.synthetic with a fixed seed. Throw-away scripts
are written into workspace/ and deleted afterwards. Run history in the Output dropdown gets a few extra entries (clear it there).
PNGs are re-compressed with the standard library only (no new dependency); the size of each file is printed and a warning shows > 300 KB.
"""
import argparse, base64, json, os, re, signal, socket, struct, subprocess, sys, tempfile, threading, urllib.request, zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMG = ROOT / "docs" / "img"
VIEW = {"width": 1600, "height": 1000}
LIMIT_KB = 300
TAGLINE = "Local quant research: write Python, press Run, check if the edge is real."

# --- throw-away scripts (all SYNTHETIC, fixed seeds). Names are what shows in the editor tab. -------------------------------------------
PERF = '''"""Long/short SMA cross on SYNTHETIC hourly bars (seeded). Costs: 4 bps fee + 1 bps slippage, fills at the next open."""
import polars as pl

import qb

df = qb.data.synthetic(n=24 * 365 * 3, seed=7, freq="1h", price=40_000, vol=0.7, drift=0.3)
sma = lambda n: pl.col("close").rolling_mean(n)
bt = qb.backtest(df, position=(sma(24) > sma(96)).cast(pl.Float64) * 2 - 1, price="open", delay=1, fee_bps=4, slippage_bps=1)
qb.show(qb.perf(bt, benchmark=df.select("ts", "close")), title="SMA 24/96 long-short (synthetic data)", id="sma")
'''
SWEEP = '''"""SMA-cross parameter sweep on SYNTHETIC hourly bars (seeded)."""
import numpy as np

import qb
from qb import nb

df = qb.data.synthetic(n=24 * 365 * 2, seed=3, freq="1h", price=40_000, vol=0.7, drift=0.2)


@qb.kernel
def sma_cross(o, h, l, c, v, ts, fast, slow):
    f, s = nb.sma(c, fast), nb.sma(c, slow)
    out = np.zeros(len(c))
    for i in range(len(c)):
        if f[i] == f[i] and s[i] == s[i]:
            out[i] = 1.0 if f[i] > s[i] else -1.0
    return out


sw = qb.sweep(sma_cross, df, grid={"fast": range(4, 64, 2), "slow": range(40, 400, 10)}, where=lambda p: p["fast"] < p["slow"], name="shots sma cross")
sw.show()
'''
VERIFY = '''"""Edge verification on pure random noise (SYNTHETIC, seeded): sweep many variants, take the best, ask qb.verify."""
import qb
from qb.verify import null_test

v, _ = null_test(3000, 8760, seed=0)
qb.show(v, title="Best of 3,000 variants on random noise")
'''
CHARTS = '''"""Three of the 120+ chart types, each on its built-in SYNTHETIC sample."""
import qb
import qb.charts as ch

for name in ("candlestick", "corr_matrix", "sankey"):
    df, kw = ch.CHARTS[name].sample()
    qb.chart(name, df, id=f"shot_{name}", height=420, **kw)
'''
TABLE = '''"""A big table, then the Plot dialog (SYNTHETIC trades, seeded)."""
import numpy as np

import qb

rng = np.random.default_rng(5)
n = 20_000
qb.table({"id": np.arange(n), "side": rng.choice(["long", "short"], n), "bars": rng.integers(1, 60, n),
          "ret_pct": rng.standard_t(4, n) * 0.4, "mae_pct": -np.abs(rng.normal(0.5, 0.3, n))}, title="Trades (20,000 synthetic rows)", tab="Data",
         formats={"ret_pct": {"decimals": 2}, "mae_pct": {"decimals": 2}})
'''


# --- helpers ---------------------------------------------------------------------------------------------------------------------------
def die(msg):
    sys.exit("screenshots: " + msg)


def optimize_png(data: bytes) -> bytes:
    """Stdlib-only: recompress the IDAT stream at zlib level 9 (filters kept). Returns the smaller of old/new; keeps the file valid."""
    try:
        pos, chunks, idat = 8, [], []
        while pos < len(data):
            n, kind = struct.unpack(">I4s", data[pos:pos + 8])
            body = data[pos + 8:pos + 8 + n]
            (idat if kind == b"IDAT" else chunks).append(body if kind == b"IDAT" else (kind, body))
            pos += 12 + n
        raw = zlib.decompress(b"".join(idat))
        packed = zlib.compress(raw, 9)
    except Exception:
        return data
    crc = lambda k, b: struct.pack(">I", zlib.crc32(k + b) & 0xFFFFFFFF)
    out = [data[:8]]
    for kind, body in chunks:
        if kind == b"IEND":
            out.append(struct.pack(">I", len(packed)) + b"IDAT" + packed + crc(b"IDAT", packed))
        out.append(struct.pack(">I", len(body)) + kind + body + crc(kind, body))
    new = b"".join(out)
    return new if len(new) < len(data) else data


def save(name: str, png: bytes):
    IMG.mkdir(parents=True, exist_ok=True)
    png = optimize_png(png)
    (IMG / name).write_bytes(png)
    kb = len(png) / 1024
    print(f"  {name}: {kb:.0f} KB" + (f"   WARNING: over {LIMIT_KB} KB (GitHub still shows it, but consider a smaller viewport)" if kb > LIMIT_KB else ""))


def font_css() -> str:
    """The brand font from the vendored files when present (so social.png matches the UI), else system fonts."""
    d = ROOT / ".qubit" / "vendor" / "@fontsource" / "space-grotesk" / "files"
    css = ""
    for w in (500, 700):
        f = d / f"space-grotesk-latin-{w}-normal.woff2"
        if f.is_file():
            css += f'@font-face{{font-family:"Space Grotesk";font-weight:{w};src:url(data:font/woff2;base64,{base64.b64encode(f.read_bytes()).decode()}) format("woff2")}}'
    return css


def shot_social(browser):
    svg = re.sub(r"^<\?xml[^>]*>\s*", "", (IMG / "banner.svg").read_text("utf-8"))
    svg = svg.replace('width="1280" height="320"', 'width="1120" height="280"', 1)
    chips = "".join(f"<span>{c}</span>" for c in ("Data", "Research", "Sweep", "Verify", "120+ charts", "Session"))
    html = (f"<style>{font_css()}html,body{{margin:0;width:1280px;height:640px;background:#0A0F1C;color:#E8EDF5;overflow:hidden}}"
            "body{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:34px;font-family:'Space Grotesk','Segoe UI',system-ui,sans-serif}"
            ".c{display:flex;gap:12px}.c span{padding:8px 18px;border:1px solid #2E3C5E;border-radius:6px;background:#131B2E;font-size:20px;color:#E8EDF5}"
            "p{margin:0;font-size:20px;color:#8A97AD;letter-spacing:.4px}</style>"
            f"{svg}<div class=c>{chips}</div><p>github.com/shoaibkhantrades/qubit  ·  MIT  ·  research tool, not financial advice</p>")
    ctx = browser.new_context(viewport={"width": 1280, "height": 640}, device_scale_factor=1)
    page = ctx.new_page()
    page.set_content(html)
    page.evaluate("document.fonts.ready")
    save("social.png", page.screenshot(type="png"))
    ctx.close()


class Server:
    """A real `qubit start` on a free port with throw-away data/sweeps folders (see module doc)."""

    def __init__(self, tmp):
        self.tmp, self.log, self.p = Path(tmp), [], None

    def __enter__(self):
        if not (ROOT / ".qubit/vendor/monaco-editor/min/vs/loader.js").exists():
            die("frontend libraries missing: run `uv run python -m qubit assets` first.")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        (self.tmp / "data").mkdir(), (self.tmp / "sweeps").mkdir()
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "QUBIT_DATA": str(self.tmp / "data"), "QB_SWEEP_DIR": str(self.tmp / "sweeps")}
        env.pop("QB_NOJIT", None)  # real numba: the sweep and the null test run at their real speed (the first run compiles, ~1 min)
        kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        self.p = subprocess.Popen([sys.executable, "-m", "qubit", "start", "--no-browser", "--port", str(port)], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", **kw)
        found, url = threading.Event(), []

        def pump():
            for line in self.p.stdout:
                self.log.append(line)
                m = re.search(r"http://\S+/\?t=\S+", line)
                if m and not url:
                    url.append(m.group(0)), found.set()

        threading.Thread(target=pump, daemon=True).start()
        if not found.wait(90):
            self.__exit__()
            die("qubit start printed no URL within 90 s. Output:\n" + "".join(self.log[-20:]))
        self.url = url[0]
        self.base, self.token = self.url.split("/?t=")
        return self

    def api(self, method, path, body=None):
        req = urllib.request.Request(self.base + path, json.dumps(body).encode() if body is not None else None,
                                     {"X-Qubit-Token": self.token, "Content-Type": "application/json"}, method=method)
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=20) as r:
            return json.load(r)

    def __exit__(self, *a):
        p = self.p
        if p and p.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
            else:
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(p.pid, sig), p.wait(5)
                        break
                    except (ProcessLookupError, subprocess.TimeoutExpired):
                        pass


class Ui:
    def __init__(self, browser, srv):
        self.srv, self.made = srv, []
        self.ctx = browser.new_context(viewport=VIEW, device_scale_factor=1, reduced_motion="reduce")
        self.ctx.set_default_timeout(30_000)
        self.page = self.ctx.new_page()

    def fresh(self, theme="dark"):  # new page = empty Output, closed tabs; the theme is saved in localStorage like a user would
        p = self.page
        p.goto(self.srv.url)
        p.evaluate("(t) => { localStorage.clear(); localStorage.setItem('qubit.theme', t); }", theme)
        p.goto(self.srv.url)
        p.wait_for_function("window.monaco && monaco.editor && document.querySelector('#tree .row')")
        p.wait_for_function("(t) => document.documentElement.dataset.theme === t", arg=theme)
        return p

    def put(self, name, code):
        self.srv.api("PUT", "/api/file", {"path": name, "content": code})
        self.made.append(name)
        self.page.click("#refresh")

    def open(self, path):  # click through the explorer tree like a user
        p, parts = self.page, path.split("/")
        for i, part in enumerate(parts):
            row = p.locator("#tree .row").filter(has_text=re.compile(rf"^\s*{re.escape(part)}\s*$")).first
            row.wait_for()
            if i == len(parts) - 1 or row.get_attribute("aria-expanded") != "true":
                row.click()
        p.locator("#tabs .tab.on").filter(has_text=parts[-1]).wait_for()

    def run(self, timeout=240_000):
        p = self.page
        p.click("#run")
        p.wait_for_function("document.querySelector('#runinfo').dataset.s === 'ok'", timeout=timeout)
        p.wait_for_selector("#results-body .card")
        p.wait_for_timeout(1200)  # plots/ECharts finish their first paint (reduced motion: no animation)

    def snap(self, name):
        self.page.mouse.move(0, 0)
        save(name, self.page.screenshot(type="png", animations="disabled"))

    def close(self):
        for n in self.made:
            try:
                self.srv.api("DELETE", "/api/file?path=" + n)
            except Exception:
                pass
        self.ctx.close()


def tab(p, text):
    p.locator(".rtabs .rtab", has_text=text).first.click()
    p.wait_for_timeout(700)


# --- the six screenshots -----------------------------------------------------------------------------------------------------------------
def s_editor(u):
    p = u.fresh()
    u.open("examples/cookbook/02_hour_of_day.py")
    u.run()
    u.snap("editor-console.png")  # editor + console + Output of a shipped example (synthetic fallback, it says so in the Data card)


def s_perf(u):
    p = u.fresh()
    u.put("sma_backtest.py", PERF)
    u.open("sma_backtest.py")
    u.run()
    tab(p, "Calendar")  # monthly heatmap; the first tab (Overview) has the equity curve
    u.snap("output-perf.png")


def s_sweep(u):
    p = u.fresh()
    u.put("sma_sweep.py", SWEEP)
    u.open("sma_sweep.py")
    u.run(480_000)
    tab(p, "Landscape")
    u.snap("sweep-landscape.png")


def s_verify(u):
    p = u.fresh()
    u.put("null_test_verify.py", VERIFY)
    u.open("null_test_verify.py")
    u.run(480_000)
    u.snap("verify-verdict.png")


def s_charts(u):
    p = u.fresh()
    u.put("chart_montage.py", CHARTS)
    u.open("chart_montage.py")
    u.run()
    if p.locator("#cols").get_attribute("aria-pressed") != "true":
        p.click("#cols")  # 2 columns
        p.wait_for_timeout(800)
    u.snap("chart-gallery.png")


def s_table(u):
    p = u.fresh("dark")
    u.put("trades_table.py", TABLE)
    u.open("trades_table.py")
    u.run()
    p.locator(".k-table [aria-label='Plot from table']").click()
    dlg = p.locator("dialog.cdlg[open]")
    dlg.wait_for()
    dlg.locator(".cd-it", has_text="histogram").first.click()
    dlg.locator(".cd-pv .js-plotly-plot").wait_for()
    p.wait_for_timeout(800)
    u.snap("table-plot-dialog.png")


SHOTS = {"editor": s_editor, "perf": s_perf, "sweep": s_sweep, "verify": s_verify, "charts": s_charts, "table": s_table}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", default="", help="comma list of: social," + ",".join(SHOTS))
    want = [x for x in ap.parse_args().only.split(",") if x] or ["social", *SHOTS]
    bad = [x for x in want if x != "social" and x not in SHOTS]
    if bad:
        die(f"unknown name(s) {bad}; choose from social, {', '.join(SHOTS)}")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        die("playwright is not installed. Run: uv sync --group e2e")
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as e:
            die("chromium is not installed. Run: uv run playwright install chromium   (" + str(e).splitlines()[0] + ")")
        try:
            if "social" in want:
                print("social preview (from docs/img/banner.svg)")
                shot_social(browser)
            ui_want = [x for x in want if x != "social"]
            if ui_want:
                print("UI screenshots (real server, synthetic data, first numba run may take a minute)")
                with tempfile.TemporaryDirectory(prefix="qubit-shots-") as tmp, Server(tmp) as srv:
                    u = Ui(browser, srv)
                    try:
                        for name in ui_want:
                            print(f" - {name}")
                            SHOTS[name](u)
                    finally:
                        u.close()
        finally:
            browser.close()
    print("done. Check docs/img/*.png by eye, then commit them.")


if __name__ == "__main__":
    main()
