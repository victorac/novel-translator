"""Installs Sudachi for finding names, in the app's own data folder. Run it once with the app closed: python install_tools.py
Nothing is used unless every step is fine: no known vulnerabilities, and it reads a test sentence as it should."""

import shutil
import subprocess
import sys
import venv
from pathlib import Path

from app import DATA

# These two belong together: 0.7 only reads dictionaries from October 2026 on. Its makers still change it between versions, so
# don't use others without trying them. The older 0.6 can't be installed on Python 3.15.
PACKAGES = ["SudachiPy==0.7.0", "SudachiDict-core==20261015"]


def run(*command):
    return subprocess.run([str(c) for c in command]).returncode == 0


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    fresh, scanner, tools = DATA / "tools-new", DATA / "tools-scanner", DATA / "tools"
    for folder in (fresh, scanner):
        shutil.rmtree(folder, ignore_errors=True)
    try:
        print("1. Downloading Sudachi", flush=True)
        # Only finished packages, so that no code of theirs runs while installing
        if not run(sys.executable, "-m", "pip", "install", "--only-binary", ":all:", "--no-deps", "--target", fresh, *PACKAGES):
            return "It couldn't be downloaded for this version of Python, " + sys.version.split()[0] + "."
        print("2. Looking for known vulnerabilities", flush=True)
        venv.create(scanner, with_pip=True)
        python = scanner / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        if not run(python, "-m", "pip", "install", "--quiet", "pip-audit"):
            return "The scanner couldn't be installed, so nothing was checked."
        if not run(python, "-m", "pip_audit", "--path", fresh):
            return "The scanner found something, or didn't finish. What it said is above."
        print("3. Trying it", flush=True)
        if not run(sys.executable, "-X", "utf8", Path(__file__).with_name("grammar.py"), fresh):
            return "It doesn't work as it should."
        try:
            if tools.exists():
                shutil.rmtree(tools)
            fresh.rename(tools)
        except OSError as error:
            return f"Close the app and try again: {error}"
    finally:
        for folder in (fresh, scanner):
            shutil.rmtree(folder, ignore_errors=True)
    return ""


if __name__ == "__main__":
    problem = main()
    print("\nNot installed. " + problem + " The app works as before." if problem else f"\nInstalled in {DATA / 'tools'}. Start the app.")
    sys.exit(bool(problem))
