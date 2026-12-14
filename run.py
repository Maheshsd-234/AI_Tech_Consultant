"""One-command launcher for all three connected AI Tech Consultant services:
  - Task 1: Knowledge Brain API (Python / FastAPI)      -> http://127.0.0.1:8001
  - Task 3: Meeting to Scope API (Python / FastAPI)     -> http://127.0.0.1:8002
  - Task 2: Inbox Agent + Unified Web UI (Next.js / TS) -> http://0.0.0.0:$PORT (default 3000)

Usage:
    python run.py           # local dev mode
    python run.py --prod    # production mode (used by Dockerfile / Render / Railway)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _load_dotenv() -> dict[str, str]:
    env = os.environ.copy()
    dotenv = ROOT / ".env"
    if dotenv.is_file():
        for raw in dotenv.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                v = v[1:-1]
            if k:
                env.setdefault(k, v)
    return env


def _python_exe(task_dir: Path) -> str:
    win = task_dir / ".venv" / "Scripts" / "python.exe"
    posix = task_dir / ".venv" / "bin" / "python"
    if win.is_file():
        return str(win)
    if posix.is_file():
        return str(posix)
    return sys.executable


def main() -> None:
    prod = "--prod" in sys.argv
    env = _load_dotenv()
    kb_port = env.get("KB_API_PORT", "8001")
    scope_port = env.get("SCOPE_API_PORT", "8002")
    ui_port = env.get("PORT", "3000")
    ui_host = "0.0.0.0" if prod else "127.0.0.1"

    t1_dir = ROOT / "task1-knowledge-brain"
    t2_dir = ROOT / "task2-inbox-agent"
    t3_dir = ROOT / "task3-meeting-to-scope"

    procs: list[tuple[str, subprocess.Popen]] = []
    try:
        print(f"[1/3] Starting Task 1 (Knowledge Brain API) on http://127.0.0.1:{kb_port} ...")
        p1 = subprocess.Popen(
            [_python_exe(t1_dir), "-m", "uvicorn", "knowledge_brain.api.app:app", "--host", "127.0.0.1", "--port", kb_port],
            cwd=str(t1_dir),
            env=env,
        )
        procs.append(("task1-knowledge-brain", p1))

        print(f"[2/3] Starting Task 3 (Meeting to Scope API) on http://127.0.0.1:{scope_port} ...")
        p3 = subprocess.Popen(
            [_python_exe(t3_dir), "-m", "uvicorn", "meeting_scope.api.app:app", "--host", "127.0.0.1", "--port", scope_port],
            cwd=str(t3_dir),
            env=env,
        )
        procs.append(("task3-meeting-to-scope", p3))

        npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
        next_dir = t2_dir / ".next"
        if not prod and (next_dir / "BUILD_ID").is_file():
            shutil.rmtree(next_dir, ignore_errors=True)
        next_sub = "start" if prod else "dev"
        print(f"[3/3] Starting Task 2 (Inbox Agent + Unified UI) on http://{ui_host}:{ui_port} ({next_sub}) ...")
        p2 = subprocess.Popen(
            [npm_cmd, "run", next_sub, "--", "-H", ui_host, "-p", ui_port],
            cwd=str(t2_dir),
            env=env,
        )
        procs.append(("task2-inbox-agent", p2))

        print(f"\nAll 3 services started. Open http://127.0.0.1:{ui_port} in your browser. Press Ctrl+C to stop.\n")
        while True:
            for name, p in procs:
                code = p.poll()
                if code is not None:
                    print(f"Service '{name}' exited with code {code}; shutting down remaining services.")
                    raise SystemExit(code)
            time.sleep(1.0)
    except (KeyboardInterrupt, SystemExit):
        print("\nStopping all services...")
        for _, p in procs:
            if p.poll() is None:
                p.terminate()
        for _, p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
