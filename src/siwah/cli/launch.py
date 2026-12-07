"""Lightweight interactive launcher shared by the CLI entry points."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from ..kernel.paths import write_private
from ..kernel.supervisor import (
    STATE_DATABASE_CORRUPT_EXIT,
    read_runtime,
    runtime_endpoint,
    runtime_healthy,
)
from ..paths import runtime_path, siwah_home, state_path


def _repo_tui_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "ui" / "tui"


def _tui_binary_name() -> str:
    return "siwah-tui.exe" if os.name == "nt" else "siwah-tui"


def _find_tui_binary() -> Path | None:
    candidates: list[Path] = []
    explicit = os.environ.get("SIWAH_TUI_BINARY")
    if explicit:
        candidates.append(Path(explicit).expanduser())
    home = Path(os.environ.get("SIWAH_HOME", Path.home() / ".siwah")).expanduser()
    candidates.append(home / "bin" / _tui_binary_name())
    candidates.append(Path.home() / ".siwah" / "bin" / _tui_binary_name())
    candidates.append(Path(sys.executable).parent / _tui_binary_name())
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    found = shutil.which("siwah-tui")
    if found and (candidate := Path(found)).is_file():
        return candidate
    candidate = _repo_tui_dir() / "dist" / _tui_binary_name()
    return candidate if candidate.is_file() else None


def _find_bun() -> str | None:
    for candidate in (
        shutil.which("bun"),
        str(Path.home() / ".bun" / "bin" / "bun"),
        str(Path.home() / ".bun" / "bin" / "bun.exe"),
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    for local in (Path(__file__).resolve().parents[3] / ".tools" / "bun" / "bun.exe",):
        if local.is_file():
            return str(local)
    return None


def _runtime_clients_dir() -> Path:
    return siwah_home() / "runtime-clients"


def _pid_alive(pid: int) -> bool:
    if pid <= 0 or pid == os.getpid():
        return True
    if os.name == "nt":
        try:
            result = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return result.returncode == 0 and str(pid) in result.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _active_leases(*, exclude_pid: int | None = None) -> list[Path]:
    directory = _runtime_clients_dir()
    if not directory.is_dir():
        return []
    active: list[Path] = []
    for path in directory.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            path.unlink(missing_ok=True)
            continue
        pid = data.get("pid") if isinstance(data, dict) else None
        if not isinstance(pid, int) or not _pid_alive(pid):
            path.unlink(missing_ok=True)
            continue
        if exclude_pid is None or pid != exclude_pid:
            active.append(path)
    return active


def _register_lease(server: str, *, owns_daemon: bool) -> Path:
    _active_leases()
    path = _runtime_clients_dir() / f"{os.getpid()}.json"
    write_private(
        path,
        json.dumps(
            {
                "pid": os.getpid(),
                "server": server,
                "owns_daemon": owns_daemon,
                "created": time.time(),
            }
        )
        + chr(10),
    )
    return path


def _release_lease(server: str) -> bool:
    """Release this launcher's lease and return whether the daemon can stop."""

    _active_leases()
    path = _runtime_clients_dir() / f"{os.getpid()}.json"
    owns = False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        owns = bool(data.get("owns_daemon")) if isinstance(data, dict) else False
    except (OSError, json.JSONDecodeError):
        pass
    path.unlink(missing_ok=True)
    others = _active_leases(exclude_pid=os.getpid())
    if owns and others:
        # Transfer ownership to the remaining TUI so the last one cleans up.
        try:
            data = json.loads(others[0].read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data["owns_daemon"] = True
                write_private(others[0], json.dumps(data) + chr(10))
        except (OSError, json.JSONDecodeError):
            pass
        return False
    return owns and not others


def _ensure_daemon() -> tuple[str, str, subprocess.Popen[str] | None]:
    endpoint = runtime_endpoint()
    if endpoint is not None and runtime_healthy(endpoint):
        return endpoint.server, endpoint.token, None

    daemon_log = siwah_home() / "logs" / "daemon.log"
    print("Starting siwah daemon…", flush=True)
    command = [sys.executable, "-m", "siwah", "supervise"]
    if os.name == "nt":
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=os.environ.copy(),
            text=True,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    else:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=os.environ.copy(),
            text=True,
            start_new_session=True,
        )
    for _ in range(300):
        exit_code = process.poll()
        if exit_code == STATE_DATABASE_CORRUPT_EXIT:
            from ..core.storage import CorruptStateDatabase

            raise CorruptStateDatabase(state_path())
        if exit_code is not None:
            raise RuntimeError(f"siwah daemon exited before becoming healthy. See {daemon_log}")
        endpoint = runtime_endpoint()
        if endpoint is not None and runtime_healthy(endpoint):
            return endpoint.server, endpoint.token, process
        time.sleep(0.1)
    process.terminate()
    _stop_process_tree(process)
    raise RuntimeError(f"siwah daemon did not become healthy. See {daemon_log}")


