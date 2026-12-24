#!/usr/bin/env python3
"""
save_tokens.py — keep the GARMIN_TOKENS secret current (last steps of garmin.yml).

Garmin can hand out a new refresh token each time the login is renewed. The
other scripts share one token file during a run (GARMIN_TOKEN_FILE, common.py),
and garminconnect writes renewed tokens to it. This script stores that file
back in the GARMIN_TOKENS repository secret, so the next run starts from the
newest token instead of an old one.

    python save_tokens.py           save the tokens if they changed
    python save_tokens.py --check   exit 1 if Garmin rejected the login in this run

Saving needs the GARMIN_SECRETS_TOKEN secret: a fine-grained GitHub token for
this repository only, with "Secrets: Read and write" (docs/GARMIN.md). Without
it the sync still works, with a warning. Token values are never printed.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

from common import rejected_marker

SECRET = "GARMIN_TOKENS"


def parse(text: str) -> dict | None:
    """The token JSON as a dict, or None if it could not be used to log in."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    if isinstance(data, dict) and data.get("di_token") and data.get("di_refresh_token"):
        return data
    return None


def changed_tokens(old: str, path: str) -> str | None:
    """The token file's text if it holds usable tokens other than `old`."""
    try:
        with open(path, encoding="utf-8") as f:
            new = f.read().strip()
    except OSError:
        return None
    data = parse(new)
    return new if data and data != parse(old) else None


def seal(public_key_b64: str, value: str) -> str:
    """Encrypt a value the way GitHub's secrets API requires (libsodium sealed box)."""
    from nacl.public import PublicKey, SealedBox  # lazily: only the workflow needs it

    box = SealedBox(PublicKey(base64.b64decode(public_key_b64)))
    return base64.b64encode(box.encrypt(value.encode())).decode()


def api(method: str, path: str, token: str, body: dict | None = None):
    base = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    req = urllib.request.Request(
        base + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json", "User-Agent": "traintracks",
                 "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as r:
        text = r.read()
    return json.loads(text) if text else None


def save(value: str, repo: str, token: str, call=api) -> None:
    key = call("GET", f"/repos/{repo}/actions/secrets/public-key", token)
    call("PUT", f"/repos/{repo}/actions/secrets/{SECRET}", token,
         {"encrypted_value": seal(key["key"], value), "key_id": key["key_id"]})


def save_step(call=api, pause: float = 5.0) -> int:
    new = changed_tokens(os.environ.get(SECRET, ""), os.environ.get("GARMIN_TOKEN_FILE", ""))
    if not new:
        print("Garmin tokens unchanged; nothing to save.")
        return 0
    token = os.environ.get("GARMIN_SECRETS_TOKEN", "").strip()
    if not token:
        print("::warning::Garmin renewed its login token, but it can't be saved without the "
              "GARMIN_SECRETS_TOKEN secret, so the sync may stop working. See docs/GARMIN.md.")
        return 0
    why = ""
    for attempt in range(3):
        try:
            save(new, os.environ["GITHUB_REPOSITORY"], token, call)
            print("Saved the renewed Garmin tokens to the GARMIN_TOKENS secret.")
            return 0
        except urllib.error.HTTPError as e:
            why = f"HTTP {e.code}"
            if e.code in (401, 403, 404):
                why += "; GARMIN_SECRETS_TOKEN is expired, or lacks Secrets: Read and write on this repository"
                break
        except OSError as e:
            why = type(e).__name__
        if attempt < 2:
            time.sleep(pause)
    print(f"::error::Could not save the renewed Garmin tokens ({why}). See docs/GARMIN.md.")
    return 1


def check_step() -> int:
    marker = rejected_marker()
    if marker and os.path.exists(marker):
        print("::error::Garmin rejected the login. Run pipelines/garmin/garmin_login.py on your "
              "computer and replace the GARMIN_TOKENS secret (docs/GARMIN.md).")
        return 1
    print("Garmin login OK (or not refused).")
    return 0


if __name__ == "__main__":
    sys.exit(check_step() if "--check" in sys.argv[1:] else save_step())
