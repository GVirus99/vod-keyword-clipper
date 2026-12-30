"""First-run setup. No packages are installed in the user's global Python."""

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv"
PYTHON = ENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
REQUIREMENTS = ROOT / "requirements.txt"


def main():
    if sys.version_info < (3, 11):
        sys.exit("Install Python 3.11 or 3.12 and run this launcher again.")
    args = sys.argv[1:]
    if "--help" in args or "-h" in args:
        from vodclip.__main__ import main as help_menu
        return help_menu()
    if not PYTHON.is_file():
        print("Creating the local Python environment...", flush=True)
        venv.EnvBuilder(with_pip=True).create(ENV)
    marker = ENV / "vodclip-requirements.txt"
    checksum = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    if not marker.exists() or marker.read_text().strip() != checksum:
        print("Setting up VOD Keyword Clipper. The first run needs internet access.", flush=True)
        subprocess.run([str(PYTHON), "-m", "pip", "install", "--disable-pip-version-check",
                        "-r", str(REQUIREMENTS)], check=True)
        marker.write_text(checksum)
    # Preserve the caller's working directory for relative paths.
    command = [str(PYTHON), "-m", "vodclip", *args]
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    return subprocess.call(command, env=env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Setup failed. Check the error above and see README.md for help.\n{exc}")
