#!/usr/bin/env bash
# Automatic deploy, run by Jenkins as the last stage of a green build on main (see Jenkinsfile).
#
# On the shared server, Jenkins can see the server's checkout at DEPLOY_DIR (docker-compose.deploy.yml mounts it at
# the same path, so Compose's bind mounts resolve to the same host folders). This script then:
#   1. moves that checkout forward to exactly the commit Jenkins just tested (fetched from Jenkins' own workspace),
#      refusing if it cannot fast-forward (someone changed code on the server);
#   2. applies any database rule files (db/post/*.sql) that changed; they are written to be safe to re-run;
#   3. rebuilds and restarts backend, frontend and nginx only (never Jenkins itself, the databases, Keycloak, LDAP or
#      Gitea);
#   4. checks the API and frontend answer, and rolls the code back to the previous commit if they do not.
# Without DEPLOY_DIR (laptops, or a server where deploys are not switched on) it only validates the Compose file.
set -euo pipefail

WORKSPACE="$(pwd)"
COMMIT="$(git -C "$WORKSPACE" rev-parse HEAD)"

if [ -z "${DEPLOY_DIR:-}" ] || [ ! -f "${DEPLOY_DIR}/.env" ]; then
  echo ">> No DEPLOY_DIR with a .env here: automatic deploy is not switched on. Validating the Compose file only."
  cp .env.example .env
  docker compose config -q
  exit 0
fi

cd "$DEPLOY_DIR"
export COMPOSE_PROJECT_NAME=securehr   # the live stack (the Jenkinsfile's default name is for throwaway checks)
git_() { git -c safe.directory="$DEPLOY_DIR" "$@"; }

PREVIOUS="$(git_ rev-parse HEAD)"
if [ "$PREVIOUS" = "$COMMIT" ]; then
  echo ">> The server already runs $COMMIT. Rebuilding anyway, so a re-run always leaves the site on this commit."
fi

echo ">> 1/4 Updating $DEPLOY_DIR from ${PREVIOUS:0:7} to ${COMMIT:0:7}"
# Fetch the workspace's HEAD (Jenkins checks out a detached commit; fetching HEAD by name always works, a bare commit
# id may be refused) and make sure it is exactly the commit that was tested.
git_ fetch --quiet "$WORKSPACE" HEAD
if [ "$(git_ rev-parse FETCH_HEAD)" != "$COMMIT" ]; then
  echo "!! Fetched $(git_ rev-parse --short FETCH_HEAD), expected ${COMMIT:0:7}. Nothing was changed."; exit 1
fi
if ! git_ merge --ff-only --quiet "$COMMIT"; then
  echo "!! Cannot move the server's checkout forward to ${COMMIT:0:7}: it has commits or edits that are not in the"
  echo "   tested history. Nothing was changed. On the server, look at 'git status' and 'git log' in $DEPLOY_DIR,"
  echo "   commit or undo the changes (server-only files like .env are not affected), then re-run this build."
  exit 1
fi

echo ">> 2/4 Database rules"
changed_sql="$(git_ diff --name-only "$PREVIOUS" "$COMMIT" -- 'db/post/*.sql' | sort)"
if [ -z "$changed_sql" ]; then
  echo "   none changed"
else
  for f in $changed_sql; do
    if [ -f "$f" ]; then
      echo "   applying $f"
      docker compose exec -T postgres psql -U postgres -d employees -v ON_ERROR_STOP=1 -q < "$f"
    fi
  done
fi

rebuild() {
  docker compose up -d --build --no-deps backend frontend nginx
  docker compose restart nginx   # pick up the new backend/frontend addresses
}

healthy() {   # up to 30 tries, 5 s apart (overridable, for the script's own tests)
  for _ in $(seq 1 "${DEPLOY_HEALTH_TRIES:-30}"); do
    if docker compose exec -T nginx wget -q -O /dev/null http://backend:8000/health \
       && docker compose exec -T nginx wget -q -O /dev/null http://frontend:5173/; then
      return 0
    fi
    sleep "${DEPLOY_HEALTH_DELAY:-5}"
  done
  return 1
}

echo ">> 3/4 Rebuilding backend, frontend and nginx"
if rebuild && { echo ">> 4/4 Health check"; healthy; }; then
  echo ">> Deployed ${COMMIT:0:7}. The live site is up to date."
  exit 0
fi

echo "!! The new version did not come up healthy. Rolling the code back to ${PREVIOUS:0:7}."
git_ reset --keep --quiet "$PREVIOUS"
if rebuild && healthy; then
  echo "!! Rolled back: the live site runs ${PREVIOUS:0:7} again. Database rule changes, if any, were not undone."
else
  echo "!! Rollback did not come up healthy either. Check 'docker compose ps' and the logs on the server now."
fi
exit 1
