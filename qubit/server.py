"""Qubit local server: FastAPI + WebSocket. Loopback only; Host/Origin checked; token required."""
import asyncio, atexit, hashlib, mimetypes, os, secrets, shutil, signal, socket, subprocess, sys, tempfile, threading, time, webbrowser
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlparse

import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import itertools, json

from . import FRONTEND, PROJECTS, ROOT, RUNS, VENDOR, WORKSPACE, __version__, lang, results, term
from .session import Session
from .paths import PathError, safe_path
from .projects import COLORS, MAX_BULK, ProjectError, ProjectManager, zip_filename
from .results import ResultError, RunStore
from .runner import Runner, kill_children_on_exit

MAX_BODY = 2_000_000
for _ext, _mt in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css"),
                  (".json", "application/json"), (".map", "application/json"), (".ttf", "font/ttf")):
    mimetypes.add_type(_mt, _ext)  # Windows registry can map .js to text/plain, which breaks ES modules


class FileBody(BaseModel):
    path: str
    content: str = ""


class CreateBody(BaseModel):
    path: str
    dir: bool = False


class RenameBody(BaseModel):  # also used by /api/copy
    src: str
    dst: str


class SummaryBody(BaseModel):  # structured: group_by columns + [{col, fn}] aggregations, same filter/q as the table view
    group_by: list[str] = []
    aggs: list[dict]
    filter: list = []
    q: str = ""


class PathBody(BaseModel):
    path: str


class ProjectCreateBody(BaseModel):
    name: str


class ProjectPatchBody(BaseModel):  # PATCH /api/projects/{id}: any of name / color; "color": null clears it (unknown color -> 400)
    name: str | None = None
    color: str | None = None


class ProjectDuplicateBody(BaseModel):
    name: str | None = None


class ProjectNewBody(BaseModel):  # POST /api/projects: required key, null = pick "New Project", "New Project 2", ...
    name: str | None


class ProjectImportBody(BaseModel):
    path: str
    name: str | None = None


class ProjectBulkBody(BaseModel):  # POST /api/projects/bulk
    action: str
    ids: list[str]
    value: str | None = None  # color: one of COLORS, null clears


class ProjectStateBody(BaseModel):  # which projects are open as tabs + which one is active (persisted in desktop_state.json)
    open: list[str] = []
    active: str | None = None
    pinned: list[str] | None = None  # None = keep the stored value
    closed_stack: list[str] | None = None


class LangBody(BaseModel):  # editor language tools (Phase 7a): code of the open file + 1-based cursor position
    code: str
    path: str = ""
    line: int = 1
    col: int = 1
    resolve: str = ""  # complete: name of the item whose documentation is wanted


@dataclass
class ProjectContext:
    """Everything one workspace needs at runtime: its folder, its run history, its fresh-process runner and its long-lived session."""
    workspace: Path
    store: RunStore
    runner: Runner
    session: Session


@contextmanager
def fs_errors(action: str):
    """OS failures (permission denied, file in use on Windows, a file where a folder is expected) become a readable 400, not a bare 500."""
    try:
        yield
    except OSError as e:
        raise HTTPException(400, f"Cannot {action}: {e.strerror or e}")


def _copy_skip(d, names) -> set:
    """copytree filter: never follow a symlink/junction inside a copied folder (it could point outside the workspace)."""
    return {n for n in names if n == "__pycache__" or n.endswith(".qubit-tmp") or os.path.islink(os.path.join(d, n))
            or (hasattr(os.path, "isjunction") and os.path.isjunction(os.path.join(d, n)))}


