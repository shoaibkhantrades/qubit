"""Project folder manager: one sub-folder of ``projects/`` per project, each a self-contained workspace.

Every project folder holds a ``.qubit_project.json`` (``{id, name, created_at, updated_at}``). The folder name IS the
project id and never changes; renaming only changes the display ``name``. Client-supplied ids are validated against a
strict pattern and then guarded against symlinks / junctions / path escapes, like ``paths.safe_path`` does for files.
"""
from __future__ import annotations  # the `list` method below would otherwise shadow the builtin in later annotations

import fnmatch, json, os, re, secrets, shutil, stat, threading, unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

META = ".qubit_project.json"
STARTER = "import qb\n"
NEW_STARTER = (  # seeded into a project created without a name ("New Project")
    "# Welcome to Qubit! This is main.py: press Run to execute it.\n"
    "# Add more .py files next to it from the file tree.\n"
    "# `qb` is available in every Qubit project.\n"
    "import qb\n"
    "\n"
    'print("Hello from Qubit!")\n'
)
DEFAULT_NAME = "New Project"
IMPORT_IGNORE = (".git", ".venv", "venv", "__pycache__", "node_modules", ".qubit", "*.pyc", "*.parquet", "*.npy")
IMPORT_MAX_FILES = 50_000
IMPORT_DEFAULT_MB = 500
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
MAX_ID, MAX_NAME, MAX_OPEN = 48, 80, 1000
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}  # Windows device names
_KEYS = ("id", "name", "created_at", "updated_at")


class ProjectError(Exception):
    """A project operation failed; ``status`` is the HTTP status to report (400 bad input, 404 missing, 409 conflict)."""

    def __init__(self, status: int, message: str = ""):
        super().__init__(message)
        self.status, self.message = status, message


def valid_id(pid) -> bool:
    return isinstance(pid, str) and ID_RE.fullmatch(pid) is not None


def check_id(pid) -> str:
    if not valid_id(pid):
        raise ProjectError(400, "invalid project id")
    return pid


def slugify(name: str, taken=()) -> str:
    """Any project name -> clean ``[a-z0-9_-]`` id (fallback ``project``); appends ``-2``, ``-3``, ... while it is in ``taken``."""
    text = unicodedata.normalize("NFKD", name if isinstance(name, str) else "")
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    base = re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9_-]+", "-", text)).strip("-_")[:MAX_ID].strip("-_")
    if not base:
        base = "project"
    elif base in _RESERVED:
        base += "-project"
    used = {str(t).lower() for t in taken}  # lower-case: Windows/macOS folders are case-insensitive
    if base not in used:
        return base
    n = 2
    while True:
        suffix = f"-{n}"
        cand = base[:MAX_ID - len(suffix)].rstrip("-_") + suffix
        if cand not in used:
            return cand
        n += 1


def _now(after: str = "") -> str:
    """Current UTC time as ISO text, forced to be strictly later than ``after``: the Windows clock can repeat a value,
    and equal timestamps would lose creation order / "was it modified" information."""
    now = datetime.now(timezone.utc)
    try:
        prev = datetime.fromisoformat(after) if after else None
        if prev is not None and prev.tzinfo is None:
            prev = prev.replace(tzinfo=timezone.utc)
    except ValueError:
        prev = None
    if prev is not None and now <= prev:
        now = prev + timedelta(microseconds=1)
    return now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _ts_ok(v) -> bool:
    if not isinstance(v, str):
        return False
    try:
        datetime.fromisoformat(v)
        return True
    except ValueError:
        return False


