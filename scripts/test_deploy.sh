#!/usr/bin/env bash
# Tests for scripts/deploy.sh: real git repositories stand in for Jenkins' workspace and the server's checkout, and a
# fake `docker` records what the script asks for (and can simulate a failed health check). Needs only bash and git.
# Covers: a normal deploy, deploys not switched on, a server that cannot fast-forward, rollback after a failed health
# check, and re-running the same commit. Run: bash scripts/test_deploy.sh (Jenkins runs it before the Deploy stage).
# shellcheck disable=SC2034  # rc, before and prev are read inside the quoted conditions that check() evaluates
set -uo pipefail
DEPLOY_SH="$(cd "$(dirname "$0")" && pwd)/deploy.sh"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.invalid GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.invalid
export DEPLOY_HEALTH_TRIES=2 DEPLOY_HEALTH_DELAY=0

# Fake docker: logs each call; health checks succeed unless FAKE_UNHEALTHY_UNTIL_REBUILD > rebuilds so far.
mkdir -p "$T/bin"
cat > "$T/bin/docker" <<'SH'
#!/usr/bin/env bash
echo "docker $*" >> "$FAKE_LOG"
if [ "$1 $2" = "compose up" ]; then echo x >> "$FAKE_LOG.rebuilds"; fi
if [ "$1 $2 $3 $4 $5" = "compose exec -T nginx wget" ]; then
  n=$(wc -l < "$FAKE_LOG.rebuilds" 2>/dev/null || echo 0)
  [ "$n" -ge "${FAKE_HEALTHY_FROM_REBUILD:-1}" ] || exit 1
fi
if [ "$1 $2 $3 $4 $5" = "compose exec -T postgres psql" ]; then cat > /dev/null; fi
exit 0
SH
chmod +x "$T/bin/docker"
export PATH="$T/bin:$PATH"

setup() {   # origin with commit A; server checkout at A (with .env and a local ldif edit); workspace at B
  rm -rf "$T/origin" "$T/server" "$T/ws" "$T/log"*
  git init -q -b main "$T/origin" && cd "$T/origin" || exit 1
  mkdir -p db/post ldap backend && echo v1 > backend/app.py && echo pw > ldap/bootstrap.ldif && echo "-- r1" > db/post/07_x.sql
  echo x > .env.example
  git add -A && git commit -qm A
  git clone -q "$T/origin" "$T/server" && echo "SECRET=1" > "$T/server/.env" && echo "pw-changed-on-server" > "$T/server/ldap/bootstrap.ldif"
  git clone -q "$T/origin" "$T/ws" && cd "$T/ws" && echo v2 > backend/app.py && echo "-- r2" > db/post/07_x.sql && git commit -qam B
  export FAKE_LOG="$T/log"
}
pass=0; fail=0
check() { if eval "$2"; then echo "  ok   $1"; pass=$((pass+1)); else echo "  FAIL $1"; fail=$((fail+1)); fi; }

echo "1. happy path"
setup; cd "$T/ws" && DEPLOY_DIR="$T/server" bash "$DEPLOY_SH" > "$T/out" 2>&1; rc=$?
check "exits 0" '[ $rc -eq 0 ]'
check "server moved to the tested commit" '[ "$(git -C "$T/server" rev-parse HEAD)" = "$(git -C "$T/ws" rev-parse HEAD)" ]'
check "changed SQL file applied" 'grep -q "exec -T postgres psql" "$T/log"'
check "only backend, frontend, nginx rebuilt" 'grep -q "compose up -d --build --no-deps backend frontend nginx" "$T/log" && ! grep -q "jenkins\|keycloak\|gitea\|ldap" "$T/log"'
check "server-only edits kept (.env, ldif)" '[ -f "$T/server/.env" ] && grep -q changed-on-server "$T/server/ldap/bootstrap.ldif"'
check "says deployed" 'grep -q "Deployed" "$T/out"'

echo "2. not switched on (no DEPLOY_DIR)"
setup; cd "$T/ws" && env -u DEPLOY_DIR bash "$DEPLOY_SH" > "$T/out" 2>&1; rc=$?
check "exits 0 and only validates compose" '[ $rc -eq 0 ] && grep -q "compose config -q" "$T/log" && ! grep -q "compose up" "$T/log"'
check "server untouched" '[ "$(git -C "$T/server" rev-parse HEAD)" = "$(git -C "$T/origin" rev-parse HEAD)" ]'

echo "3. someone committed on the server (cannot fast-forward)"
setup; cd "$T/server" && echo hotfix > backend/hotfix.py && git add backend/hotfix.py && git commit -qm hotfix; before=$(git rev-parse HEAD)
cd "$T/ws" && DEPLOY_DIR="$T/server" bash "$DEPLOY_SH" > "$T/out" 2>&1; rc=$?
check "exits 1 with an explanation" '[ $rc -eq 1 ] && grep -q "Cannot move" "$T/out"'
check "server unchanged, nothing rebuilt" '[ "$(git -C "$T/server" rev-parse HEAD)" = "$before" ] && ! grep -q "compose up" "$T/log" 2>/dev/null'

echo "4. new version unhealthy -> rollback"
setup; prev=$(git -C "$T/server" rev-parse HEAD)
cd "$T/ws" && FAKE_HEALTHY_FROM_REBUILD=2 DEPLOY_DIR="$T/server" bash "$DEPLOY_SH" > "$T/out" 2>&1; rc=$?
check "exits 1" '[ $rc -eq 1 ]'
check "code rolled back to the previous commit" '[ "$(git -C "$T/server" rev-parse HEAD)" = "$prev" ] && grep -q "v1" "$T/server/backend/app.py"'
check "rebuilt twice (new, then rollback) and reports it" '[ "$(wc -l < "$T/log.rebuilds")" -eq 2 ] && grep -q "Rolled back" "$T/out"'
check "server-only edits survive the rollback" '[ -f "$T/server/.env" ] && grep -q changed-on-server "$T/server/ldap/bootstrap.ldif"'

echo "5. Jenkins-style detached checkout"
setup; cd "$T/ws" && git checkout -q --detach && DEPLOY_DIR="$T/server" bash "$DEPLOY_SH" > "$T/out" 2>&1; rc=$?
check "deploys the detached commit" '[ $rc -eq 0 ] && [ "$(git -C "$T/server" rev-parse HEAD)" = "$(git -C "$T/ws" rev-parse HEAD)" ]'

echo "6. re-running the same commit"
setup; cd "$T/ws" && DEPLOY_DIR="$T/server" bash "$DEPLOY_SH" > /dev/null 2>&1; rm -f "$T/log"*
DEPLOY_DIR="$T/server" bash "$DEPLOY_SH" > "$T/out" 2>&1; rc=$?
check "exits 0, no SQL re-applied" '[ $rc -eq 0 ] && ! grep -q "postgres psql" "$T/log"'

echo "passed $pass, failed $fail"
[ "$fail" -eq 0 ]
