"""Verify both dashboard modes using the environment installed by start.py."""

import os
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener


ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
HTTP = build_opener(ProxyHandler({}))


def launch_page(runtime, path, *, demo=False):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    command = [
        str(PYTHON), "-m", "investing_os", "--data-dir", str(runtime),
        "dashboard", "--no-browser", "--port", str(port),
    ]
    if demo:
        command.append("--demo")
    with subprocess.Popen(command, cwd=ROOT) as dashboard:
        try:
            deadline = time.monotonic() + 20
            while dashboard.poll() is None and time.monotonic() < deadline:
                try:
                    with HTTP.open(f"http://127.0.0.1:{port}{path}", timeout=2) as page:
                        if page.headers.get("Cache-Control") != "no-store":
                            raise AssertionError("Dashboard response must be non-cacheable.")
                        return page.read().decode("utf-8")
                except (URLError, TimeoutError):
                    time.sleep(0.1)
            raise AssertionError(f"Dashboard did not serve {path}.")
        finally:
            if dashboard.poll() is None:
                dashboard.terminate()
                try:
                    dashboard.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    dashboard.kill()


def main():
    if not PYTHON.is_file():
        raise SystemExit("Run python start.py --help to install the project environment first.")
    with TemporaryDirectory(prefix="folio-vault-smoke-") as temporary:
        root = Path(temporary)
        private, demo = root / "private", root / "demo"
        settings = launch_page(private, "/settings")
        if 'name="api_secret"' not in settings or "Connect portfolio" not in settings:
            raise AssertionError("Fresh settings should expose the built-in broker setup.")
        launch_page(demo, "/", demo=True)
        if not (demo / "portfolio.sqlite3").is_file() or (demo / "accounts.sqlite3").exists():
            raise AssertionError("Demo mode must populate only its sample store.")
        if any(root.rglob(".env")):
            raise AssertionError("Opening either dashboard must not create credentials.")
    print("Local tracker and synthetic dashboard passed.")


if __name__ == "__main__":
    main()