def reveal(p: Path) -> None:
    """Show a workspace path in the OS file manager (selects it when it is a file)."""
    if os.name == "nt":
        cmd = ["explorer", f"/select,{p}"] if p.is_file() else ["explorer", str(p)]
    elif sys.platform == "darwin":
        cmd = ["open", "-R", str(p)] if p.is_file() else ["open", str(p)]
    else:
        cmd = ["xdg-open", str(p if p.is_dir() else p.parent)]
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def create_app(workspace: Path, token: str, port: int, vendor: Path = VENDOR, frontend: Path = FRONTEND, runs: Path = RUNS,
               projects_dir: Path | None = None) -> FastAPI:
    workspace = workspace.resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    if projects_dir is None:  # the real workspace -> ROOT/projects; any other workspace (unit tests in tmp_path) stays isolated beside it
        projects_dir = PROJECTS if workspace == WORKSPACE.resolve() else workspace.parent / "projects"
    state_file = runs.parent / "desktop_state.json"
    pm = ProjectManager(projects_dir, legacy_workspace=workspace, state_file=state_file)
    pm.ensure_default()  # first start: projects/default (seeded once from the legacy workspace/, which is never deleted)
    pm.purge_old_trash()  # trashed projects older than 30 days are gone for good
    vendor.mkdir(parents=True, exist_ok=True)
    store = RunStore(runs)
    runner = Runner(workspace, runs=store)
    session = Session(workspace, store)  # Phase 7b: one long-lived Python process shared by every tab
    atexit.register(session.kill)
    legacy = ProjectContext(workspace, store, runner, session)  # used when no project is named (the pre-project API, unchanged)
    project_contexts: dict[str, ProjectContext] = {}  # project id -> its own workspace / RunStore / Runner / Session (created lazily)
    ctx_lock = threading.Lock()  # sync endpoints run in a thread pool
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}

    def trusted(headers) -> bool:  # blocks DNS-rebinding (Host) and cross-site requests (Origin)
        origin = headers.get("origin")
        return headers.get("host") in hosts and (origin is None or origin in origins)

    def authed(tok: str) -> bool:
        return bool(tok) and secrets.compare_digest(tok.encode(), token.encode())

    def stop_all() -> None:  # server stop: no run child / session survives, in the legacy context or in any project
        with ctx_lock:
            ctxs = [legacy, *project_contexts.values()]
        for c in ctxs:
            c.runner.stop()
            c.session.kill()

    @asynccontextmanager
    async def lifespan(_):
        lang.preload(workspace)  # Jedi warm-up (numpy/polars/qb) in the background
        yield
        stop_all()
        for p in list(terms):  # no shell survives
            p.kill()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.runner, app.state.session, terms = runner, session, set()
    term_owner: dict = {}  # Pty -> project id of the terminal (only terminals opened with ?project=)
    app.state.projects, app.state.project_contexts, app.state.stop_all = pm, project_contexts, stop_all
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.middleware("http")
    async def guard(req: Request, call_next):
        path = req.url.path
        if not trusted(req.headers):
            return JSONResponse({"error": "bad host or origin"}, 403)
        if path.startswith("/api/") and path != "/api/health" and not authed(req.headers.get("x-qubit-token", "")):
            return JSONResponse({"error": "invalid token"}, 401)
        if req.method in ("POST", "PUT", "PATCH"):
            n = req.headers.get("content-length", "")
            if not n.isdigit() or int(n) > MAX_BODY:
                return JSONResponse({"error": f"body missing length or larger than {MAX_BODY} bytes"}, 413)
        resp = await call_next(req)
        resp.headers.update({"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff",
                             "Referrer-Policy": "no-referrer"})
        return resp

    def P_for(ws_root: Path, rel: str) -> Path:
        try:
            return safe_path(ws_root, rel)
        except PathError as e:
            raise HTTPException(400, str(e))

    def project_of(src, project: str | None = None) -> str:
        """Project id named by the request: explicit argument, ``?project=`` query param or ``X-Qubit-Project`` header ('' = none)."""
        return (project or src.query_params.get("project") or src.headers.get("x-qubit-project") or "").strip()

    def runs_dir(pid: str) -> Path:
        return runs / pid  # one run history per project, beside (never inside) the legacy numbered runs

    def ctx_for(src, project: str | None = None) -> ProjectContext:
        """Runtime context for a Request / WebSocket: the legacy one when no project is named, else the (lazily created) project's.
        An invalid / unknown project raises HTTPException(400 / 404) - the project is validated on every call, even when cached."""
        pid = project_of(src, project)
        if not pid:
            return legacy
        try:
            _meta, proj_dir = pm.get(pid)
        except ProjectError as e:
            raise HTTPException(e.status, str(e))
        with ctx_lock:
            c = project_contexts.get(pid)
            if c is None:
                ps = RunStore(runs_dir(pid))
                c = ProjectContext(proj_dir, ps, Runner(proj_dir, runs=ps), Session(proj_dir, ps))
                atexit.register(c.session.kill)
                project_contexts[pid] = c
            return c

    async def ws_ctx(ws: WebSocket) -> ProjectContext | None:
        """Like ctx_for, but for a WebSocket before accept(): a bad project closes it with 1008 and returns None."""
        try:
            return ctx_for(ws)
        except HTTPException:
            await ws.close(code=1008)
            return None

    def walk(d: Path, base: str = "") -> list:
        out = []
        try:
            with os.scandir(d) as it:
                entries = sorted(it, key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
        except OSError:  # unreadable folder: show it empty instead of failing the whole tree
            return out
        for e in entries:
            if e.name.startswith(".") or e.name == "__pycache__" or e.name.endswith(".qubit-tmp") or e.is_symlink() or e.is_junction():
                continue
            rel = base + e.name
            node = {"name": e.name, "path": rel, "dir": e.is_dir()}
            if node["dir"]:
                node["children"] = walk(Path(e.path), rel + "/")
            out.append(node)
        return out

    @app.get("/", response_class=HTMLResponse)
    def index(t: str = ""):
        if not authed(t):
            return HTMLResponse("<h3>Qubit</h3><p>Open the URL printed by <code>qubit start</code> "
                                "(it contains a per-session token).</p>", status_code=403)
        return (frontend / "index.html").read_text("utf-8").replace("__TOKEN__", token)

    @app.get("/api/health")
    def health(request: Request):  # public; naming a project needs the token (it would reveal which projects exist)
        if project_of(request) and not authed(request.headers.get("x-qubit-token", "")):
            return JSONResponse({"error": "invalid token"}, 401)
        ctx = ctx_for(request)
        return {"ok": True, "version": __version__, "python": sys.version.split()[0], "running": ctx.runner.busy,
                "ws": hashlib.sha1(str(ctx.workspace).encode()).hexdigest()[:10]}  # workspace id (not the path): keys the editor's saved tabs

    @app.get("/api/tree")
    def tree(request: Request):
        return walk(ctx_for(request).workspace)

    def stat_of(p):  # mtime in microseconds (exact in a JS double) + size + absolute path: external-change detection in the editor
        s = p.stat()
        return {"mtime": s.st_mtime_ns // 1000, "size": s.st_size, "abs": str(p)}

    @app.get("/api/file")
    def read_file(request: Request, path: str, stat: bool = False):  # stat=1: metadata only (cheap poll), 404 when the file is gone
        p = P_for(ctx_for(request).workspace, path)
        if not p.is_file():
            raise HTTPException(404, "not a file")
        if stat:
            return stat_of(p)
        if p.stat().st_size > MAX_BODY:
            raise HTTPException(413, "file too large")
        try:
            return {"content": p.read_text("utf-8"), **stat_of(p)}
        except UnicodeDecodeError:
            raise HTTPException(415, "not a UTF-8 text file")

    @app.put("/api/file")
    def write_file(request: Request, b: FileBody):
        ws_root = ctx_for(request).workspace
        p = P_for(ws_root, b.path)
        if p == ws_root or p.is_dir():
            raise HTTPException(400, "not a file path")
        with fs_errors("save"):
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".qubit-tmp")
            tmp.write_bytes(b.content.replace("\r\n", "\n").encode("utf-8"))  # workspace files are always LF
            os.replace(tmp, p)
        return {"ok": True, **stat_of(p)}

    @app.post("/api/create")
    def create(request: Request, b: CreateBody):
        ws_root = ctx_for(request).workspace
        p = P_for(ws_root, b.path)
        if p == ws_root or p.exists():
            raise HTTPException(409, "already exists")
        with fs_errors("create"):
            if b.dir:
                p.mkdir(parents=True)
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.touch()
        return {"ok": True}

    @app.post("/api/rename")
    def rename(request: Request, b: RenameBody):
        ws_root = ctx_for(request).workspace
        s, d = P_for(ws_root, b.src), P_for(ws_root, b.dst)
        if s == ws_root or not s.exists():
            raise HTTPException(404, "source not found")
        if d == ws_root or (d.exists() and not s.samefile(d)):  # samefile: case-only rename on Windows
            raise HTTPException(409, "destination exists")
        if s in d.parents:
            raise HTTPException(400, "cannot move a folder into itself")
        with fs_errors("move"):
            d.parent.mkdir(parents=True, exist_ok=True)
            s.rename(d)
        return {"ok": True}

    @app.post("/api/copy")
    def copy(request: Request, b: RenameBody):
        ws_root = ctx_for(request).workspace
        s, d = P_for(ws_root, b.src), P_for(ws_root, b.dst)
        if s == ws_root or not s.exists():
            raise HTTPException(404, "source not found")
        if d == ws_root or d.exists():
            raise HTTPException(409, "destination exists")
        if s == d or s in d.parents:
            raise HTTPException(400, "cannot copy a folder into itself")
        with fs_errors("copy"):
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(s, d, ignore=_copy_skip) if s.is_dir() else shutil.copy2(s, d)
        return {"ok": True}

    @app.post("/api/reveal")
    def reveal_path(request: Request, b: PathBody):
        p = P_for(ctx_for(request).workspace, b.path)
        if not p.exists():
            raise HTTPException(404, "not found")
        try:
            reveal(p)
        except OSError:
            raise HTTPException(500, "cannot open the file manager")
        return {"ok": True}

    def PM(fn, *a):  # project errors -> HTTP status carried by the error (400/404/409)
        try:
            return fn(*a)
        except ProjectError as e:
            raise HTTPException(e.status, str(e))

    @app.get("/api/projects")
    def list_projects():
        return {"projects": PM(pm.list_with_stats), "state": PM(pm.get_state)}

    @app.post("/api/projects", status_code=201)
    def create_project(b: ProjectNewBody):
        return PM(pm.create, b.name)

    @app.post("/api/projects/import", status_code=201)
    def import_project(b: ProjectImportBody):
        return PM(pm.import_folder, b.path, b.name)

    @app.post("/api/projects/state")
    def save_project_state(b: ProjectStateBody):
        return {"ok": True, "state": PM(pm.save_state, b.open, b.active, b.pinned, b.closed_stack)}

    # Trash + bulk routes come BEFORE the /api/projects/{project_id} routes so "trash" / "bulk" are never parsed as an id.
    @app.get("/api/projects/trash")
    def list_trash():
        return {"items": PM(pm.list_trash)}

    @app.post("/api/projects/trash/empty")
    def empty_trash():
        return {"ok": True, "removed": PM(pm.empty_trash)}

    @app.post("/api/projects/trash/{trash_id}/restore")
    def restore_trash(trash_id: str):
        return PM(pm.restore_trash, trash_id)

    @app.delete("/api/projects/trash/{trash_id}")
    def purge_trash_item(trash_id: str):
        PM(pm.purge_trash_item, trash_id)
        return {"ok": True}

    @app.post("/api/projects/bulk")
    async def bulk_projects(b: ProjectBulkBody):
        if b.action not in ("delete", "color", "pin", "unpin", "duplicate", "export"):
            raise HTTPException(400, "unknown bulk action; use delete, color, pin, unpin, duplicate or export")
        if not b.ids:
            raise HTTPException(400, "no projects selected")
        if len(b.ids) > MAX_BULK:
            raise HTTPException(400, f"too many projects: at most {MAX_BULK} at a time")
        ids = list(dict.fromkeys(b.ids))
        if b.action == "export":
            tmp = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
            try:
                done, skipped = await asyncio.to_thread(PM, pm.write_bulk_zip, ids, tmp)
                size = tmp.tell()
                tmp.seek(0)
            except BaseException:
                tmp.close()
                raise
            return zip_stream(tmp, size, *zip_filename("qubit-projects"), {"X-Qubit-Skipped": ",".join(r["id"] for r in skipped)})
        if b.action == "color" and b.value is not None and b.value not in COLORS:
            raise HTTPException(400, f"unknown color {b.value!r}; use null or one of: {', '.join(COLORS)}")
        if b.action in ("pin", "unpin"):
            return {"results": await asyncio.to_thread(PM, pm.set_pinned, ids, b.action == "pin")}
        if b.action == "delete":
            existing = {m["id"] for m in pm.list()}
            if existing and existing <= set(ids):
                raise HTTPException(400, "cannot delete every project: keep at least one")
        results = []
        for pid in ids:
            try:
                if b.action == "delete":
                    await trash_one(pid)
                    results.append({"id": pid, "ok": True})
                elif b.action == "color":
                    await asyncio.to_thread(PM, pm.update, pid, None, b.value, True)
                    results.append({"id": pid, "ok": True})
                else:  # duplicate
                    new = await asyncio.to_thread(PM, pm.duplicate, pid, None)
                    results.append({"id": pid, "ok": True, "new_id": new["id"]})
            except HTTPException as e:
                results.append({"id": pid, "ok": False, "error": str(e.detail)})
        return {"results": results}

    @app.patch("/api/projects/{project_id}")
    def patch_project(project_id: str, b: ProjectPatchBody):
        if "name" in b.model_fields_set and b.name is None:
            raise HTTPException(400, "project name must be text")
        return PM(pm.update, project_id, b.name, b.color, "color" in b.model_fields_set)

    @app.post("/api/projects/{project_id}/duplicate", status_code=201)
    def duplicate_project(project_id: str, b: ProjectDuplicateBody):
        return PM(pm.duplicate, project_id, b.name)

    def zip_stream(tmp, size: int, ascii_name: str, full_name: str, extra: dict | None = None):
        def chunks():
            try:
                while block := tmp.read(1 << 16):
                    yield block
            finally:
                tmp.close()

        return StreamingResponse(chunks(), media_type="application/zip", headers={
            "Content-Length": str(size), **(extra or {}),
            "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(full_name, safe='')}"})

    @app.get("/api/projects/{project_id}/export")
    def export_project(project_id: str):
        tmp = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)  # small projects stay in memory, big ones spill to disk
        try:
            name = PM(pm.write_zip, project_id, tmp)
            size = tmp.tell()
            tmp.seek(0)
        except BaseException:
            tmp.close()
            raise
        return zip_stream(tmp, size, *zip_filename(name, project_id))

    async def trash_one(project_id: str) -> None:
        with ctx_lock:  # check + detach atomically: nothing new can attach to a context that is about to go away
            c = project_contexts.get(project_id)
            if c is not None and (c.runner.busy or c.session.busy):
                raise HTTPException(409, "project has an active run")
            project_contexts.pop(project_id, None)
        try:
            if c is not None:
                c.runner.stop()
                await c.session.stop()  # an idle session keeps the folder open (Windows would refuse to delete it)
                for t in [t for t, owner in term_owner.items() if owner == project_id]:
                    t.kill()
            await asyncio.to_thread(PM, pm.trash, project_id)  # soft delete: the folder goes to projects/.trash/
        except BaseException:
            if c is not None:  # not deleted (last project, folder in use, ...): the project keeps its context
                with ctx_lock:
                    project_contexts.setdefault(project_id, c)
            raise
        shutil.rmtree(runs_dir(project_id), ignore_errors=True)  # its run history goes with it (the id is valid: pm.trash accepted it)

    @app.delete("/api/projects/{project_id}")
    async def delete_project(project_id: str):
        await trash_one(project_id)
        return {"ok": True}

    @app.post("/api/lang/{kind}")  # lint | format | complete | hover | signature | definition; token/Host/Origin by the guard, 1 MB code cap, workspace path guard
    def lang_api(request: Request, kind: str, b: LangBody):
        ctx = ctx_for(request)
        try:
            return lang.run(kind, ctx.workspace, b.code, P_for(ctx.workspace, b.path) if b.path else None, b.line, b.col, b.resolve)
        except lang.LangError as e:
            raise HTTPException(e.status, str(e))

    @app.delete("/api/file")
    def delete(request: Request, path: str):
        ws_root = ctx_for(request).workspace
        p = P_for(ws_root, path)
        if p == ws_root or not p.exists():
            raise HTTPException(404, "not found")
        with fs_errors("delete"):
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        return {"ok": True}

    def R(fn, *a, **k):  # result errors -> readable 4xx, never a stack trace
        try:
            return fn(*a, **k)
        except ResultError as e:
            raise HTTPException(404 if not isinstance(e, results.ChartError) and ("not found" in str(e) or "missing" in str(e)) else 400, str(e))

    def J(raw: str, what: str):
        try:
            v = json.loads(raw) if raw else None
        except ValueError:
            raise HTTPException(400, f"invalid {what}")
        if v is not None and not isinstance(v, list) or len(raw) > 20_000:
            raise HTTPException(400, f"invalid {what}")
        return v

    def Jd(raw: str, what: str) -> dict:
        try:
            v = json.loads(raw) if raw and len(raw) <= 8_000 else None
        except ValueError:
            v = None
        if not isinstance(v, dict):
            raise HTTPException(400, f"invalid {what}")
        return v

    @app.get("/api/runs")
    def list_runs(request: Request):
        return ctx_for(request).store.runs()

    @app.delete("/api/run/{rid}")
    def delete_run(request: Request, rid: str):
        ctx = ctx_for(request)
        if (ctx.runner.busy and ctx.runner.run_id == rid) or (ctx.session.alive and ctx.session.run_id == rid):
            raise HTTPException(409, "run is still running")
        R(ctx.store.delete, rid)
        return {"ok": True}

    @app.delete("/api/runs")
    def clear_runs(request: Request):
        ctx = ctx_for(request)
        keep = {ctx.runner.run_id if ctx.runner.busy else None, ctx.session.run_id if ctx.session.alive else None} - {None}
        return {"ok": True, "deleted": ctx.store.clear(keep)}

    @app.get("/api/run/{rid}/items")
    def run_items(request: Request, rid: str):
        store = ctx_for(request).store
        return {"meta": R(store.meta, rid) or {"id": rid}, "items": R(store.items, rid)}

    @app.get("/api/run/{rid}/item/{n}/data")
    def item_data(request: Request, rid: str, n: int):
        p = R(ctx_for(request).store.file, rid, n)
        return FileResponse(p, media_type=results.MIME[p.suffix[1:]], headers={"Content-Security-Policy": "sandbox"})

    @app.get("/api/charts/catalog")
    def charts_catalog():  # chart registry for the viewer's chart dialog (ready + planned types)
        return R(results.catalog)

    @app.get("/api/run/{rid}/item/{n}/columns")
    def item_columns(request: Request, rid: str, n: int):  # schema of a table or of an editable plot's source (chart dialog pickers)
        return R(results.columns, R(ctx_for(request).store.chart_source, rid, n))

    @app.get("/api/run/{rid}/item/{n}/chart")
    def item_chart(request: Request, rid: str, n: int, req: str, sort: str = "", filter: str = "", q: str = ""):  # `req` is the chart request (query param)
        return R(results.chart, R(ctx_for(request).store.chart_source, rid, n), Jd(req, "chart request"), J(sort, "sort"), J(filter, "filter"), q[:200])

    @app.post("/api/run/{rid}/item/{n}/summary")
    def item_summary(request: Request, rid: str, n: int, b: SummaryBody):
        store = ctx_for(request).store
        if len(b.filter) > 40:
            raise HTTPException(400, "invalid filter")
        return R(results.summary, R(store.file, rid, n), {"group_by": b.group_by, "aggs": b.aggs}, b.filter, b.q[:200])

    @app.get("/api/run/{rid}/item/{n}/lod")
    def item_lod(request: Request, rid: str, n: int, trace: int, x0: float, x1: float, points: int = 4000):
        store = ctx_for(request).store
        return R(lambda: results.lod(store.dir(rid), store.item(rid, n), trace, x0, x1, points))

    @app.get("/api/run/{rid}/item/{n}/rows")
    def item_rows(request: Request, rid: str, n: int, offset: int = 0, limit: int = 500, sort: str = "", filter: str = "", q: str = ""):
        return R(results.rows, R(ctx_for(request).store.file, rid, n), offset, limit, J(sort, "sort"), J(filter, "filter"), q[:200])

    @app.get("/api/run/{rid}/item/{n}/stats")
    def item_stats(request: Request, rid: str, n: int, col: str, filter: str = "", q: str = ""):
        return R(results.stats, R(ctx_for(request).store.file, rid, n), col, J(filter, "filter"), q[:200])

    @app.get("/api/run/{rid}/item/{n}/csv")
    def item_csv(request: Request, rid: str, n: int, sort: str = "", filter: str = "", q: str = ""):
        gen = results.csv_chunks(R(ctx_for(request).store.file, rid, n), J(sort, "sort"), J(filter, "filter"), q[:200])
        first = R(next, gen)  # run the query once up front so bad input is a 400, not a broken stream
        return StreamingResponse(itertools.chain([first], gen), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="run{int(rid)}-item{n}.csv"'})

    async def cell(ctx: ProjectContext, m: dict):
        """Validate + start one session cell; returns an error text or None. One cell at a time, never during a fresh Run."""
        runner, session = ctx.runner, ctx.session
        if runner.busy:
            return "A Run (fresh process) is in progress: wait for it or Stop it, then run the cell"
        if session.busy:
            return "A cell is still running in the session (Stop interrupts it)"
        code, cid, line0 = m.get("code"), m.get("id"), m.get("line0", 0)
        if not isinstance(code, str) or len(code) > 1_000_000 or not isinstance(cid, str) or len(cid) > 64 or not isinstance(line0, int) or line0 < 0:
            return "invalid cell"
        try:
            p = P_for(ctx.workspace, m.get("path", ""))
        except HTTPException as e:
            return e.detail
        try:
            await session.run_cell(cid, code, p.relative_to(ctx.workspace).as_posix() or "<cell>", line0, str(p))
        except (RuntimeError, OSError) as e:
            return str(e)

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        if not trusted(ws.headers) or not authed(ws.query_params.get("token", "")):
            await ws.close(code=1008)
            return
        ctx = await ws_ctx(ws)  # ?project=<id>: validated BEFORE accept (bad / unknown id -> 1008)
        if ctx is None:
            return
        runner, session = ctx.runner, ctx.session
        await ws.accept()

        async def send(m: dict):
            try:
                await ws.send_json(m)
            except Exception:  # client already gone
                pass

        task = None
        session.clients.add(send)
        await send(session.status())  # reconnect / reload: reattach to a living session
        try:
            while True:
                try:
                    m = await ws.receive_json()
                    kind = m.get("type")
                except (ValueError, KeyError, AttributeError):
                    await send({"type": "error", "message": "invalid message"})
                    continue
                if kind == "run":
                    if runner.busy or (task and not task.done()):
                        await send({"type": "error", "message": "A run is already in progress"})
                        continue
                    try:
                        p = P_for(ctx.workspace, m.get("path", ""))
                    except HTTPException as e:
                        await send({"type": "error", "message": e.detail})
                        continue
                    if p.suffix != ".py" or not p.is_file():
                        await send({"type": "error", "message": "Not a Python file"})
                        continue
                    task = asyncio.create_task(runner.run(p, send))
                elif kind == "stop":
                    runner.stop()
                elif kind == "cell":  # Phase 7b session mode: {id, code, path, line0}
                    err = await cell(ctx, m)
                    if err:
                        await send({"type": "error", "message": err, "cell": str(m.get("id", ""))[:64]})
                elif kind == "interrupt":
                    session.interrupt()
                elif kind == "session":
                    act = m.get("action")
                    if act == "restart":
                        await session.restart()
                    elif act == "stop":
                        await session.stop()
                    elif act == "clear":
                        session.clear() if not session.busy else await send({"type": "error", "message": "Wait for the running cell (or interrupt it) before clearing outputs"})
                    else:
                        await send(session.status())
                elif kind == "ping":
                    await send({"type": "pong"})
                else:
                    await send({"type": "error", "message": f"unknown message type: {kind}"})
        except WebSocketDisconnect:
            pass
        finally:  # browser closed or reloaded: never leave a run child running (the session survives for reattach)
            session.clients.discard(send)
            if task and not task.done():  # only the run THIS socket started: another tab of the same project keeps its own run
                runner.stop()
            if task:
                await asyncio.gather(task, return_exceptions=True)

    @app.websocket("/ws/term")  # Phase 7b: the user's own shell (same trust level as Run), token + Host/Origin like /ws
    async def ws_term(ws: WebSocket):
        if not trusted(ws.headers) or not authed(ws.query_params.get("token", "")):
            await ws.close(code=1008)
            return
        ctx = await ws_ctx(ws)
        if ctx is None:
            return
        pid = project_of(ws)
        await ws.accept()
        q = ws.query_params
        try:
            p = term.Pty(ctx.workspace if pid else ROOT, int(q.get("cols") or 100), int(q.get("rows") or 30))
        except (OSError, ValueError, ImportError) as e:
            await ws.send_json({"type": "error", "message": f"Cannot start the terminal: {e}"})
            await ws.close()
            return
        terms.add(p)
        if pid:
            term_owner[p] = pid

        async def pump():
            while (data := await p.read()) is not None:
                await ws.send_json({"type": "output", "data": data})
            await ws.send_json({"type": "exit", "code": p.code})

        out = asyncio.create_task(pump())
        try:
            while True:
                m = await ws.receive_json()
                if not isinstance(m, dict):
                    continue
                if m.get("type") == "input" and isinstance(m.get("data"), str):
                    p.write(m["data"])
                elif m.get("type") == "resize":
                    p.resize(int(m.get("cols") or 100), int(m.get("rows") or 30))
        except (WebSocketDisconnect, ValueError, TypeError, RuntimeError):
            pass
        finally:  # tab closed / reload: kill the shell tree
            p.kill()
            terms.discard(p)
            term_owner.pop(p, None)
            out.cancel()
            await asyncio.gather(out, return_exceptions=True)

    app.mount("/static", StaticFiles(directory=frontend), name="static")
    app.mount("/vendor", StaticFiles(directory=vendor), name="vendor")
    return app


def _wait_ready(uv_server, thread, port: int, timeout: float = 15.0) -> bool:
    """Block until uvicorn is accepting connections on 127.0.0.1:<port> (or the server thread died / timeout)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end and thread.is_alive():
        if uv_server.started:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                return True
            except OSError:
                pass
        time.sleep(0.05)
    return uv_server.started


class WindowApi:
    """JS bridge for the frameless title bar (window.pywebview.api.*). Only the public methods are exposed; the window handle is kept
    in a private attribute so pywebview does not walk into it."""

    _MIN_SIZE = (900, 600)  # same as create_window(min_size=...)

    def __init__(self, projects: ProjectManager | None = None, base: str = "", token: str = "", state_file: Path | None = None) -> None:
        self._window = None
        self._max = False
        self._pm = projects  # project folder manager (set by _open_window); None = the project methods return None
        self._base = base.rstrip("/")  # "http://127.0.0.1:<port>": pop-outs may only open Qubit's own pages
        self._token = token  # handed to pop-out windows over their own bridge, never put in a URL
        self._state_file = state_file  # remembered window size / position (.qubit/window_state.json)
        self._pops: dict = {}  # pop-out key -> pywebview window
        self._down = False
        self._normal = None  # last known non-maximized bounds

    def _project(self, pid):
        """(meta, folder) of a project, or None when it is unknown / invalid / there is no manager."""
        if self._pm is None:
            return None
        try:
            return self._pm.get(pid)
        except ProjectError:
            return None

    def _bind(self, window) -> None:
        self._window = window

    def minimize(self) -> None:
        if self._window is not None:
            self._window.minimize()

    def is_maximized(self) -> bool:
        native = getattr(self._window, "native", None)  # WinForms form: also notices Win+Up / edge snapping, which we did not trigger ourselves
        if native is not None:
            try:
                self._max = str(native.WindowState).endswith("Maximized")
            except Exception:
                pass  # other GUI backend / cross-thread refusal: keep the flag we maintain
        return self._max

    def toggle_maximize(self) -> bool:
        """Maximize, or restore when already maximized. Returns the new state (True = maximized)."""
        if self._window is None:
            return False
        if self.is_maximized():
            self._window.restore()
            self._max = False
        else:
            self._remember_normal()
            self._fit_work_area()
            self._window.maximize()
            self._max = True
        return self._max

    def _fit_work_area(self) -> None:
        """A borderless WinForms window maximizes over the taskbar: limit it to the monitor's work area first (no-op elsewhere)."""
        native = getattr(self._window, "native", None)
        if native is None or sys.platform != "win32":
            return
        try:
            from System.Drawing import Rectangle  # pythonnet, only present with the WinForms backend
            from System.Windows.Forms import Screen
            scr = Screen.FromControl(native)
            wa, b = scr.WorkingArea, scr.Bounds
            native.MaximizedBounds = Rectangle(wa.X - b.X, wa.Y - b.Y, wa.Width, wa.Height)  # relative to the monitor
        except Exception:
            pass

    def _remember_normal(self) -> None:
        try:
            w = self._window
            if w is not None and not self._max:
                self._normal = {"x": int(w.x), "y": int(w.y), "width": int(w.width), "height": int(w.height)}
        except Exception:
            pass

    def get_bounds(self) -> dict | None:
        """Window position and size in the units move() / resize() take; the page's edge handles resize through this."""
        w = self._window
        if w is None:
            return None
        try:
            return {"x": int(w.x), "y": int(w.y), "width": int(w.width), "height": int(w.height)}
        except Exception:
            return None

    def set_bounds(self, x: int, y: int, width: int, height: int) -> bool:
        """Move + resize (never below the minimum size). Ignored while maximized."""
        w = self._window
        if w is None or self.is_maximized():
            return False
        try:
            x, y, width, height = int(x), int(y), max(self._MIN_SIZE[0], int(width)), max(self._MIN_SIZE[1], int(height))
            w.resize(width, height)
            w.move(x, y)
            return True
        except Exception:
            return False

    # ---- pop-out windows (Output): real pywebview windows, never the system browser ----
    def open_popout(self, url: str, title: str = "Qubit", width: int = 980, height: int = 760) -> bool:
        """Open one of Qubit's own /static/*.html pages in a second app window. url may be relative; only ?project=<id> is kept. False = refused / failed."""
        if self._window is None or not self._base or self._down:
            return False
        try:
            u = urlparse(urljoin(self._base + "/", str(url)))
            if f"{u.scheme}://{u.netloc}" != self._base or not u.path.startswith("/static/") or not u.path.endswith(".html") or ".." in u.path:
                return False
            pid = (parse_qs(u.query).get("project") or [""])[0]
            if pid and self._project(pid) is None:
                return False
            target = self._base + u.path + (("?" + urlencode({"project": pid})) if pid else "")
            old = self._pops.get(target)
            if old is not None:
                try:
                    old.show()  # already open: bring it forward instead of a second copy
                    return True
                except Exception:
                    self._pops.pop(target, None)
            import webview
            pop = _PopApi(self)
            win = webview.create_window(str(title)[:80] or "Qubit", target, width=max(480, min(int(width), 3000)), height=max(320, min(int(height), 2400)),
                                        min_size=(480, 320), resizable=True, js_api=pop)  # storage_path / private_mode are start()-wide: same profile as the main window
            pop._window = win
            self._pops[target] = win
            try:
                win.events.closed += lambda *_: self._pops.pop(target, None)
            except Exception:
                pass
            return True
        except Exception:
            return False

    def popout_open(self) -> bool:
        """True while at least one pop-out window is open (the page polls this to bring the Output panel back)."""
        return bool(self._pops)

    # ---- remembered size / position ----
    def _load_state(self) -> dict | None:
        try:
            d = json.loads(self._state_file.read_text("utf-8")) if self._state_file else None
        except (OSError, ValueError):
            return None
        return d if isinstance(d, dict) else None

    def _save_state(self) -> None:
        if not self._state_file or self._window is None:
            return
        try:
            self.is_maximized()
            b = self._normal if self._max and self._normal else self.get_bounds()
            if not b:
                return
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._state_file.with_name(self._state_file.name + ".tmp")
            tmp.write_text(json.dumps({**b, "maximized": bool(self._max)}), "utf-8")
            os.replace(tmp, self._state_file)
        except Exception:
            pass

    def _restore_state(self) -> None:
        """Called once the window is shown: reapply the saved size / position when it still fits a visible screen."""
        st, w = self._load_state(), self._window
        if not st or w is None:
            return
        try:
            width, height = int(st["width"]), int(st["height"])
            x, y = int(st["x"]), int(st["y"])
        except (KeyError, TypeError, ValueError):
            return
        screens = []
        try:
            import webview
            screens = [(int(s.x), int(s.y), int(s.width), int(s.height)) for s in getattr(webview, "screens", [])]
        except Exception:
            pass
        if screens:
            if not any(sx <= x + 80 < sx + sw and sy <= y + 10 < sy + sh for sx, sy, sw, sh in screens):
                x = y = None  # off screen (monitor unplugged): keep the default position
            big = max(screens, key=lambda s: s[2] * s[3])
            width, height = min(width, big[2]), min(height, big[3])
        width, height = max(self._MIN_SIZE[0], width), max(self._MIN_SIZE[1], height)
        try:
            before = int(w.width)
            w.resize(width, height)
            got = int(w.width)
            if before and got and abs(got - width) > 3:  # resize() and width disagree on units (DPI scaling): correct once
                w.resize(max(self._MIN_SIZE[0], round(width * width / got)), max(self._MIN_SIZE[1], round(height * width / got)))
            if x is not None:
                w.move(x, y)
            self._normal = {"x": x if x is not None else int(w.x), "y": y if y is not None else int(w.y), "width": width, "height": height}
            if st.get("maximized"):
                self._fit_work_area()
                w.maximize()
                self._max = True
        except Exception:
            pass

    def _shutdown(self) -> None:
        """Main window is going away: remember its bounds, close every pop-out (idempotent)."""
        if self._down:
            return
        self._save_state()
        self._down = True
        for w in list(self._pops.values()):
            try:
                w.destroy()
            except Exception:
                pass
        self._pops.clear()

    def pick_folder(self) -> str | None:
        """Native folder chooser; returns the chosen path or None when cancelled / unavailable."""
        if self._window is None:
            return None
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)  # pywebview >= 5.3 enum; older: webview.FOLDER_DIALOG
        if kind is None:
            kind = webview.FOLDER_DIALOG
        try:
            res = self._window.create_file_dialog(kind)
        except Exception:
            return None
        if not res:
            return None
        return str(res if isinstance(res, str) else res[0])

    def get_project_path(self, pid: str) -> str | None:
        """Absolute path of the project folder (None when the project does not exist)."""
        found = self._project(pid)
        return None if found is None else str(found[1])

    def reveal_project(self, pid: str) -> bool:
        """Open the project folder in Explorer / Finder / the file manager. False when it does not exist or cannot be opened."""
        found = self._project(pid)
        if found is None:
            return False
        try:
            reveal(found[1])
        except OSError:
            return False
        return True

    def _save_zip(self, filename: str, write) -> str | None:
        """Save dialog for ``filename``; ``write(file)`` fills the chosen path. Returns the path, or None when cancelled / unavailable."""
        if self._window is None:
            return None
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "SAVE", None)  # pywebview >= 5.3 enum; older: webview.SAVE_DIALOG
        if kind is None:
            kind = webview.SAVE_DIALOG
        try:
            res = self._window.create_file_dialog(kind, save_filename=filename, file_types=("Zip archive (*.zip)",))
        except Exception:
            return None
        if not res:
            return None
        path = Path(res if isinstance(res, str) else res[0])
        if path.suffix.lower() != ".zip":
            path = path.with_name(path.name + ".zip")
        try:
            with open(path, "wb") as f:
                write(f)
        except (OSError, ProjectError) as e:
            try:
                path.unlink()  # no half-written archive left behind
            except OSError:
                pass
            raise RuntimeError(f"Cannot save the zip: {getattr(e, 'strerror', None) or getattr(e, 'message', None) or e}") from e
        return str(path)

    def save_project_zip(self, pid: str) -> str | None:
        """Ask where to save "<name>.zip", write the project export there; returns the path, or None when cancelled / unavailable."""
        found = self._project(pid)
        if found is None or self._window is None:
            return None
        return self._save_zip(zip_filename(found[0]["name"], pid)[1], lambda f: self._pm.write_zip(pid, f))

    def save_bulk_zip(self, ids) -> str | None:
        """Like save_project_zip for several projects: ONE zip, each project a top-level folder. None when cancelled / nothing to export."""
        if self._pm is None or self._window is None or not isinstance(ids, (list, tuple)) or not 0 < len(ids) <= MAX_BULK:
            return None
        ids = [i for i in ids if isinstance(i, str)]
        if not any(self._project(i) for i in ids):
            return None
        return self._save_zip(zip_filename("qubit-projects")[1], lambda f: self._pm.write_bulk_zip(ids, f))

    def close(self) -> None:
        """destroy() ends webview.start(); serve() then runs the normal shutdown (stop children, uvicorn lifespan)."""
        self._shutdown()
        if self._window is not None:
            self._window.destroy()


