"""Keep GigLedger running in the background for your phone.

    .venv/bin/python -m gigledger.service install     # start now, and at every login
    .venv/bin/python -m gigledger.service restart     # after updating the code
    .venv/bin/python -m gigledger.service status
    .venv/bin/python -m gigledger.service uninstall

It is a macOS LaunchAgent: it runs as you, once you've logged in to the Mac.
"""
import argparse
import json
import os
import plistlib
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from gigledger.access import PORT
from gigledger.paths import ROOT, data_dir

LABEL = "local.gigledger.web"  # desktop/main.swift looks for this too


def agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def log_path() -> Path:
    return data_dir() / "service.log"


def agent() -> dict:
    return {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, "-m", "gigledger.web", "--no-browser"],
        "WorkingDirectory": str(ROOT),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 30,  # if it can't start, don't spin
        "Umask": 0o077,          # the log and anything else it creates is yours alone
        "StandardOutPath": str(log_path()),
        "StandardErrorPath": str(log_path()),
    }


def launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def target() -> str:
    return f"gui/{os.getuid()}/{LABEL}"


def installed() -> bool:
    return agent_path().exists()


def answers(timeout: float = 2) -> bool:
    """Whether GigLedger, started any way at all, is answering on its port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/form", timeout=timeout) as r:
            return "apps" in json.load(r)
    except (OSError, ValueError):
        return False


def wait_until(condition, seconds: float = 20) -> bool:
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.25)
    return True


def install() -> bool:
    if launchctl("bootout", target()).returncode == 0:
        wait_until(lambda: launchctl("print", target()).returncode != 0 and not answers())
    if answers():
        print("GigLedger is already running another way. Quit the Mac app, or press Ctrl-C where you started it, "
              "then run this again.")
        return False
    data_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    path = agent_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(agent()))
    result = launchctl("bootstrap", f"gui/{os.getuid()}", str(path))
    if result.returncode:
        print(f"launchctl: {result.stderr.strip()}")
        return False
    return wait_until(answers)


def restart() -> bool:
    return launchctl("kickstart", "-k", target()).returncode == 0 and wait_until(answers)


def uninstall() -> None:
    launchctl("bootout", target())
    agent_path().unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m gigledger.service", description="Run GigLedger in the background.")
    parser.add_argument("action", choices=("install", "restart", "status", "uninstall"))
    action = parser.parse_args(argv).action
    if action == "uninstall":
        uninstall()
        print("Stopped, and won't start at login any more.")
        return
    up = {"install": install, "restart": restart, "status": answers}[action]()
    print(f"GigLedger is running on port {PORT}." if up else f"GigLedger isn't running. See {log_path()}")
    if not installed():
        print("It isn't set to start at login.")
    sys.exit(0 if up else 1)


if __name__ == "__main__":
    main()