def _stop_process_tree(process: subprocess.Popen[str]) -> None:
    if os.name == "nt":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                timeout=10,
                check=False,
            )
    else:
        with contextlib.suppress(OSError):
            process.terminate()
    with contextlib.suppress(subprocess.TimeoutExpired, OSError):
        process.wait(timeout=5)


def _terminate_runtime_daemon() -> None:
    data = read_runtime()
    if data is None:
        return
    pid = data.get("pid")
    if not isinstance(pid, int) or pid == os.getpid():
        return
    if os.name == "nt":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                timeout=10,
                check=False,
            )
    else:
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)
    with contextlib.suppress(OSError):
        runtime_path().unlink()


def _promote_tui_binary() -> None:
    """Activate a staged TUI build once the previous TUI is no longer running."""

    name = _tui_binary_name()
    home = Path(os.environ.get("SIWAH_HOME", Path.home() / ".siwah")).expanduser()
    staged = home / "bin" / f"{name}.next"
    target = home / "bin" / name
    if not staged.is_file():
        return
    try:
        staged.replace(target)
    except OSError:
        # Another TUI instance may still hold the executable on Windows.
        return


def launch_tui(*, allow_all: bool = False) -> int:
    if allow_all:
        os.environ["SIWAH_PERMISSION_MODE"] = "yolo"
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(
            'The interactive TUI needs a terminal. Use `siwah run "<prompt>" --ui plain` '
            "in non-interactive environments.",
            file=sys.stderr,
        )
        return 1
    from .trust import confirm_workspace

    try:
        workspace = (
            Path(os.environ.get("SIWAH_WORKSPACE") or Path.cwd()).expanduser().resolve(strict=True)
        )
        if not workspace.is_dir():
            raise OSError("Workspace is not a directory")
        if not confirm_workspace(workspace):
            return 1
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError) as exc:
        print(f"Workspace trust check failed: {exc}", file=sys.stderr)
        return 1
    tui_dir = _repo_tui_dir()
    source = tui_dir / "src" / "index.tsx"
    daemon: subprocess.Popen[str] | None = None
    server = ""
    lease_active = False
    try:
        while True:
            _promote_tui_binary()
            binary = _find_tui_binary()
            if binary is not None:
                command = [str(binary)]
                workdir = str(workspace)
            else:
                bun = _find_bun()
                if bun is not None and source.is_file():
                    command = [bun, "--conditions=browser", str(source)]
                    workdir = str(tui_dir)
                else:
                    downloaded = False
                    download_error = ""
                    if os.environ.get("SIWAH_TUI_AUTO_DOWNLOAD", "1") != "0":
                        from ..tui_install import TuiInstallError, ensure_tui_binary

                        print("Downloading the siwah TUI for this platform…", flush=True)
                        try:
                            binary = ensure_tui_binary()
                        except TuiInstallError as exc:
                            download_error = f"\nDownload failed: {exc}"
                        else:
                            command = [str(binary)]
                            workdir = str(workspace)
                            downloaded = True
                    if not downloaded:
                        from ..update import DEFAULT_REPO

                        print(
                            "The TUI needs a compiled siwah-tui binary (or Bun with the TUI "
                            "source). Install the full source build with:\n"
                            "  curl -fsSL "
                            f"https://raw.githubusercontent.com/{DEFAULT_REPO}/main/"
                            "scripts/install/bootstrap.sh | bash\n"
                            "Or put the binary in ~/.siwah/bin/, next to the siwah executable, "
                            "or set SIWAH_TUI_BINARY. Use `siwah run ... --ui plain` when no TUI "
                            f"is available.{download_error}",
                            file=sys.stderr,
                        )
                        return 1
            try:
                server, token, daemon = _ensure_daemon()
            except RuntimeError as exc:
                print(f"Could not start the daemon: {exc}", file=sys.stderr)
                return 1
            _register_lease(server, owns_daemon=daemon is not None)
            lease_active = True
            env = os.environ.copy()
            env["SIWAH_SERVER"] = server
            env["SIWAH_TOKEN"] = token
            # Lets the TUI distinguish a launcher-owned endpoint from an
            # explicit remote SIWAH_SERVER when refreshing runtime.json.
            env["SIWAH_LAUNCHER"] = "1"
            env["SIWAH_WORKSPACE"] = str(workspace)
            completed = subprocess.run(command, cwd=workdir, env=env)
            if completed.returncode != 75:
                return completed.returncode
            print("Restarting siwah…", flush=True)
            stop_daemon = _release_lease(server)
            lease_active = False
            if stop_daemon:
                if daemon is not None:
                    _stop_process_tree(daemon)
                _terminate_runtime_daemon()
            daemon = None
    except KeyboardInterrupt:
        return 130
    finally:
        if lease_active:
            stop_daemon = _release_lease(server)
            if stop_daemon:
                if daemon is not None:
                    _stop_process_tree(daemon)
                _terminate_runtime_daemon()
        elif daemon is not None:
            _stop_process_tree(daemon)
            _terminate_runtime_daemon()