class _PopApi:
    """Bridge of a pop-out window: it can fetch the session token and close itself, nothing else."""

    def __init__(self, owner: WindowApi) -> None:
        self._owner = owner
        self._window = None

    def get_token(self) -> str:
        return self._owner._token

    def close(self) -> None:
        if self._window is not None:
            self._window.destroy()


def _open_window(url: str, projects: ProjectManager | None = None) -> bool:
    """Show Qubit in a native pywebview window; blocks until the window is closed. False = no GUI available (caller falls back).
    The window is frameless (the page draws its own title bar); QUBIT_NATIVE_FRAME=1 restores the native frame."""
    try:
        import webview
    except Exception as e:  # ImportError, or a GUI backend that fails while importing
        print(f"Desktop window unavailable (pywebview: {e}). Falling back to your web browser.", flush=True)
        return False
    try:
        store = ROOT / ".qubit" / "webview"  # fixed profile dir: localStorage (theme/tabs/layout) survives restarts
        store.mkdir(parents=True, exist_ok=True)
        native = os.environ.get("QUBIT_NATIVE_FRAME") == "1"
        pu = urlparse(url)
        api = None if native else WindowApi(projects, f"{pu.scheme}://{pu.netloc}", (parse_qs(pu.query).get("t") or [""])[0], ROOT / ".qubit" / "window_state.json")  # no bridge with the native frame: the page then keeps its own window buttons hidden
        win = webview.create_window("Qubit", url, width=1440, height=900, min_size=(900, 600), resizable=True,
                                    frameless=not native, easy_drag=False, js_api=api)
        if api is not None:
            api._bind(win)
            try:  # remembered size / position; closing the main window closes the pop-outs too
                win.events.shown += lambda *_: api._restore_state()
                win.events.closing += lambda *_: api._shutdown()
            except Exception:
                pass
        webview.start(private_mode=False, storage_path=str(store))
        if api is not None:
            api._shutdown()  # idempotent; also covers a backend that fires no closing event
        return True
    except Exception as e:  # headless box, missing WebView2/GTK/Qt runtime, ...
        print(f"Could not start the desktop window ({type(e).__name__}: {e}). Falling back to your web browser.", flush=True)
        return False


