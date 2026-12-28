"""Install and open the local portfolio dashboard using a project virtual environment."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import venv


def main():
    if sys.version_info < (3, 12):
        print("Install Python 3.12 or later from https://www.python.org/downloads/", file=sys.stderr)
        return 1
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--data-dir", help="Runtime directory outside this checkout.")
    parser.add_argument("--no-browser", action="store_true")
    options, dashboard_args = parser.parse_known_args()
    if not options.no_browser:
        dashboard_args.insert(0, "--open-browser")

    project = Path(__file__).resolve().parent
    environment = project / ".venv"
    executable = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    installed = environment / "requirements-installed.txt"
    requirements = project / "requirements-dashboard.txt"
    try:
        if not executable.is_file() or not (environment / "pyvenv.cfg").is_file():
            venv.EnvBuilder(with_pip=True).create(environment)
        wanted = requirements.read_bytes()
        if not installed.is_file() or installed.read_bytes() != wanted:
            subprocess.run(
                [str(executable), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(requirements)],
                cwd=project, check=True,
            )
            installed.write_bytes(wanted)
        command = [str(executable), "-m", "investing_os"]
        if options.data_dir is not None:
            command.extend(("--data-dir", options.data_dir))
        with subprocess.Popen([*command, "dashboard", *dashboard_args], cwd=project) as dashboard:
            try:
                return dashboard.wait()
            except KeyboardInterrupt:
                # Uvicorn also receives Ctrl+C. Let it close the broker runner first.
                try:
                    dashboard.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    dashboard.terminate()
                return 0
    except KeyboardInterrupt:
        return 0
    except (OSError, subprocess.CalledProcessError):
        print("Setup failed. Check that Python has venv and pip and that the first run has internet access.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