def _clean_name(name) -> str:
    if not isinstance(name, str):
        raise ProjectError(400, "project name must be text")
    name = name.strip()
    if not name:
        raise ProjectError(400, "project name is empty")
    if len(name) > MAX_NAME:
        raise ProjectError(400, f"project name is longer than {MAX_NAME} characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ProjectError(400, "project name contains control characters")
    return name


@contextmanager
def _fs(action: str):
    """OS failures (permission denied, file in use on Windows, ...) become a readable 400."""
    try:
        yield
    except OSError as e:
        raise ProjectError(400, f"Cannot {action}: {e.strerror or e}") from e


def _atomic_write(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".qubit-tmp")
    try:
        tmp.write_bytes(json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8") + b"\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _force_remove(func, path, _exc) -> None:  # rmtree onexc: Windows refuses to delete read-only files
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _is_link(p: Path) -> bool:
    return p.is_symlink() or p.is_junction()


class ProjectManager:
    def __init__(self, root: Path, legacy_workspace: Path | None = None, state_file: Path | None = None):
        self.root = Path(root).resolve()
        self.legacy = Path(legacy_workspace).resolve() if legacy_workspace is not None else None
        self.state_file = Path(state_file) if state_file is not None else self.root.parent / ".qubit" / "desktop_state.json"
        self._lock = threading.RLock()

    # ---- helpers -------------------------------------------------------------------------------------------------
    def _ids(self) -> list[str]:
        """Names of the valid project folders: a well-formed id, a real directory (never a symlink / junction)."""
        try:
            with os.scandir(self.root) as it:
                return [e.name for e in it if valid_id(e.name) and e.is_dir(follow_symlinks=False) and not e.is_junction()]
        except OSError:
            return []

    def _dir(self, pid) -> Path:
        check_id(pid)
        d = self.root / pid
        if _is_link(d):
            raise ProjectError(400, "symlinks are not allowed")
        if not d.is_dir():
            raise ProjectError(404, "project not found")
        full = d.resolve()  # also catches anything that still resolves outside the projects folder
        if full.parent != self.root:
            raise ProjectError(400, "path is outside the projects folder")
        return full

    def _new_meta(self, pid: str, name: str, after: str = "") -> dict:
        now = _now(after)
        return {"id": pid, "name": name, "created_at": now, "updated_at": now}

    def _read_meta(self, d: Path, pid: str) -> dict:
        """Read ``.qubit_project.json``; a missing / corrupt / hand-edited file is repaired (the folder name is the truth)."""
        try:
            raw = json.loads((d / META).read_text("utf-8"))
        except (OSError, ValueError):
            raw = None
        raw = raw if isinstance(raw, dict) else {}
        name = raw.get("name")
        if not (isinstance(name, str) and name.strip() and len(name.strip()) <= MAX_NAME):
            name = "Default" if pid == "default" else pid
        try:
            fallback = datetime.fromtimestamp(d.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        except OSError:
            fallback = _now()
        created = raw.get("created_at") if _ts_ok(raw.get("created_at")) else fallback
        updated = raw.get("updated_at") if _ts_ok(raw.get("updated_at")) else created
        meta = {"id": pid, "name": name.strip(), "created_at": created, "updated_at": updated}
        if {k: raw.get(k) for k in _KEYS} != meta:
            try:
                _atomic_write(d / META, meta)
            except OSError:
                pass  # read-only folder: still usable with the in-memory metadata
        return meta

    def _write_meta(self, d: Path, meta: dict) -> None:
        _atomic_write(d / META, {k: meta[k] for k in _KEYS})

    # ---- startup -------------------------------------------------------------------------------------------------
    def ensure_default(self) -> None:
        """Make sure ``root`` exists and holds at least one project; on the very first start create ``default``.

        The legacy workspace (if it has files) is copied into ``default`` exactly once and is never modified or deleted.
        """
        with self._lock, _fs("prepare the projects folder"):
            self.root.mkdir(parents=True, exist_ok=True)
            for n in os.listdir(self.root):  # leftovers of an interrupted seed / delete
                if n == ".default.qubit-tmp" or n.startswith(".deleted-"):
                    shutil.rmtree(self.root / n, ignore_errors=True)
            if self._ids():
                return
            pid = slugify("default", os.listdir(self.root))  # "default" unless a stray file/link already uses the name
            tmp = self.root / ".default.qubit-tmp"  # built aside, then renamed: a crash never leaves a half-seeded project
            try:
                tmp.mkdir()
                if not self._seed(tmp):
                    (tmp / "main.py").write_bytes(STARTER.encode("utf-8"))
                self._write_meta(tmp, self._new_meta(pid, "Default"))
                os.replace(tmp, self.root / pid)
            except BaseException:
                shutil.rmtree(tmp, ignore_errors=True)
                raise

    def _seed(self, dst: Path) -> int:
        """Copy the legacy workspace into ``dst`` (skips caches, temp files, symlinks, junctions); returns the file count."""
        src = self.legacy
        if src is None or src == self.root or not src.is_dir():
            return 0

        def walk(s: Path, d: Path, top: bool) -> int:
            n = 0
            with os.scandir(s) as it:
                entries = sorted(it, key=lambda e: e.name)
            for e in entries:
                if (e.name == "__pycache__" or e.name.endswith(".qubit-tmp") or (top and e.name in (".gitkeep", META))
                        or e.is_symlink() or e.is_junction()):
                    continue
                p = Path(e.path)
                if e.is_dir(follow_symlinks=False):
                    if p.resolve() == self.root:  # projects folder nested inside the workspace: never copy it into itself
                        continue
                    (d / e.name).mkdir()
                    n += walk(p, d / e.name, False)
                elif e.is_file(follow_symlinks=False):
                    shutil.copy2(p, d / e.name)
                    n += 1
            return n

        return walk(src, dst, True)

    # ---- projects ------------------------------------------------------------------------------------------------
    def list(self) -> list[dict]:
        with self._lock:
            out = []
            for pid in self._ids():
                try:
                    out.append(self._read_meta(self.root / pid, pid))
                except OSError:
                    continue  # unreadable folder: skip it instead of failing the whole list
        out.sort(key=lambda m: (m["id"] != "default", m["created_at"], m["id"]))
        return out

    def get(self, pid: str) -> tuple[dict, Path]:
        with self._lock:
            d = self._dir(pid)
            with _fs("read the project"):
                return self._read_meta(d, pid), d

    def _unique_name(self, base: str) -> str:
        """``base``, or ``base 2`` / ``base 3`` ... when a project already has that display name (case-insensitive)."""
        base = base.strip()[:MAX_NAME].strip() or DEFAULT_NAME
        used = {m["name"].lower() for m in self.list()}
        name, n = base, 2
        while name.lower() in used:
            suffix = f" {n}"
            name, n = base[:MAX_NAME - len(suffix)].rstrip() + suffix, n + 1
        return name

    def _claim_id(self, name: str) -> str:
        return slugify(name, set(os.listdir(self.root)))

    def create(self, name: str | None = None) -> dict:
        """New project with a single ``main.py``. ``name=None`` picks "New Project" / "New Project 2" / ... and seeds the qb starter."""
        auto = name is None
        name = None if auto else _clean_name(name)
        with self._lock, _fs("create the project"):
            self.root.mkdir(parents=True, exist_ok=True)
            if auto:
                name = self._unique_name(DEFAULT_NAME)
            latest = max((m["created_at"] for m in self.list()), default="")  # before mkdir: the new folder must not be listed yet
            taken = set(os.listdir(self.root))
            while True:
                pid = slugify(name, taken)
                d = self.root / pid
                try:
                    d.mkdir()
                    break
                except FileExistsError:
                    taken.add(pid)
            try:
                (d / "main.py").write_bytes((NEW_STARTER if auto else STARTER).encode("utf-8"))
                meta = self._new_meta(pid, name, latest)
                self._write_meta(d, meta)
            except BaseException:
                shutil.rmtree(d, ignore_errors=True)
                raise
            return meta

    # ---- import ----------------------------------------------------------------------------------------------------
    @staticmethod
    def _import_limit_bytes() -> int:
        try:
            mb = float(os.environ.get("QUBIT_IMPORT_MAX_MB", IMPORT_DEFAULT_MB))
            if not mb > 0:
                raise ValueError
        except ValueError:
            mb = IMPORT_DEFAULT_MB
        return int(mb * 1024 * 1024)

    @staticmethod
    def _import_skip(parent: Path, top: Path, name: str) -> bool:
        """True for what an import leaves out: ignored names, the source's own project metadata, symlinks and junctions."""
        if any(fnmatch.fnmatchcase(name, pat) for pat in IMPORT_IGNORE):
            return True
        if parent == top and name == META:
            return True
        return _is_link(parent / name)

    def _import_check(self, src) -> Path:
        if not isinstance(src, str) or not src.strip():
            raise ProjectError(400, "folder path is empty")
        from . import ROOT
        try:
            p = Path(src.strip()).expanduser()
            if not p.is_absolute():
                raise ProjectError(400, "folder path must be absolute")
            if not p.exists():
                raise ProjectError(400, f"folder does not exist: {p}")
            if not p.is_dir():
                raise ProjectError(400, f"not a folder: {p}")
            p = p.resolve()
        except (OSError, ValueError) as e:
            raise ProjectError(400, f"Cannot read the folder: {getattr(e, 'strerror', None) or e}") from e
        root, app_root = self.root, Path(ROOT).resolve()
        if p == root or root in p.parents:
            raise ProjectError(400, "this folder is already inside the Qubit projects folder")
        if p == app_root or p in app_root.parents or p in root.parents:
            raise ProjectError(400, "this folder contains Qubit itself and cannot be imported")
        return p

    def _import_measure(self, src: Path) -> None:
        """Walk what would be copied and reject over-large folders before a single byte is written."""
        limit, files, total = self._import_limit_bytes(), 0, 0

        def fail(e):
            raise e

        for cur, dirs, names in os.walk(src, onerror=fail):
            here = Path(cur)
            dirs[:] = [d for d in dirs if not self._import_skip(here, src, d)]
            for n in names:
                if self._import_skip(here, src, n):
                    continue
                files += 1
                total += (here / n).lstat().st_size
                if files > IMPORT_MAX_FILES:
                    raise ProjectError(400, f"folder has more than {IMPORT_MAX_FILES:,} files; import a smaller folder")
                if total > limit:
                    raise ProjectError(400, f"folder is larger than the import limit of {limit / 1048576:g} MB "
                                            "(ignored folders such as .git, .venv and node_modules are not counted)")

    def import_folder(self, src_path: str, name: str | None = None) -> dict:
        """Copy any folder into a new project (the source is only read). Skips caches / VCS / env folders and big data files."""
        src = self._import_check(src_path)
        name = None if name is None else _clean_name(name)
        with self._lock, _fs("import the folder"):
            self.root.mkdir(parents=True, exist_ok=True)
            self._import_measure(src)
            name = name if name is not None else self._unique_name(src.name or "Imported Project")
            latest = max((m["created_at"] for m in self.list()), default="")
            pid = self._claim_id(name)
            tmp, dest = self.root / f".import-{secrets.token_hex(4)}.qubit-tmp", self.root / pid
            try:
                shutil.copytree(src, tmp, symlinks=True,
                                ignore=lambda cur, names: [n for n in names if self._import_skip(Path(cur), src, n)])
                self._write_meta(tmp, self._new_meta(pid, name, latest))  # replaces any .qubit_project.json (never copied)
                os.rename(tmp, dest)  # fails if something took the id meanwhile; never overwrites
            except BaseException:
                if os.path.lexists(tmp):  # remove the half-copied destination
                    try:
                        shutil.rmtree(tmp, onexc=_force_remove)
                    except OSError:
                        pass
                raise
            return self._read_meta(dest, pid)

    def rename(self, pid: str, name: str) -> dict:
        check_id(pid)
        name = _clean_name(name)
        with self._lock, _fs("rename the project"):
            meta, d = self.get(pid)
            meta["name"], meta["updated_at"] = name, _now(meta["updated_at"])
            self._write_meta(d, meta)  # the folder (= id) is untouched
            return meta

    def delete(self, pid: str) -> None:
        with self._lock:
            d = self._dir(pid)
            if len(self._ids()) <= 1:
                raise ProjectError(400, "cannot delete the last project")
            with _fs("delete the project"):
                tomb = self.root / f".deleted-{pid}-{secrets.token_hex(4)}"
                os.rename(d, tomb)  # atomic; fails cleanly if Windows has the folder in use, and the project is gone at once
                try:
                    shutil.rmtree(tomb, onexc=_force_remove)  # 3.12 rmtree never follows junctions/symlinks
                except OSError:
                    pass  # leftovers are swept by ensure_default on the next start

    # ---- desktop state (open project tabs + active one) ----------------------------------------------------------------
    def _normalize(self, open_ids, active) -> dict:
        order = [m["id"] for m in self.list()]
        if not order:
            return {"open": [], "active": None}
        valid, seen, opened = set(order), set(), []
        for i in open_ids if isinstance(open_ids, (list, tuple)) else ():
            if isinstance(i, str) and i in valid and i not in seen:
                seen.add(i)
                opened.append(i)
        if not opened:
            opened = [order[0]]  # nothing (valid) open: the first project
        act = active if isinstance(active, str) and active in valid else None
        if act is None:
            act = opened[0]
        elif act not in opened:
            opened.append(act)  # the active project is always an open one
        return {"open": opened, "active": act}

    def get_state(self) -> dict:
        with self._lock:
            try:
                raw = json.loads(self.state_file.read_text("utf-8"))
            except (OSError, ValueError):
                raw = None
            raw = raw if isinstance(raw, dict) else {}
            return self._normalize(raw.get("open"), raw.get("active"))

    def save_state(self, open_ids: list[str], active_id: str | None) -> dict:
        if not isinstance(open_ids, (list, tuple)) or len(open_ids) > MAX_OPEN:
            raise ProjectError(400, "invalid open projects")
        if active_id is not None and not isinstance(active_id, str):
            raise ProjectError(400, "invalid active project")
        with self._lock, _fs("save the project state"):
            state = self._normalize(open_ids, active_id)
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write(self.state_file, state)
            return state
