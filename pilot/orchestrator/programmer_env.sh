#!/usr/bin/env bash
# CHG-1031: environment of the programmer routine "Programador LF".
#
# Continuity design CHG-1025, §2.1 (owner decisions 17/12/2026): the
# programmer never has the exam key nor the prototype key, works on a clone
# without the exam paths, and signs its commits with its own git identity.
#
#   bash pilot/orchestrator/programmer_env.sh check
#       Fails with PROGRAMMER_ENV_HAS_SECRET:<variable> when a forbidden key
#       variable exists in the environment (its value is never printed).
#   bash pilot/orchestrator/programmer_env.sh clone <dir>
#       After "check": a full-history, blob-less clone of main whose working
#       tree leaves out pilot/holdouts/ and pilot/runs/*/claude_meta/, with
#       only main fetched (no exam/* or lf/exam/* branches), and the routine's
#       git identity. Ends with PROGRAMMER_ENV_READY.
#   bash pilot/orchestrator/programmer_env.sh verify <dir>
#       Re-checks an existing clone (no exam paths on disk, no exam branches,
#       identity) and the GitHub identity: with expected_login set in
#       programmer_v1.json, any other login fails (PROGRAMMER_IDENTITY_MISMATCH);
#       while it is null the identity is the owner's, provisional (owner
#       decision 3, debt P3), and it says so (PROGRAMMER_IDENTITY_PROVISIONAL).
#
# Never prints a key, never writes outside <dir>, never touches the repo.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
config="$here/programmer_v1.json"
repo_url="https://github.com/paulozterra/lf-programming-sandbox"
raw_url="https://raw.githubusercontent.com/paulozterra/lf-programming-sandbox/main/pilot/orchestrator"
if [ ! -f "$config" ]; then
  # Run before any clone (downloaded alone from main): read the config from main too.
  config="$(mktemp)"
  trap 'rm -f "$config"' EXIT
  curl --fail --location --silent --show-error "$raw_url/programmer_v1.json" --output "$config"
fi

cfg() { python3 -c 'import json,sys; v=json.load(open(sys.argv[1]))
for k in sys.argv[2].split("."): v=v[k]
print(v if not isinstance(v,list) else "\n".join(v))' "$config" "$1"; }

check_env() {
  local name
  while IFS= read -r name; do
    [ -n "$name" ] || continue
    if printenv "$name" >/dev/null 2>&1; then
      echo "PROGRAMMER_ENV_HAS_SECRET:$name" >&2
      exit 1
    fi
  done < <(cfg forbidden_env)
  echo "PROGRAMMER_ENV_NO_SECRET"
}

verify_clone() {
  local dir="$1"
  [ -d "$dir/.git" ] || { echo "PROGRAMMER_ENV_NOT_READY:clone" >&2; exit 1; }
  [ "$(git -C "$dir" rev-parse --is-shallow-repository)" = false ] \
    || { echo "PROGRAMMER_ENV_NOT_READY:shallow" >&2; exit 1; }
  if [ -e "$dir/pilot/holdouts" ] || compgen -G "$dir/pilot/runs/*/claude_meta" >/dev/null; then
    echo "PROGRAMMER_ENV_NOT_READY:exam-paths-on-disk" >&2; exit 1
  fi
  if git -C "$dir" for-each-ref --format='%(refname)' | grep -Eq '^refs/(remotes/origin|heads)/(lf/)?exam/'; then
    echo "PROGRAMMER_ENV_NOT_READY:exam-branches" >&2; exit 1
  fi
  [ "$(git -C "$dir" config user.email)" = "$(cfg git_identity.email)" ] \
    || { echo "PROGRAMMER_ENV_NOT_READY:git-identity" >&2; exit 1; }
  local expected login
  expected="$(cfg github_identity.expected_login)"
  login="$(gh api user --jq .login 2>/dev/null || true)"
  if [ "$expected" != "None" ]; then
    [ "$login" = "$expected" ] || { echo "PROGRAMMER_IDENTITY_MISMATCH" >&2; exit 1; }
  else
    echo "PROGRAMMER_IDENTITY_PROVISIONAL:owner"
  fi
  echo "PROGRAMMER_ENV_READY"
}

case "${1:-}" in
  check)
    check_env
    ;;
  clone)
    dir="${2:?usage: programmer_env.sh clone <dir>}"
    check_env
    [ ! -e "$dir" ] || { echo "PROGRAMMER_ENV_NOT_READY:dir-exists" >&2; exit 1; }
    git clone --quiet --filter=blob:none --no-checkout --single-branch --branch main "$repo_url" "$dir"
    git -C "$dir" sparse-checkout init --no-cone
    {
      echo '/*'
      while IFS= read -r path; do [ -n "$path" ] && echo "!$path"; done < <(cfg sparse_excludes)
    } | git -C "$dir" sparse-checkout set --no-cone --stdin
    git -C "$dir" checkout --quiet main
    git -C "$dir" config user.name "$(cfg git_identity.name)"
    git -C "$dir" config user.email "$(cfg git_identity.email)"
    verify_clone "$dir"
    ;;
  verify)
    check_env
    verify_clone "${2:?usage: programmer_env.sh verify <dir>}"
    ;;
  *)
    echo "usage: programmer_env.sh check | clone <dir> | verify <dir>" >&2
    exit 2
    ;;
esac
