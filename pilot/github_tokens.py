"""Route read token: the route's own read-only GitHub App budget (CHG-0738).

The Actions token (GITHUB_TOKEN) budget is shared by every workflow and ran
out twice (V1 and V2). Four route workflows (chain-lots CP3.6, the T9.1
watchdog, R1 reconcile and the Train handoff) may expose LF_GH_READ_TOKEN, an
installation token of a read-only GitHub App created by
actions/create-github-app-token, to the steps that read.

- read_token(): LF_GH_READ_TOKEN when present and non-empty, otherwise
  GH_TOKEN / GITHUB_TOKEN exactly as before. A missing secret or a failed
  token step leaves LF_GH_READ_TOKEN empty: nothing changes.
- Only GET reads may use it. Every write (POST, PATCH, DELETE, git push,
  gh pr create, comments, labels, dispatch) keeps GH_TOKEN, the
  github-actions[bot] identity the route's trust checks depend on.
- The token is never printed or logged.
"""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence

READ_TOKEN_ENV = "LF_GH_READ_TOKEN"

# gh api sends a body (POST by default) or another method with any of these.
_GH_API_WRITE_FLAGS = ("-X", "--method", "-f", "-F", "--field", "--raw-field", "--input")


def app_read_token(environ: Mapping[str, str] | None = None) -> str:
    """Only the App token exposed by the workflow, or "" when absent/empty."""
    env = os.environ if environ is None else environ
    return env.get(READ_TOKEN_ENV) or ""


def read_token(environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    return app_read_token(env) or env.get("GH_TOKEN") or env.get("GITHUB_TOKEN") or ""


def is_gh_rest_read(args: Sequence[str]) -> bool:
    """`gh api <path>` without a method, field or body (a GET), or
    `gh run download` (artifact list and download). Anything else is not."""
    args = tuple(args)
    if args[:3] == ("gh", "run", "download"):
        return True
    if len(args) < 3 or args[:2] != ("gh", "api"):
        return False
    return not any(arg == flag or arg.startswith(flag + "=")
                   or (flag in ("-X", "-f", "-F") and arg.startswith(flag))
                   for arg in args[2:] for flag in _GH_API_WRITE_FLAGS)


def gh_read_env(args: Sequence[str], environ: Mapping[str, str] | None = None):
    """Environment for a gh subprocess: GH_TOKEN replaced by the read token
    only for a REST read and only when LF_GH_READ_TOKEN is set; otherwise
    None (inherit the environment unchanged)."""
    env = os.environ if environ is None else environ
    token = app_read_token(env)
    if not token or not is_gh_rest_read(args):
        return None
    return {**env, "GH_TOKEN": token}
