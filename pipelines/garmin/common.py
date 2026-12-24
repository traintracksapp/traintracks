"""
Shared helpers for the Garmin pipelines.

Auth: the GARMIN_TOKENS secret — the JSON session string that garmin_login.py
prints (garminconnect >= 0.3.20). Older base64 garth blobs and tarballs are
detected and rejected with instructions, since the library can no longer
resume them. Falls back to ~/.garminconnect for local use when unset.

Time zone: the GARMIN_TZ repository variable (IANA name). Every date key the
pipelines write — minute keys, daily rows, "today" — is in this zone, so a
late-evening activity lands on the day you lived it, not the UTC day.
"""
from __future__ import annotations

import logging
import os
import sys
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

DEFAULT_TZ = "America/New_York"


def local_tz() -> ZoneInfo:
    name = os.environ.get("GARMIN_TZ", "").strip() or DEFAULT_TZ
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001
        print(f"! GARMIN_TZ={name!r} is not a valid IANA zone; using {DEFAULT_TZ}")
        return ZoneInfo(DEFAULT_TZ)


def local_today() -> date:
    return datetime.now(local_tz()).date()


def tokens_format(tokens: str) -> str:
    """'json' | 'tarball' | 'blob' | 'none' for a GARMIN_TOKENS value.

    garminconnect >= 0.3.20 only accepts the JSON session string that
    garmin_login.py prints. 'blob' (a base64 garth dump) and 'tarball' are the
    two older formats; they can no longer be resumed and need a fresh login.
    """
    t = (tokens or "").strip()
    if not t:
        return "none"
    if t.startswith(("{", "[")):
        return "json"
    # gzip magic bytes (1f 8b) base64-encode to "H4sI"
    return "tarball" if t.startswith("H4sI") else "blob"


def token_file() -> str:
    """GARMIN_TOKEN_FILE, seeded from the GARMIN_TOKENS secret; '' when not used.

    garmin.yml sets it so all steps of a run share one file. garminconnect
    writes renewed tokens to the file it logged in from, so a later step never
    reuses a refresh token an earlier one replaced, and save_tokens.py can put
    the newest one back in the secret.
    """
    path = os.environ.get("GARMIN_TOKEN_FILE", "").strip()
    tokens = os.environ.get("GARMIN_TOKENS", "").strip()
    if not path or tokens_format(tokens) != "json":
        return ""
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            f.write(tokens)
    return path


def rejected_marker() -> str:
    """The file that tells the end of the workflow Garmin refused the login; '' outside it."""
    path = os.environ.get("GARMIN_TOKEN_FILE", "").strip()
    return path + ".rejected" if path else ""


def mark_rejected() -> None:
    path = rejected_marker()
    if path:
        os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
        with open(path, "w", encoding="utf-8"):
            pass


class RefreshStatus(logging.Handler):
    """Remembers the HTTP status of a refused token renewal.

    garminconnect only mentions it in a debug message and then reports a plain
    401. Keeps the status alone: the reply's text must not reach a public log.
    """
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.status = None

    def emit(self, record):
        if str(record.msg).startswith("DI token refresh failed: status=") and record.args:
            self.status = record.args[0]


def garmin_client():
    """A logged-in garminconnect.Garmin, whatever token format we were given."""
    from garminconnect import Garmin, GarminConnectAuthenticationError  # lazily, so tests need no network libs

    tokens = os.environ.get("GARMIN_TOKENS", "").strip()
    fmt = tokens_format(tokens)
    if fmt in ("blob", "tarball"):
        mark_rejected()
        print("GARMIN_TOKENS is in the old garth format, which garminconnect no longer accepts.\n"
              "Run `pip install -U garminconnect && python pipelines/garmin/garmin_login.py` once and\n"
              "paste the JSON it prints into the GARMIN_TOKENS secret.", file=sys.stderr)
        sys.exit(3)
    g = Garmin()
    log = logging.getLogger("garminconnect.client.session")
    refresh, level, propagate = RefreshStatus(), log.level, log.propagate
    log.addHandler(refresh)
    log.setLevel(logging.DEBUG)
    log.propagate = False
    try:
        g.login(token_file() or (tokens if fmt == "json" else os.path.expanduser("~/.garminconnect")))
    except Exception as e:  # noqa: BLE001
        why = f"; renewing the token failed with HTTP {refresh.status}" if refresh.status else ""
        if isinstance(e, GarminConnectAuthenticationError):  # not a rate limit or network trouble
            mark_rejected()
            hint = "Run garmin_login.py again and replace the GARMIN_TOKENS secret."
        else:
            hint = "This may be temporary; the next run tries again."
        print(f"Garmin login failed ({e}{why}). {hint}", file=sys.stderr)
        sys.exit(3)
    finally:
        log.removeHandler(refresh)
        log.setLevel(level)
        log.propagate = propagate
    dn = os.environ.get("GARMIN_DISPLAY_NAME", "").strip()
    if dn and not getattr(g, "display_name", None):
        g.display_name = dn
    return g


def call(fn, *args, retries: int = 1, pause: float = 10.0, default=None, quiet: bool = False):
    """Call a Garmin endpoint with one retry; `default` on failure."""
    for attempt in range(retries + 1):
        try:
            return fn(*args)
        except Exception as e:  # noqa: BLE001
            if attempt < retries:
                time.sleep(pause)
            elif not quiet:
                print(f"    ! {getattr(fn, '__name__', fn)}: {e}")
    return default


def num(x, digits: int | None = None) -> str:
    """None-safe number -> CSV cell ('' for None/unparsable). Whole numbers are written without ".0"."""
    if x is None:
        return ""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return ""
    if digits is not None:
        v = round(v, digits)
    return str(int(v)) if v == int(v) else repr(v)


def ensure_garminconnect() -> None:
    """Friendly message instead of a traceback when the dependency is missing."""
    try:
        import garminconnect  # noqa: F401
    except ImportError:
        print("garminconnect is not installed: pip install garminconnect", file=sys.stderr)
        sys.exit(2)
