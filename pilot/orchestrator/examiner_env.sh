#!/usr/bin/env bash
# CHG-0755 (A1): the examiner's session gets the same command environment as
# the Worker job (.github/workflows/worker-native.yml), so that publish_exam.py,
# which runs the hidden exam with the vendor executor (fixed PATH
# /usr/local/bin:/usr/bin:/bin, empty HOME, no inherited variables), finds
# exactly what the Worker finds. Versioned; never improvise it by hand.
#
#   bash pilot/orchestrator/examiner_env.sh          # prepare + smoke test
#   bash pilot/orchestrator/examiner_env.sh --check  # smoke test only, no change
#   exit 0 EXAMINER_ENV_READY; 1 EXAMINER_ENV_NOT_READY:<what>; 3 (CHG-0912)
#   EXAMINER_ENV_PARTIAL:chromium-pinned-build:<code> (no FRONTEND lot)
#   . /tmp/lf-examiner.env                           # DB_* and JAVA_HOME for publish_exam.py
#
# Worker steps reproduced, in the same order:
#   T13  pinned Python runtime /tmp/lf-python-runtime + lf-python wrapper
#   EX6  java/javac/jar (Java 21) and mvn linked into the fixed PATH
#   T57  global Maven settings with the Google mirror of Maven Central
#   CP1.1 node/npm (Node 22) and psql/pg_isready linked into the fixed PATH
#   disposable PostgreSQL pilot/pilot@127.0.0.1:5432/pilot (local, never a secret)
#   Playwright Chromium headless shell in /tmp/lf-playwright-browsers
#   the Worker's smoke tests with env -i PATH=/usr/local/bin:/usr/bin:/bin
# Session-only additions (documented in EXAMINADOR_AUTOMATICO.md):
#   - foreign sitecustomize/usercustomize: NEUTRALIZED inside the runtime (a
#     .pth that runs before site imports them) and verified by the smoke test;
#   - npm: when the registry is reachable only through a CA that Node does not
#     bundle (egress gateway), npm's builtin config trusts the system bundle;
#   - Chromium (CHG-0912): if Playwright's CDN is refused, the same pinned
#     archive comes from this repository's release asset, checked against
#     chromium_pin.json; only if that fails too is the image's headless shell
#     linked (lots without the browser only: exit 3, EXAMINER_ENV_PARTIAL).
# It never installs Java, Node or PostgreSQL: if Java 21 or Node 22 is
# missing it fails naming what is missing. Idempotent.
set -uo pipefail

BIN_DIR="${LF_EXAMINER_BIN_DIR:-/usr/local/bin}"              # test hook only
FIXED_PATH="${LF_EXAMINER_FIXED_PATH:-/usr/local/bin:/usr/bin:/bin}"  # test hook only
RUNTIME=/tmp/lf-python-runtime
BROWSERS=/tmp/lf-playwright-browsers
ENV_FILE="${LF_EXAMINER_ENV_FILE:-/tmp/lf-examiner.env}"
DB_URL_LOCAL="jdbc:postgresql://127.0.0.1:5432/pilot"
PG_URL_LOCAL="postgresql://pilot:pilot@127.0.0.1:5432/pilot"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
RUNTIME_MODULES="yaml, jsonschema, openapi_spec_validator, playwright.sync_api"

log() { printf '[examiner_env] %s\n' "$*" >&2; }
die() { printf 'EXAMINER_ENV_NOT_READY:%s\n' "$1"; log "$2"; exit 1; }
as_root() { if [ "$(id -u)" = 0 ]; then "$@"; else sudo -n "$@"; fi; }
isolated() { local h; h="$(mktemp -d)"; env -i PATH="$FIXED_PATH" HOME="$h" LANG=C.UTF-8 "$@"; local rc=$?; rm -rf "$h"; return $rc; }

