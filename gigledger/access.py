"""Who may do what: this Mac, and your phone through Tailscale.

GigLedger listens only on 127.0.0.1.
`tailscale serve` runs on this Mac, takes your phone's HTTPS requests, removes
any identity headers the sender made up, adds the real ones and passes the
request on. So a request that shows any sign of a proxy gets the phone's rules:
- it must come from your private address and your Tailscale login
- it may change only what PHONE_CHANGES lists
"""
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

PORT = 8020        # on this Mac
PHONE_PORT = 8443  # on your private Tailscale address, leaving 443 free

LOCAL_HOSTS = ("127.0.0.1", "localhost")
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
PROXY_PREFIXES = ("tailscale-", "x-forwarded-", "forwarded", "x-real-ip", "via")

# Anything new is refused from the phone until it's added here.
PHONE_CHANGES = [(method, re.compile(path)) for method, path in (
    ("POST", r"/api/shifts"),
    ("POST", r"/api/preview"),  # saves nothing
    ("PUT", r"/api/shifts/\d+"),
    ("DELETE", r"/api/shifts/\d+"),
    ("POST", r"/api/tax-payments"),
    ("DELETE", r"/api/tax-payments/\d+"),
    ("PUT", r"/api/irs-rate"),
    ("PUT", r"/api/settings"),
    ("PUT", r"/api/push-week"),
    ("PUT", r"/api/schedule"),
    ("PUT", r"/api/gas-auto"),
    ("PUT", r"/api/home"),
    ("PUT", r"/api/backup-folder"),
    ("POST", r"/api/station-prices"),
)]


@dataclass(frozen=True)
class Phone:
    host: str                       # e.g. home-mac.tailnet-name.ts.net
    login: str = field(repr=False)  # the Tailscale account allowed in

    @property
    def url(self) -> str:
        return f"https://{self.host}:{PHONE_PORT}"


def _host(headers) -> str:
    return urlparse(f"//{headers.get('host', '')}").hostname or ""


def is_remote(headers) -> bool:
    return _host(headers) not in LOCAL_HOSTS or any(k.lower().startswith(PROXY_PREFIXES) for k in headers.keys())


def refusal(headers, method: str, path: str, phone: Phone | None) -> str | None:
    """Why this request is refused, or None if it's fine."""
    remote = is_remote(headers)
    if remote:
        if phone is None or "tailscale-funnel-request" in headers or _host(headers) != phone.host:
            return "not allowed from here"
        logins = headers.getlist("tailscale-user-login")
        if len(logins) != 1 or logins[0].strip().lower() != phone.login.lower():
            return "not allowed from here"
    if method in SAFE_METHODS:
        return None
    # The port counts too: other apps on this Mac are other origins.
    origin = headers.get("origin")
    if origin is not None and origin != (phone.url if remote else f"http://{headers.get('host')}"):
        return "cross-origin request refused"
    if headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        return "cross-site request refused"
    if remote and not any(method == m and p.fullmatch(path) for m, p in PHONE_CHANGES):
        return "This can only be changed on your Mac"
    return None
