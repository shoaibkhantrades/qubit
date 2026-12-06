"""Run a user .py file in a subprocess, stream output, kill the whole process tree on stop."""
import asyncio, atexit, codecs, os, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path

from . import DATA, ROOT
from .results import RunStore, error_item, follow

WIN = os.name == "nt"


SPAWN = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if WIN
         else {"start_new_session": True})  # own process group => killable as a tree, no console window


def child_env(run_dir: Path) -> dict:
    """Environment of a run child (fresh Run and the session process share it)."""
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
           "FORCE_COLOR": "1", "QB_RUN_DIR": str(run_dir), "QB_DATA_DIR": str(DATA),
           "PYTHONPATH": os.pathsep.join(filter(None, [str(ROOT), os.environ.get("PYTHONPATH")]))}
    env.setdefault("NUMBA_CACHE_DIR", str(ROOT / ".qubit" / "numba"))  # compiled kernels survive between runs
    env.setdefault("NUMBA_NUM_THREADS", str(max(1, (os.cpu_count() or 2) - 1)))  # leave one core for the UI / server
    return env


def kill_tree(p) -> None:
    """Kill a child started with SPAWN and everything it started."""
    try:
        if WIN:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        p.kill()


class Runner:
    def __init__(self, workspace: Path, python: str = sys.executable, runs: RunStore | None = None):
        self.workspace, self.python, self.proc, self.stopped, self.run_id = workspace, python, None, False, None
        if runs is None:  # standalone/tests: throw-away store, removed at exit
            tmp = tempfile.mkdtemp(prefix="qubit-runs-")
            atexit.register(shutil.rmtree, tmp, True)
            runs = RunStore(Path(tmp))
        self.runs = runs
        atexit.register(self.stop)

    @property
    def busy(self) -> bool:
        return self.proc is not None

    async def run(self, script: Path, send) -> None:
        """Run script; `send` is an async callable taking a message dict. Returns after the exit message."""
        if self.busy:
            raise RuntimeError("a run is already in progress")
        rel = script.relative_to(self.workspace).as_posix()
        run_id, run_dir = self.runs.new(rel)
        self.run_id, err = run_id, ""  # persistent .qubit/runs/<id>/ = QB_RUN_DIR (meta.json, items.jsonl, data/)
        env, kw = child_env(run_dir), SPAWN
        self.stopped, t0 = False, time.monotonic()
        try:
            self.proc = proc = subprocess.Popen([self.python, str(script)], cwd=self.workspace, env=env,
                                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                                stderr=subprocess.PIPE, **kw)
        except OSError as e:
            shutil.rmtree(run_dir, ignore_errors=True)
            await send({"type": "error", "message": f"Cannot start Python: {e}"})
            return
        loop = asyncio.get_running_loop()

        mid = {"stdout": False, "stderr": False}
        line_done = {"stdout": asyncio.Event(), "stderr": asyncio.Event()}
        line_done["stdout"].set()
        line_done["stderr"].set()

        async def pump(stream, name):
            nonlocal err
            other = "stderr" if name == "stdout" else "stdout"
            dec = codecs.getincrementaldecoder("utf-8")("replace")
            try:
                while True:
                    chunk = await loop.run_in_executor(None, stream.read1, 65536)
                    text = dec.decode(chunk, final=not chunk)
                    if text:
                        if mid[other]:  # let the other stream finish a partial line (e.g. unbuffered print() before \r\n)
                            try:
                                await asyncio.wait_for(line_done[other].wait(), 0.05)
                            except asyncio.TimeoutError:
                                pass
                        if not text.endswith(("\n", "\r")):
                            mid[name] = True
                            line_done[name].clear()
                        if name == "stderr":
                            err = (err + text)[-8000:]
                        await send({"type": "output", "stream": name, "data": text})
                        if text.endswith(("\n", "\r")) and mid[name]:
                            mid[name] = False
                            line_done[name].set()
                    if not chunk:
                        return
            finally:
                mid[name] = False
                line_done[name].set()

        try:
            await send({"type": "started", "path": rel, "run": run_id})
            await send({"type": "clear"})
            done = asyncio.Event()
            tail = asyncio.create_task(follow(run_dir, send, done))
            await asyncio.gather(pump(proc.stdout, "stdout"), pump(proc.stderr, "stderr"))
            code = await loop.run_in_executor(None, proc.wait)
            if code != 0 and not self.stopped:
                error_item(run_dir, err, code)  # before the final drain, so the card streams like any item
            done.set()
            await tail  # final drain: every item written before exit reaches the client before `exit`
            secs = round(time.monotonic() - t0, 2)
            self.runs.finish(run_id, secs, code, self.stopped)
            await send({"type": "exit", "code": code, "seconds": secs, "stopped": self.stopped, "run": run_id})
        finally:
            self.stop()
            self.proc = self.run_id = None

    def stop(self) -> bool:
        p = self.proc
        if p is None or p.poll() is not None:
            return False
        self.stopped = True
        kill_tree(p)
        return True


def kill_children_on_exit() -> None:
    """Windows: put this process in a kill-on-close Job Object so children die even if the server is killed."""
    if not WIN:
        return
    try:
        import ctypes as C
        from ctypes import wintypes as W

        class Basic(C.Structure):
            _fields_ = [("PerProcessUserTimeLimit", C.c_int64), ("PerJobUserTimeLimit", C.c_int64),
                        ("LimitFlags", W.DWORD), ("MinimumWorkingSetSize", C.c_size_t),
                        ("MaximumWorkingSetSize", C.c_size_t), ("ActiveProcessLimit", W.DWORD),
                        ("Affinity", C.c_size_t), ("PriorityClass", W.DWORD), ("SchedulingClass", W.DWORD)]

        class IO(C.Structure):
            _fields_ = [(n, C.c_uint64) for n in ("r_ops", "w_ops", "o_ops", "r_bytes", "w_bytes", "o_bytes")]

        class Ext(C.Structure):
            _fields_ = [("Basic", Basic), ("Io", IO), ("ProcessMemoryLimit", C.c_size_t),
                        ("JobMemoryLimit", C.c_size_t), ("PeakProcessMemoryUsed", C.c_size_t),
                        ("PeakJobMemoryUsed", C.c_size_t)]

        k = C.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = W.HANDLE
        k.GetCurrentProcess.restype = W.HANDLE
        k.SetInformationJobObject.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD]
        k.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
        job = k.CreateJobObjectW(None, None)
        info = Ext()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k.SetInformationJobObject(job, 9, C.byref(info), C.sizeof(info))  # 9 = ExtendedLimitInformation
        k.AssignProcessToJobObject(job, k.GetCurrentProcess())
        globals()["_JOB"] = job  # keep the handle open for the life of the process
    except Exception:
        pass  # best effort; atexit + WebSocket-close handling still apply