# ---------------------------------------------------------------- smoke test
# Same checks as worker-native.yml (T13, EX6, CP1.1 and the Chromium launch),
# all of them, so the message names every missing piece at once.
smoke() {
  local missing=() b
  for b in lf-python java javac jar mvn node npm psql pg_isready; do
    [ "$(env -i PATH="$FIXED_PATH" /bin/sh -c "command -v $b")" = "$BIN_DIR/$b" ] || missing+=("$b")
  done
  if [[ " ${missing[*]} " != *" lf-python "* ]]; then
    isolated lf-python -c "import $RUNTIME_MODULES" >/dev/null 2>&1 || missing+=("python-runtime")
    isolated lf-python -c 'import sys
bad = [n for n in ("sitecustomize", "usercustomize") if getattr(sys.modules.get(n), "__file__", None)]
raise SystemExit(1 if bad else 0)' >/dev/null 2>&1 || missing+=("sitecustomize")
    isolated env PLAYWRIGHT_BROWSERS_PATH="$BROWSERS" lf-python -c 'from playwright.sync_api import sync_playwright
p = sync_playwright().start(); b = p.chromium.launch(headless=True); b.close(); p.stop()' \
      >/dev/null 2>&1 || missing+=("chromium")
  fi
  if [[ " ${missing[*]} " != *" java "* ]]; then
    isolated /bin/sh -c 'test -z "${JAVA_HOME:-}"' || missing+=("java-home-leak")
    isolated java -version 2>&1 | grep -Eq 'version "21([.+_-]|")' || missing+=("java21")
  fi
  # CHG-0775: publish_exam's visible preflight (and the browser gate's
  # `mvn spring-boot:run`) runs with the SESSION environment, after
  # `. $ENV_FILE`, not under env -i: the JAVA_HOME it sees (the file's, else
  # the session's) must be a Java 21, as the Worker's setup-java sets it.
  # Unset is fine (mvn then uses the java of PATH).
  local session_jh="${JAVA_HOME:-}" file_jh=""
  [ -r "$ENV_FILE" ] && file_jh="$(sed -n 's/^export JAVA_HOME=//p' "$ENV_FILE" | tail -1)"
  [ -n "$file_jh" ] && session_jh="$file_jh"
  if [ -n "$session_jh" ]; then
    { [ -x "$session_jh/bin/java" ] && "$session_jh/bin/java" -version 2>&1 \
        | grep -Eq 'version "21([.+_-]|")'; } || missing+=("session-java-home")
  fi
  if [[ " ${missing[*]} " != *" mvn "* ]]; then
    local mv; mv="$(isolated mvn -v 2>&1)"
    { printf '%s\n' "$mv" | grep -Eq 'Apache Maven ' \
      && printf '%s\n' "$mv" | grep -Eq 'Java version: 21([.+_-]|[, ]|$)'; } || missing+=("mvn-java21")
  fi
  if [[ " ${missing[*]} " != *" node "* ]]; then
    isolated node --version 2>/dev/null | grep -Eq '^v22\.' || missing+=("node22")
  fi
  if [[ " ${missing[*]} " != *" npm "* ]]; then
    isolated npm --version >/dev/null 2>&1 || missing+=("npm-run")
  fi
  if [[ " ${missing[*]} " != *" pg_isready "* ]]; then
    isolated pg_isready -h 127.0.0.1 -p 5432 -U pilot -d pilot >/dev/null 2>&1 || missing+=("database")
  fi
  if [[ " ${missing[*]} " != *" psql "* && " ${missing[*]} " != *" database "* ]]; then
    [ "$(isolated psql -w -X -v ON_ERROR_STOP=1 "$PG_URL_LOCAL" -Atqc 'SELECT 1' 2>/dev/null)" = 1 ] \
      || missing+=("database-login")
  fi
  if [ ${#missing[@]} -gt 0 ]; then
    local IFS=,
    printf 'EXAMINER_ENV_NOT_READY:%s\n' "${missing[*]}"
    return 1
  fi
  # CHG-0912: ready, but Chromium is not the pinned build (chromium_pin.json):
  # usable only for lots that do not use the browser (publish_exam refuses
  # the others). Typed, never silent.
  local verified status
  verified="$(isolated env PLAYWRIGHT_BROWSERS_PATH="$BROWSERS" lf-python "$HERE/chromium_pin.py" verify --browsers "$BROWSERS" 2>/dev/null)"
  status=$?
  if [ -n "${CHROMIUM_UNPINNED:-}" ] || [ "$status" -ne 0 ]; then
    [ -n "${CHROMIUM_UNPINNED:-}" ] || CHROMIUM_UNPINNED="$(printf '%s\n' "$verified" | sed -n 's/.*"status": "\(CHROMIUM_PIN_[A-Z_]*\)".*/\1/p' | tail -1)"
    printf 'EXAMINER_ENV_PARTIAL:chromium-pinned-build:%s\n' "${CHROMIUM_UNPINNED:-CHROMIUM_PIN_NOT_PINNED}"
    return 3
  fi
  printf 'EXAMINER_ENV_READY\n'
}

if [ "${1:-}" = "--check" ]; then
  smoke; exit $?
fi
[ $# -eq 0 ] || { echo "usage: $0 [--check]" >&2; exit 2; }

link() {  # link <name> <resolved target>: the Worker's "sudo ln -sfn"
  [ -x "$2" ] || die "$1" "not executable: $2"
  [ "$(readlink "$BIN_DIR/$1" 2>/dev/null)" = "$2" ] || as_root ln -sfn "$2" "$BIN_DIR/$1" \
    || die "$1" "cannot link $BIN_DIR/$1"
}

# First candidate (explicit variable, then every directory of the session PATH)
# whose version matches; never installs anything.
pick() {  # pick <binary> <version regex> <version argv...>; prints resolved path
  local name="$1" want="$2"; shift 2
  local dir cand seen=" "
  local IFS=:
  for dir in $PATH; do
    [ -n "$dir" ] && [ -x "$dir/$name" ] || continue
    cand="$(readlink -f "$dir/$name")"
    [[ "$seen" == *" $cand "* ]] && continue
    seen+="$cand "
    if "$cand" "$@" 2>&1 | grep -Eq "$want"; then printf '%s\n' "$cand"; return 0; fi
  done
  return 1
}

# ---------------------------------------------------------------- T13 Python
log "T13: pinned Python runtime ($RUNTIME) and lf-python wrapper"
PY="${LF_EXAMINER_PYTHON:-$(command -v python3.12 || true)}"
[ -n "$PY" ] && "$PY" -c 'import sys; raise SystemExit(sys.version_info[:2] != (3, 12))' \
  || die "python3.12" "the Worker runtime is Python 3.12; none found (set LF_EXAMINER_PYTHON)"
if [ ! -x "$RUNTIME/bin/python" ] || ! "$RUNTIME/bin/python" -c 'import sys; raise SystemExit(sys.version_info[:2] != (3, 12))' 2>/dev/null; then
  rm -rf "$RUNTIME"
  "$PY" -m venv "$RUNTIME" || die "python-runtime" "cannot create $RUNTIME"
fi
"$RUNTIME/bin/python" -m pip install --disable-pip-version-check --no-input -q \
  -r "$REPO/pilot/worker_v08/python_runtime_requirements.txt" || die "python-runtime" "pip install failed"
# Neutralize any sitecustomize/usercustomize outside the runtime (the image's
# or one left by an earlier session): site.py processes .pth files before it
# imports them, so the empty placeholders win; the smoke test verifies it.
SITE="$("$RUNTIME/bin/python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
printf '%s\n' "import sys, types; [sys.modules.setdefault(n, types.ModuleType(n)) for n in ('sitecustomize', 'usercustomize')]" \
  > "$SITE/00_lf_no_sitecustomize.pth"
WRAPPER="$(mktemp)"
"$RUNTIME/bin/python" "$REPO/pilot/worker_v08/install_lf_python.py" --output "$WRAPPER" \
  && as_root install -m 755 "$WRAPPER" "$BIN_DIR/lf-python" || die "lf-python" "cannot install wrapper"
rm -f "$WRAPPER"

# ---------------------------------------------------------------- EX6 Java 21
log "EX6: Java 21 and Maven in the fixed PATH"
JAVA_BIN=""
for home in "${JAVA_HOME:-}" "${JAVA_HOME_21_X64:-}"; do
  [ -n "$home" ] && [ -x "$home/bin/java" ] && "$home/bin/java" -version 2>&1 | grep -Eq 'version "21([.+_-]|")' \
    && { JAVA_BIN="$(readlink -f "$home/bin/java")"; break; }
done
[ -n "$JAVA_BIN" ] || JAVA_BIN="$(pick java 'version "21([.+_-]|")' -version)" \
  || die "java21" "Java 21 not found (JAVA_HOME, JAVA_HOME_21_X64 or PATH); install it, this script does not"
J21="$(dirname "$(dirname "$JAVA_BIN")")"
for tool in java javac jar; do link "$tool" "$(readlink -f "$J21/bin/$tool")"; done
MVN="$(command -v mvn || true)"
[ -n "$MVN" ] || die "mvn" "Maven not found in PATH; install it, this script does not"
MVN="$(readlink -f "$MVN")"
link mvn "$MVN"

# ---------------------------------------------------------------- T57 mirror
log "T57: global Maven settings (Google mirror of Maven Central, Central fallback)"
MAVEN_HOME="$(JAVA_HOME="$J21" "$MVN" -v 2>/dev/null | sed -n 's/^Maven home: //p')"
[ -n "$MAVEN_HOME" ] && [ -d "$MAVEN_HOME/conf" ] || die "maven-home" "cannot resolve Maven home"
SETTINGS="$(mktemp)"
cat > "$SETTINGS" <<'XML'
<settings xmlns="http://maven.apache.org/SETTINGS/1.2.0">
  <profiles>
    <profile>
      <id>lf-maven-mirror</id>
      <properties>
        <aether.remoteRepositoryFilter.prefixes>false</aether.remoteRepositoryFilter.prefixes>
      </properties>
      <repositories>
        <repository>
          <id>google-maven-central</id>
          <url>https://maven-central.storage-download.googleapis.com/maven2/</url>
          <releases><enabled>true</enabled></releases>
          <snapshots><enabled>false</enabled></snapshots>
        </repository>
      </repositories>
      <pluginRepositories>
        <pluginRepository>
          <id>google-maven-central</id>
          <url>https://maven-central.storage-download.googleapis.com/maven2/</url>
          <releases><enabled>true</enabled></releases>
          <snapshots><enabled>false</enabled></snapshots>
        </pluginRepository>
      </pluginRepositories>
    </profile>
  </profiles>
  <activeProfiles>
    <activeProfile>lf-maven-mirror</activeProfile>
  </activeProfiles>
</settings>
XML
cmp -s "$SETTINGS" "$MAVEN_HOME/conf/settings.xml" \
  || as_root install -m 644 "$SETTINGS" "$MAVEN_HOME/conf/settings.xml" || die "maven-settings" "cannot write settings.xml"
rm -f "$SETTINGS"

# ---------------------------------------------------------------- CP1.1 Node
log "CP1.1: Node 22, npm, psql and pg_isready in the fixed PATH"
NODE_BIN="$(pick node '^v22\.' --version)" \
  || die "node22" "Node 22 not found in PATH; install it, this script does not"
link node "$NODE_BIN"
# npm of that same Node installation (the Worker links the npm that setup-node
# put next to node 22).
[ -x "$(dirname "$NODE_BIN")/npm" ] || die "npm" "no npm next to $NODE_BIN"
NPM_BIN="$(readlink -f "$(dirname "$NODE_BIN")/npm")"
link npm "$NPM_BIN"
for b in psql pg_isready; do
  src="$(command -v "$b" || true)"
  [ -n "$src" ] || die "$b" "$b not found in PATH; install the PostgreSQL client, this script does not"
  link "$b" "$(readlink -f "$src")"
done

# npm under env -i only trusts Node's bundled CAs. Where the registry is
# reached through an egress gateway with its own CA (examiner container), the
# builtin npmrc trusts the system bundle (managed block, replaced each run).
if ! isolated npm ping >/dev/null 2>&1; then
  NPMRC="$(dirname "$(dirname "$NPM_BIN")")/npmrc"
  [ -f /etc/ssl/certs/ca-certificates.crt ] || die "npm-registry" "npm ping failed and there is no system CA bundle"
  log "npm ping failed with the bundled CAs: trusting the system bundle in $NPMRC"
  current="$(sed '/^# >>> lf-examiner-env/,/^# <<< lf-examiner-env/d' "$NPMRC" 2>/dev/null || true)"
  NPMRC_NEW="$(mktemp)"
  { [ -n "$current" ] && printf '%s\n' "$current"
    printf '%s\n' '# >>> lf-examiner-env (managed by pilot/orchestrator/examiner_env.sh)' \
      'cafile=/etc/ssl/certs/ca-certificates.crt' '# <<< lf-examiner-env'; } > "$NPMRC_NEW"
  as_root install -m 644 "$NPMRC_NEW" "$NPMRC" || die "npm-registry" "cannot write $NPMRC"
  rm -f "$NPMRC_NEW"
  isolated npm ping >/dev/null 2>&1 || die "npm-registry" "npm cannot reach its registry from the fixed environment"
fi

# ---------------------------------------------------------------- PostgreSQL
log "disposable PostgreSQL pilot@127.0.0.1:5432/pilot"
as_postgres() {
  if [ "$(id -u)" = 0 ]; then runuser -u postgres -- "$@"; else sudo -n -u postgres "$@"; fi
}
login() { [ "$(isolated psql -w -X "$PG_URL_LOCAL" -Atqc 'SELECT 1' 2>/dev/null)" = 1 ]; }
if ! login; then
  if ! isolated pg_isready -h 127.0.0.1 -p 5432 >/dev/null 2>&1; then
    command -v pg_lsclusters >/dev/null || die "postgres-server" "no PostgreSQL on 127.0.0.1:5432 and no local cluster to start"
    cluster="$(pg_lsclusters --no-header 2>/dev/null | awk '$3 == 5432 {print $1" "$2; exit}')"
    [ -n "$cluster" ] || die "postgres-server" "no local PostgreSQL cluster on port 5432"
    # shellcheck disable=SC2086
    as_root pg_ctlcluster $cluster start || die "postgres-server" "cannot start cluster $cluster"
    for _ in $(seq 1 30); do isolated pg_isready -h 127.0.0.1 -p 5432 >/dev/null 2>&1 && break; sleep 1; done
  fi
  # Same identity as the Worker's postgres service (POSTGRES_USER is superuser).
  as_postgres psql -X -qAtc "SELECT 1 FROM pg_roles WHERE rolname = 'pilot'" | grep -qx 1 \
    || as_postgres psql -X -qc "CREATE ROLE pilot LOGIN SUPERUSER PASSWORD 'pilot'" \
    || die "database" "cannot create role pilot"
  as_postgres psql -X -qAtc "SELECT 1 FROM pg_database WHERE datname = 'pilot'" | grep -qx 1 \
    || as_postgres psql -X -qc 'CREATE DATABASE pilot OWNER pilot' || die "database" "cannot create database pilot"
  login || die "database-login" "pilot cannot log in to 127.0.0.1:5432/pilot"
fi

# ---------------------------------------------------------------- Chromium
# CHG-0912: only the pinned build measures layout. chromium_pin.json names the
# revision that the pinned Playwright installs, the sha256 of its archive and
# of every extracted file. Sources, in order: what is installed (only if it is
# that build), Playwright's CDN exactly as the Worker downloads it, then the
# copy of the same archive kept as a release asset of this repository (the
# examiner's session cannot reach the CDN), checked byte for byte.
# The old CHROMIUM_FALLBACK (the image's headless shell linked at the pinned
# path) stays only for lots that do not use the browser: the script then ends
# with EXAMINER_ENV_PARTIAL:chromium-pinned-build:<code> (exit 3), and
# publish_exam.py refuses every lot that runs playwright_gate.py
# (EXAM_ENV_NOT_READY:chromium-pinned-build).
log "Playwright Chromium headless shell ($BROWSERS)"
launch() {
  PLAYWRIGHT_BROWSERS_PATH="$BROWSERS" "$RUNTIME/bin/python" -c 'from playwright.sync_api import sync_playwright
p = sync_playwright().start(); b = p.chromium.launch(headless=True); b.close(); p.stop()' >/dev/null 2>&1
}
pin() { "$RUNTIME/bin/python" -I "$HERE/chromium_pin.py" "$1" --browsers "$BROWSERS"; }
pinned() { pin verify >/dev/null 2>&1 && launch; }
if ! pinned; then
  pin clear >&2   # a build at the pinned path that is not the pinned build never launches
  PLAYWRIGHT_BROWSERS_PATH="$BROWSERS" "$RUNTIME/bin/python" -m playwright install --with-deps --only-shell chromium >&2
  if pinned; then
    log "Chromium: pinned build from Playwright's CDN (as the Worker)"
  else
    fetched="$(pin fetch 2>&1)"
    log "chromium_pin fetch: $fetched"
    if pinned; then
      log "Chromium: pinned build from this repository's copy (sha256 checked)"
    else
      CHROMIUM_UNPINNED="$(printf '%s\n' "$fetched" | sed -n 's/.*"status": "\(CHROMIUM_PIN_[A-Z_]*\)".*/\1/p' | tail -1)"
      [ -n "$CHROMIUM_UNPINNED" ] || CHROMIUM_UNPINNED=CHROMIUM_PIN_NOT_PINNED
      revision="$("$RUNTIME/bin/python" - <<'PY'
import json, pathlib, playwright
data = json.loads((pathlib.Path(playwright.__file__).parent / "driver/package/browsers.json").read_text())
print(next(b["revision"] for b in data["browsers"] if b["name"] == "chromium-headless-shell"))
PY
)"
      image_shell=""
      for root in "${PLAYWRIGHT_BROWSERS_PATH:-}" /opt/pw-browsers; do
        [ -n "$root" ] || continue
        image_shell="$(ls -d "$root"/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell 2>/dev/null | sort -V | tail -1)"
        [ -n "$image_shell" ] && break
      done
      [ -n "$revision" ] && [ -n "$image_shell" ] || die "chromium-pinned-build:$CHROMIUM_UNPINNED" "pinned Chromium unavailable ($CHROMIUM_UNPINNED) and no image headless shell to use"
      log "WARNING CHROMIUM_FALLBACK: pinned build $revision unavailable ($CHROMIUM_UNPINNED); the image's $image_shell is linked for lots WITHOUT the browser only"
      target="$BROWSERS/chromium_headless_shell-$revision"
      mkdir -p "$target/chrome-linux"
      ln -sfn "$image_shell" "$target/chrome-linux/headless_shell"
      touch "$target/INSTALLATION_COMPLETE" "$target/DEPENDENCIES_VALIDATED"
      launch || die "chromium" "Chromium does not launch"
    fi
  fi
fi

# ---------------------------------------------------------------- env file
# DB_*: the Worker job's disposable, local database (worker-native.yml env).
# JAVA_HOME (CHG-0775): the Java 21 linked above, as the Worker's setup-java
# sets it. The visible preflight runs with the session environment and mvn
# prefers JAVA_HOME over PATH: on a runner whose default JAVA_HOME is another
# JDK (ubuntu-24.04: Java 17), backend-package and the browser gate's backend
# failed with "release version 21 not supported" while the Worker passed.
umask 077
cat > "$ENV_FILE" <<EOF
# Written by pilot/orchestrator/examiner_env.sh. Never a real secret.
export DB_URL=$DB_URL_LOCAL
export DB_USERNAME=pilot
export DB_PASSWORD=pilot
export JAVA_HOME=$J21
EOF
log "DB_* and JAVA_HOME for publish_exam.py: . $ENV_FILE ; run it with --python $BIN_DIR/lf-python"

smoke