def serve(port: int = 0, open_browser: bool = True, workspace: Path = WORKSPACE, use_browser: bool = False) -> None:
    token = secrets.token_urlsafe(24)
    sock = None
    for p in (port or 8765, 0):  # preferred port first, else any free port
        s = socket.socket()
        if os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", p))
            sock = s
            break
        except OSError:
            s.close()
    if sock is None:
        sys.exit("ERROR: cannot bind any port on 127.0.0.1")
    sock.listen(128)  # listening before the window/browser opens: early connections queue instead of failing
    port = sock.getsockname()[1]
    app = create_app(workspace, token, port)
    kill_children_on_exit()
    if hasattr(signal, "SIGHUP"):  # terminal closed: kill the running child, then exit
        signal.signal(signal.SIGHUP, lambda *_: (app.state.stop_all(), os._exit(0)))
    url = f"http://127.0.0.1:{port}/?t={token}"
    print(f"Qubit {__version__} running at {url}\nPress Ctrl+C to stop.", flush=True)

    uv_server = uvicorn.Server(uvicorn.Config(app, log_level="warning", ws_max_size=1_000_000, server_header=False))
    thread = threading.Thread(target=uv_server.run, kwargs={"sockets": [sock]}, name="qubit-uvicorn", daemon=True)
    thread.start()
    try:
        if not _wait_ready(uv_server, thread, port):
            sys.exit("ERROR: the Qubit server did not start")
        if open_browser:
            if use_browser or not _open_window(url, app.state.projects):
                webbrowser.open(url)
                while thread.is_alive():  # browser mode: serve until Ctrl+C
                    thread.join(0.5)
        else:
            while thread.is_alive():  # --no-browser: just serve until Ctrl+C
                thread.join(0.5)
    except KeyboardInterrupt:
        pass
    finally:  # window closed / Ctrl+C: stop children, then let uvicorn run its lifespan shutdown (also kills terminals)
        uv_server.should_exit = True
        try:
            app.state.stop_all()  # the legacy runner / session and those of every project
        except Exception:
            pass
        thread.join(5)
        sock.close()
