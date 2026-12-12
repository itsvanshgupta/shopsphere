#!/usr/bin/env bash
# Exercise deploy.sh (success, rollback, no-previous-version) with fake docker/aws/curl.
# It writes to /opt/shopsphere, so run it only inside a throwaway container:
#   docker run --rm -v "$PWD:/repo:ro" python:3.12 bash /repo/scripts/tests/test_deploy.sh
set -uo pipefail

if [ ! -f /.dockerenv ]; then
  echo "Refusing to run outside a container."
  exit 2
fi

SOURCE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ORIGIN=/tmp/origin
FAKES=/tmp/fakes
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.invalid GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.invalid
FAILURES=0

mkdir -p "$FAKES" "$ORIGIN/scripts" "$ORIGIN/infra/mysql"

cat > "$FAKES/docker" <<'EOF'
#!/usr/bin/env bash
case "$*" in
  *"ps -q"*) echo container1 ;;
  "inspect"*"com.docker.compose.service"*) echo order-service ;;
  "inspect"*) echo healthy ;;
  "exec"*) cat >/dev/null ;;
  "login"*) cat >/dev/null ;;
esac
exit 0
EOF
# A release is "broken" when the checked-out commit contains the BROKEN marker file.
cat > "$FAKES/curl" <<'EOF'
#!/usr/bin/env bash
if [ -f /opt/shopsphere/BROKEN ]; then echo 503; else echo 200; fi
EOF
printf '#!/usr/bin/env bash\nexit 0\n' > "$FAKES/aws"
printf '#!/usr/bin/env bash\nexit 0\n' > "$FAKES/sudo"
chmod +x "$FAKES"/*
export PATH="$FAKES:$PATH"

cp "$SOURCE/scripts/deploy.sh" "$ORIGIN/scripts/deploy.sh"
printf '#!/usr/bin/env bash\nprintf "ECR_REGISTRY=fake\\nAWS_REGION=ap-south-1\\n" > /opt/shopsphere/.env\n' > "$ORIGIN/scripts/render_env.sh"
touch "$ORIGIN/docker-compose.prod.yml" "$ORIGIN/infra/mysql/ensure_databases.sql"

git -C "$ORIGIN" init -q -b main
commit() { git -C "$ORIGIN" add -A && git -C "$ORIGIN" commit -qm "$1" && git -C "$ORIGIN" rev-parse HEAD; }
GOOD="$(commit good)"
touch "$ORIGIN/BROKEN"
BAD="$(commit broken)"

deploy() {
  REPO_URL="$ORIGIN" bash "$ORIGIN/scripts/deploy.sh" "$1" > /tmp/out 2>&1
  local code=$?
  sleep 1 # let the tee process flush
  return $code
}

expect() { # description, command...
  if "${@:2}"; then echo "ok   - $1"; else echo "FAIL - $1"; sed 's/^/       /' /tmp/out; FAILURES=$((FAILURES + 1)); fi
}
fails() { ! "$@"; }
said() { grep -q "$1" /tmp/out; }
deployed() { [ "$(cat /opt/shopsphere/.deployed_tag 2>/dev/null)" = "$1" ]; }

expect "a broken first release fails" fails deploy "$BAD"
expect "  and says rollback was skipped" said "rollback skipped"
expect "a healthy release deploys" deploy "$GOOD"
expect "  and is recorded" deployed "$GOOD"
expect "a broken release fails" fails deploy "$BAD"
expect "  and is rolled back" said "ROLLED BACK to $GOOD"
expect "  and the record still points at the good release" deployed "$GOOD"
expect "  and the code on disk is the good release" test ! -f /opt/shopsphere/BROKEN

[ "$FAILURES" -eq 0 ] || exit 1
echo "All deploy.sh scenarios passed."
