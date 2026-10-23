#!/usr/bin/env bash
# A throwaway PBNify for the browser tests (e2e/): fake providers, SQLite, eager tasks, three deployed demo sites
# and the users the tests sign in as. Serves on 127.0.0.1:8000 in the background; the frontend must be built.
#   deploy/ci/e2e-stand.sh <state dir>
set -euo pipefail

state=${1:?usage: e2e-stand.sh <state dir>}
cd "$(dirname "$0")/../.."
mkdir -p "$state"
key="e2e-$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
export DJANGO_SECRET_KEY="$key" DJANGO_DEBUG=1 \
	PBNIFY_DATA_DIR="$state/data" DATABASE_URL="sqlite:///$state/db.sqlite3" AIGEN_PROVIDER=fake \
	CELERY_TASK_ALWAYS_EAGER=1 REQUIRE_2FA=0 RATE_LIMIT_BACKEND=memory DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost

uv run python manage.py migrate -v0
for site in one.test two.test three.test; do
	uv run python manage.py launch_demo "$site" --brand "Notes of $site" | tail -n 1
done
uv run python manage.py shell -c "
from django.contrib.auth.models import User
User.objects.create_superuser('e2e', password='e2e-pass-123')
User.objects.create_superuser('aiadmin', password='ai-admin-pass-1')
User.objects.create_user('aiop', password='ai-op-pass-1', is_staff=True)
"
nohup uv run python manage.py runserver 127.0.0.1:8000 --noreload >"$state/server.log" 2>&1 &
for _ in $(seq 60); do
	curl -sf -o /dev/null http://127.0.0.1:8000/login && echo "stand up" && exit 0
	sleep 1
done
cat "$state/server.log" >&2
exit 1
