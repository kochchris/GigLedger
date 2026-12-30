"""Connect your phone through Tailscale. Run it once. If GigLedger isn't
set to run in the background (service.py), (re)start the web UI afterwards:

    .venv/bin/python -m gigledger.phone          # set up
    .venv/bin/python -m gigledger.phone --off    # stop sharing with the phone

It reads this Mac's private address and your login from Tailscale, saves them
in phone.json in the data folder (see paths.py), and points port 8443 of that address at
GigLedger. Anything else you share through Tailscale is left alone. Your login is never printed.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from gigledger import service
from gigledger.access import PHONE_PORT, PORT, Phone
from gigledger.paths import ROOT, data_dir

CLI_PATHS = ("/usr/local/bin/tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale")
TARGET = f"http://127.0.0.1:{PORT}"


class SetupProblem(Exception):
    """Something to do first; the message says what."""


def phone_file(root: Path) -> Path:
    return data_dir(root) / "phone.json"


def load_phone(root: Path) -> Phone | None:
    path = phone_file(root)
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text())
        host, login = raw["host"], raw["login"]
        if host.endswith(".ts.net") and login.strip():
            return Phone(host.lower(), login.strip())
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    raise SetupProblem(f"{path} doesn't look right. Run: .venv/bin/python -m gigledger.phone")


def save_phone(root: Path, phone: Phone) -> None:
    path = phone_file(root)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump({"host": phone.host, "login": phone.login}, f)


def run(*args: str) -> str:
    cli = shutil.which("tailscale") or next((p for p in CLI_PATHS if os.access(p, os.X_OK)), None)
    if not cli:
        raise SetupProblem("Tailscale isn't installed. Get the Mac app from https://tailscale.com/download, open it and sign in.")
    try:
        result = subprocess.run([cli, *args], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise SetupProblem(f"`tailscale {args[0]}` didn't finish. Open the Tailscale app and check it's connected.") from None
    if result.returncode:
        raise SetupProblem(f"`tailscale {args[0]}` failed. Open the Tailscale app and check it's signed in and connected.")
    return result.stdout


def identify(status: dict) -> Phone:
    """This Mac's address and your login, from `tailscale status --json`."""
    if status.get("BackendState") != "Running":
        raise SetupProblem("Tailscale isn't connected. Open the Tailscale app, sign in and connect.")
    me = status["Self"]
    if me.get("Tags"):
        raise SetupProblem("This Mac is tagged in Tailscale, so it has no owner. Remove its tags in the Tailscale admin page.")
    if not status.get("CertDomains"):
        raise SetupProblem("HTTPS is off. At https://login.tailscale.com/admin/dns turn on MagicDNS, then HTTPS Certificates.")
    return Phone(host=me["DNSName"].rstrip(".").lower(), login=status["User"][str(me["UserID"])]["LoginName"])


def check_free(serving: dict, phone: Phone) -> None:
    """Stop if the internet can get in, or something else already has our port."""
    if any((serving.get("AllowFunnel") or {}).values()):
        raise SetupProblem("Tailscale Funnel is on, which shares with the public internet. Turn it off with: tailscale funnel reset")
    site = (serving.get("Web") or {}).get(f"{phone.host}:{PHONE_PORT}")
    in_use = str(PHONE_PORT) in (serving.get("TCP") or {})
    if in_use and (site or {}).get("Handlers") != {"/": {"Proxy": TARGET}}:
        raise SetupProblem(f"Tailscale already shares something else on port {PHONE_PORT}. See: tailscale serve status")


def set_up(root: Path) -> Phone:
    phone = identify(json.loads(run("status", "--json")))
    check_free(json.loads(run("serve", "status", "--json") or "{}"), phone)
    save_phone(root, phone)
    run("serve", "--bg", f"--https={PHONE_PORT}", TARGET)
    return phone


def turn_off(root: Path) -> None:
    phone_file(root).unlink(missing_ok=True)
    run("serve", f"--https={PHONE_PORT}", "off")


def restart_service() -> bool:
    """The server reads the phone settings when it starts."""
    return service.installed() and service.restart()


def main(argv: list[str] | None = None, root: Path = ROOT) -> None:
    parser = argparse.ArgumentParser(prog="python -m gigledger.phone", description="Connect your phone through Tailscale.")
    parser.add_argument("--off", action="store_true", help="stop sharing with the phone")
    args = parser.parse_args(argv)
    try:
        if args.off:
            turn_off(root)
            print("Off: GigLedger is only on this Mac again."
                  + ("" if restart_service() else " If it's running, restart it."))
            return
        phone = set_up(root)
    except SetupProblem as err:
        sys.exit(f"Not ready: {err}")
    print("Phone access is set up." if restart_service() else
          "Phone access is set up. Start GigLedger, or restart it if it's running:\n\n"
          "    .venv/bin/python -m gigledger.web")
    print(f"\nThen, with Tailscale connected on your phone, open:\n\n    {phone.url}/")


if __name__ == "__main__":
    main()
