"""Tests for the local application launcher script (scripts/start_local.ps1)."""

import socket
import subprocess
import shutil
import sys
from pathlib import Path

import pytest


POWERSHELL = shutil.which("powershell")
TASKKILL = shutil.which("taskkill") or shutil.which("taskkill.exe")

def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _powershell_only(func):
        return pytest.mark.skipif(POWERSHELL is None, reason="Windows PowerShell is unavailable")(func)


def test_start_local_script_structure():
    """Verify scripts/start_local.ps1 contains required dual-process and port guards."""
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "start_local.ps1"
    assert script_path.exists(), "scripts/start_local.ps1 must exist"

    content = script_path.read_text(encoding="utf-8")

    # Parameters
    assert "[switch]$BackendOnly" in content
    assert "[switch]$FrontendOnly" in content
    assert "[int]$BackendPort" in content
    assert "[int]$FrontendPort" in content

    # Port checking function
    assert "Test-PortAvailable" in content
    assert "System.Net.Sockets.TcpClient" in content

    # Dual process launching
    assert "backendProc" in content
    assert "frontendProc" in content
    assert "Start-Process" in content
    assert "alembic" in content

    # Clean termination
    assert "finally" in content
    assert "Stop-Process" in content or "taskkill" in content


@_powershell_only
def test_start_local_script_rejects_invalid_ports():
    """Verify invalid backend and frontend ports fail before launcher startup."""
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "start_local.ps1"

    for port_arg in ("-BackendPort", "-FrontendPort"):
        cmd = [
            POWERSHELL,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            port_arg,
            "0",
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        assert result.returncode != 0
        assert "port must be between 1 and 65535" in (result.stderr + result.stdout)


@_powershell_only
def test_start_local_script_port_collision_fails_cleanly():
    """Verify that starting when port is occupied fails with non-zero exit and helpful message."""
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "start_local.ps1"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        occupied_port = s.getsockname()[1]
        s.listen(1)

        cmd = [
            POWERSHELL,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-BackendOnly",
            "-BackendPort",
            str(occupied_port),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        assert result.returncode != 0
        assert (
            f"Port {occupied_port} is already in use" in result.stderr
            or f"Port {occupied_port} is already in use" in result.stdout
        )


@_powershell_only
@pytest.mark.skipif(TASKKILL is None, reason="taskkill is unavailable")
def test_start_local_script_dual_process_startup_and_forced_tree_teardown(tmp_path):
    """Verify dual-process startup readiness and that externally forced process-tree termination frees ports within 5s.

    Note: This integration test validates dual-process HTTP readiness and that terminating the launcher process tree
    via taskkill /T /F reliably frees both listening ports within the required 5s boundary. It does not exercise
    or prove the launcher's internal graceful window close or Ctrl+C signal handling paths.
    """
    import os
    import time
    import urllib.request

    script_path = Path(__file__).resolve().parents[2] / "scripts" / "start_local.ps1"
    b_port = _find_free_port()
    f_port = _find_free_port()
    while f_port == b_port:
        f_port = _find_free_port()
    test_db = tmp_path / "launcher_test.db"
    test_storage = tmp_path / "launcher_storage"
    test_storage.mkdir(parents=True, exist_ok=True)

    custom_env = os.environ.copy()
    custom_env["DATABASE_URL"] = f"sqlite:///{test_db.as_posix()}"
    custom_env["DATA_DIR"] = str(test_storage)
    custom_env["RESEARCHMIND_DATABASE_URL"] = f"sqlite:///{test_db.as_posix()}"
    custom_env["RESEARCHMIND_STORAGE_ROOT"] = str(test_storage)

    cmd = [
        POWERSHELL,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script_path),
        "-HostAddress",
        "127.0.0.1",
        "-BackendPort",
        str(b_port),
        "-FrontendPort",
        str(f_port),
        "-LogDir",
        str(tmp_path / "logs"),
    ]

    proc = subprocess.Popen(cmd, env=custom_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        # Wait up to 60s for migrations, backend, and frontend to become reachable
        backend_ready = False
        frontend_ready = False
        start_time = time.time()
        while time.time() - start_time < 60:
            assert proc.poll() is None, f"Launcher exited before readiness (code {proc.returncode})"
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{b_port}/api/ready", timeout=1.0) as resp:
                    backend_ready = resp.status == 200
            except Exception:
                backend_ready = False
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{f_port}/", timeout=1.0) as resp:
                    frontend_ready = resp.status == 200
            except Exception:
                frontend_ready = False
            if backend_ready and frontend_ready:
                break
            time.sleep(0.5)

        assert backend_ready, f"Backend on port {b_port} failed to report ready"
        assert frontend_ready, f"Frontend on port {f_port} failed to respond"
        assert proc.poll() is None, "Launcher exited after servers became ready"
        with urllib.request.urlopen(f"http://127.0.0.1:{f_port}/api/ready", timeout=2.0) as proxied:
            assert proxied.status == 200, "Frontend proxy did not route to the selected backend port"

        # R08: the servers run in hidden windows, so their output must reach log files
        logs = {path.name: path.read_text(encoding="utf-8") for path in (tmp_path / "logs").iterdir()}
        assert "Completed GET /api/ready" in logs[f"backend-{b_port}.log"]
        assert "Uvicorn running" in logs[f"backend-{b_port}.err.log"]
        assert "Worker" in logs[f"worker-{b_port}.err.log"]
    finally:
        # Forcefully terminate the launcher process tree via taskkill
        subprocess.run([TASKKILL, "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        try:
            proc.wait(timeout=5)
        except Exception:
            pass

        # Verify ports are freed within 5s
        start_free = time.time()
        b_freed = False
        f_freed = False
        while time.time() - start_free < 5:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                b_res = s.connect_ex(("127.0.0.1", b_port))
                b_freed = b_res != 0
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                f_res = s.connect_ex(("127.0.0.1", f_port))
                f_freed = f_res != 0
            if b_freed and f_freed:
                break
            time.sleep(0.3)

        assert b_freed, f"Backend port {b_port} remained occupied after shutdown"
        assert f_freed, f"Frontend port {f_port} remained occupied after shutdown"


@_powershell_only
@pytest.mark.skipif(TASKKILL is None, reason="taskkill is unavailable")
@pytest.mark.parametrize(
    ("script", "port_arg", "extra"),
    [("start_backend.ps1", "-Port", []), ("start_local.ps1", "-BackendPort", ["-BackendOnly"])],
)
def test_launchers_tell_the_startup_check_which_address_they_use(tmp_path, script, port_arg, extra):
    """-HostAddress must reach the no-login check. 127.0.0.2 is refused by it, yet stays off the network."""
    import os
    import time

    env = {**os.environ, "DATABASE_URL": f"sqlite:///{(tmp_path / 'host.db').as_posix()}", "DATA_DIR": str(tmp_path / "data")}
    env.pop("HOST", None)
    script_path = Path(__file__).resolve().parents[2] / "scripts" / script
    if script == "start_local.ps1":
        extra = [*extra, "-LogDir", str(tmp_path / "logs")]
    command = [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)]
    command += ["-HostAddress", "127.0.0.2", port_arg, str(_find_free_port()), *extra]
    with (tmp_path / "console.log").open("w") as console:
        proc = subprocess.Popen(command, env=env, stdout=console, stderr=subprocess.STDOUT)
        try:
            output, deadline = "", time.time() + 60
            while time.time() < deadline and "Refusing to start" not in output and "startup complete" not in output:
                time.sleep(0.5)
                output = "".join(p.read_text(encoding="utf-8", errors="replace") for p in tmp_path.rglob("*.log"))
        finally:
            subprocess.run([TASKKILL, "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            proc.wait(timeout=10)
    assert "Refusing to start" in output, output[-1500:]
    assert "startup complete" not in output


@_powershell_only
def test_start_local_rejects_identical_ports_before_migration(tmp_path):
    """Equal backend/frontend ports must be rejected before migration touches the database."""
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "start_local.ps1"
    database_path = tmp_path / "must_not_be_created.db"
    port = _find_free_port()
    env = __import__("os").environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{database_path.as_posix()}"

    result = subprocess.run(
        [
            POWERSHELL,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-BackendPort",
            str(port),
            "-FrontendPort",
            str(port),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        env=env,
    )
    assert result.returncode != 0
    assert "BackendPort and FrontendPort must be different" in (result.stdout + result.stderr)
    assert not database_path.exists()


def test_frontend_only_skips_python_and_migrations():
    """Frontend-only mode keeps its port guard but bypasses backend setup and migrations."""
    project_root = Path(__file__).resolve().parents[2]
    script = (project_root / "scripts" / "start_local.ps1").read_text(encoding="utf-8-sig")
    backend_branch = script.split("if (-not $FrontendOnly) {", 1)[1].split("# Launch Servers", 1)[0]
    assert "pythonExe" in backend_branch
    assert "alembic" in backend_branch
    assert "if ($FrontendOnly)" in script
    assert "Test-PortAvailable $HostAddress $FrontendPort" in script


def test_setup_dev_uses_project_python_and_rejects_core_model_preparation():
    project_root = Path(__file__).resolve().parents[2]
    script = (project_root / "scripts" / "setup_dev.ps1").read_text(encoding="utf-8-sig")
    assert "if ($CoreOnly -and $PrepareModels)" in script
    assert "uv pip install -r backend/requirements.txt --python $pythonExe" in script
    assert "uv pip install -r backend/requirements-ml.txt --python $pythonExe" in script


def test_backend_online_mode_clears_inherited_hub_offline_flags_before_startup():
    project_root = Path(__file__).resolve().parents[2]
    script = (project_root / "scripts" / "start_backend.ps1").read_text(encoding="utf-8-sig")
    online_branch = script.split('elseif ($env:MODEL_ASSET_MODE -eq "online") {', 1)[1]
    assert online_branch.index('SetEnvironmentVariable("HF_HUB_OFFLINE", $null, "Process")') < online_branch.index(
        "& $uvicornExe"
    )


@_powershell_only
def test_browser_runner_command_cannot_bypass_required_week6():
    project_root = Path(__file__).resolve().parents[2]
    script_path = project_root / "scripts" / "run_browser_suite.ps1"
    result = subprocess.run(
        [
            POWERSHELL,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-RunnerCommand",
            "exit 0",
            "-RequireWeek6",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode != 0
    assert "cannot establish Week 6 acceptance" in (result.stdout + result.stderr)


@_powershell_only
@pytest.mark.skipif(TASKKILL is None or sys.platform != "win32", reason="Windows process-tree tools are unavailable")
def test_start_local_stops_vite_descendant_after_wrapper_exits(tmp_path):
    """A frontend wrapper may exit while its Vite child remains; cleanup must stop that child."""
    import os
    import time

    project_root = Path(__file__).resolve().parents[2]
    script_path = project_root / "scripts" / "start_local.ps1"
    backend_port = _find_free_port()
    frontend_port = _find_free_port()
    while frontend_port == backend_port:
        frontend_port = _find_free_port()

    helper = tmp_path / "orphan_frontend.py"
    pid_file = tmp_path / "orphan_frontend.pid"
    helper.write_text(
        """
import http.server, os, sys
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    handle.write(str(os.getpid()))
http.server.HTTPServer(("127.0.0.1", int(sys.argv[2])), http.server.SimpleHTTPRequestHandler).serve_forever()
""",
        encoding="utf-8",
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    npm_shim = bin_dir / "npm.cmd"
    npm_shim.write_text(
        f'@echo off\r\nstart "" /b "{sys.executable}" "{helper}" "{pid_file}" {frontend_port} >NUL 2>&1\r\nexit /b 0\r\n',
        encoding="utf-8",
    )
    test_db = tmp_path / "launcher_test.db"
    custom_env = os.environ.copy()
    custom_env["PATH"] = str(bin_dir) + os.pathsep + custom_env.get("PATH", "")
    custom_env["DATABASE_URL"] = f"sqlite:///{test_db.as_posix()}"
    custom_env["DATA_DIR"] = str(tmp_path / "launcher_storage")

    proc = subprocess.Popen(
        [
            POWERSHELL,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-BackendPort",
            str(backend_port),
            "-FrontendPort",
            str(frontend_port),
            "-LogDir",
            str(tmp_path / "logs"),
        ],
        env=custom_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        start = time.time()
        while time.time() - start < 30 and not pid_file.exists() and proc.poll() is None:
            time.sleep(0.1)
        assert pid_file.exists(), "Frontend shim did not start its detached child"
        child_pid = int(pid_file.read_text(encoding="utf-8"))
        proc.wait(timeout=15)
        assert proc.returncode != 0

        def _is_pid_running(pid: int) -> bool:
            if sys.platform == "win32":
                probe = subprocess.run(
                    ["tasklist.exe", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if probe.returncode != 0:
                    raise RuntimeError(f"tasklist.exe failed for PID {pid}: {probe.stderr.strip()}")
                return f'"{pid}"' in probe.stdout
            try:
                os.kill(pid, 0)
                return True
            except ProcessLookupError:
                return False

        deadline = time.time() + 5
        while time.time() < deadline:
            if not _is_pid_running(child_pid):
                break
            time.sleep(0.1)
        else:
            pytest.fail(f"Orphaned frontend child PID {child_pid} survived launcher cleanup")
    finally:
        if proc.poll() is None:
            subprocess.run([TASKKILL, "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            proc.wait(timeout=5)
