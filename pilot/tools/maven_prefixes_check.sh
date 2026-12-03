#!/usr/bin/env bash
# CHG-0787: does Maven Resolver's prefixes filter run? Diagnostic only; it
# never changes a verdict. Kept for manual use (the CI ran it during the
# CHG-0787 rehearsal only).
#
#   bash pilot/tools/maven_prefixes_check.sh ab <pom> [--a-only]
#   bash pilot/tools/maven_prefixes_check.sh scan [<local repository>]
#
# ab: runs `mvn -B -X -f <pom> validate` like the Worker and the exams do
# (env -i, fixed PATH /usr/local/bin:/usr/bin:/bin, empty HOME, so the only
# configuration is Maven's GLOBAL settings.xml, T57). Java takes user.home
# from /etc/passwd, not from $HOME, so each run gets its own empty local
# repository with -Dmaven.repo.local (B must not leave files in ~/.m2):
#   A  with the global settings.xml as installed (expected: filter off);
#   B  with a copy of it without its <properties> block (the T57 of before
#      CHG-0787: filter on, Resolver's default).
# For each one it counts the Resolver's prefixes log lines and the
# .meta/prefixes-* files written to that empty local repository. B asks the
# remote repositories for their prefixes file, so it can wait on a 429: each
# run is capped at 150 s.
# scan: lists .meta/prefixes-* in a local repository (default ~/.m2/repository).
# Local only, no network.
set -uo pipefail

FIXED_PATH=/usr/local/bin:/usr/bin:/bin
PATTERN='prefixes for remote repository|Prefix file for remote repository'

say() {
  printf '%s\n' "$*"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then printf '%s\n' "$*" >> "$GITHUB_STEP_SUMMARY"; fi
}

prefix_files() {  # prefix_files <local repository>
  [ -d "$1" ] || return 0
  find "$1" -maxdepth 2 -path '*/.meta/prefixes*' -printf '%TY-%Tm-%TdT%TH:%TM:%TS %p\n' 2>/dev/null
}

run_one() {  # run_one <label> <pom> [extra mvn args...]; prints "<lines> <files>"
  local label="$1" pom="$2"; shift 2
  local home log lines files
  home="$(mktemp -d)"
  log="$(mktemp)"
  timeout 150 env -i PATH="$FIXED_PATH" HOME="$home" LANG=C.UTF-8 \
    mvn -B -X -f "$pom" -Dmaven.repo.local="$home/.m2/repository" "$@" validate >"$log" 2>&1
  local rc=$?
  lines="$(grep -cE "$PATTERN" "$log")"
  files="$(prefix_files "$home/.m2/repository" | wc -l | tr -d ' ')"
  {
    printf -- '- %s: mvn exit=%s, prefixes log lines=%s, .meta/prefixes-* files=%s\n' "$label" "$rc" "$lines" "$files"
    grep -E "$PATTERN" "$log" | head -5 | sed 's/^/    /'
    prefix_files "$home/.m2/repository" | sed "s|$home|~|; s|^|    |" | head -5
  } >&2
  rm -rf "$home" "$log"
  printf '%s %s\n' "$lines" "$files"
}

ab() {
  local pom="${1:-}" a_only="${2:-}"
  [ -f "$pom" ] || { echo "usage: $0 ab <pom> [--a-only]" >&2; return 2; }
  local mvn_bin maven_home global b_settings a b report
  mvn_bin="$(env -i PATH="$FIXED_PATH" /bin/sh -c 'command -v mvn')"
  [ -n "$mvn_bin" ] || { say "MAVEN_PREFIXES_CHECK_NO_MVN: mvn is not in $FIXED_PATH"; return 2; }
  maven_home="$(env -i PATH="$FIXED_PATH" mvn -v 2>/dev/null | sed -n 's/^Maven home: //p')"
  global="$maven_home/conf/settings.xml"
  [ -f "$global" ] || { say "MAVEN_PREFIXES_CHECK_NO_SETTINGS: $global"; return 2; }
  say "### Maven prefixes filter (CHG-0787)"
  say "$(env -i PATH="$FIXED_PATH" mvn -v 2>/dev/null | head -1); global settings: $global"
  say "property in global settings: $(grep -c '<aether.remoteRepositoryFilter.prefixes>false</aether.remoteRepositoryFilter.prefixes>' "$global")"
  report="$(mktemp)"
  read -r a_lines a_files < <(run_one "A (global settings as installed)" "$pom" 2>>"$report")
  if [ "$a_only" != "--a-only" ]; then
    b_settings="$(mktemp --suffix=.xml)"
    sed '/<properties>/,/<\/properties>/d' "$global" > "$b_settings"
    read -r b_lines b_files < <(run_one "B (same settings without <properties>)" "$pom" -gs "$b_settings" 2>>"$report")
    rm -f "$b_settings"
  fi
  while IFS= read -r line; do say "$line"; done < "$report"
  rm -f "$report"
  if [ "$a_lines" = 0 ] && [ "$a_files" = 0 ]; then
    if [ "$a_only" = "--a-only" ]; then say "PREFIXES_OFF: A=0/0"; return 0; fi
    if [ "$((b_lines + b_files))" -gt 0 ]; then say "PREFIXES_OFF_PROVEN: A=0/0 B=$b_lines/$b_files"; return 0; fi
    say "PREFIXES_CHECK_INCONCLUSIVE: A=0/0 B=0/0 (B shows no filter activity)"; return 1
  fi
  say "PREFIXES_STILL_ON: A=$a_lines/$a_files"
  return 1
}

scan() {
  local repo="${1:-$HOME/.m2/repository}" found
  found="$(prefix_files "$repo")"
  if [ -z "$found" ]; then say "PREFIXES_SCAN_CLEAN: no .meta/prefixes-* in $repo"; return 0; fi
  say "PREFIXES_SCAN_FOUND: $(printf '%s\n' "$found" | wc -l | tr -d ' ') in $repo"
  printf '%s\n' "$found" | head -10 | while IFS= read -r f; do say "    $f"; done
  return 1
}

case "${1:-}" in
  ab) shift; ab "$@" ;;
  scan) shift; scan "$@" ;;
  *) echo "usage: $0 ab <pom> [--a-only] | scan [<local repository>]" >&2; exit 2 ;;
esac
