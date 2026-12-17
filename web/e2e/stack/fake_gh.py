#!/usr/bin/env python3
"""Stands in for the GitHub CLI in the end-to-end tests: device sign-in, status, sign-out. "Signed in" is
a marker file.

Device sign-in waits until the test creates `github.approve` next to the marker, which plays the part of
the user entering the code on github.com.
"""

import json
import os
import sys
import time
from pathlib import Path

STATE = Path(os.environ["E2E_CLI_STATE"])
MARKER = STATE / "github.signed-in"
APPROVE = STATE / "github.approve"


def main() -> int:
    args = sys.argv[1:]
    if args[:2] == ["auth", "token"]:
        print("gho_not-a-real-token" if MARKER.exists() else "no oauth token found for github.com")
        return 0 if MARKER.exists() else 1
    if args[:2] == ["auth", "status"]:
        print("github.com\n  ✓ Logged in to github.com account octo-dev (hosts.yml)" if MARKER.exists()
              else "You are not logged into any GitHub hosts.")
        return 0
    if args[:2] == ["auth", "login"]:
        APPROVE.unlink(missing_ok=True)
        print("! First copy your one-time code: WXYZ-1234")
        print("Open this URL to continue in your web browser: https://github.example/login/device", flush=True)
        for _ in range(600):
            if APPROVE.exists():
                APPROVE.unlink()
                MARKER.touch()
                print("✓ Authentication complete.")
                return 0
            time.sleep(0.1)
        print("error: device sign-in timed out")
        return 1
    if args[:2] == ["api", "user"]:
        print(json.dumps({"login": "octo-dev", "id": 4242, "name": "Octo Dev"}))
    elif args[:2] == ["auth", "logout"]:
        MARKER.unlink(missing_ok=True)
    return 0  # `auth setup-git` and anything else: nothing to do


if __name__ == "__main__":
    sys.exit(main())
