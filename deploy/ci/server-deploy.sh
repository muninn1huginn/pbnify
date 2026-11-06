#!/usr/bin/env bash
# Deploy one commit of main on the host PBNify runs on; CI calls it over SSH (.forgejo/workflows/ci.yml).
#   deploy/ci/server-deploy.sh <sha>      run in the checkout the console is deployed from (its .env, secrets/)
#
# The checkout must be clean and on main (or detached after a rollback): nothing local is ever overwritten.
# main moves forward to <sha> only (fast-forward), and <sha> must be on origin/main. Then:
#   0. with PBNIFY_IMAGE_REPO in .env: the image CI built, scanned and signed for <sha> is pulled and its signature
#      checked with deploy/cosign.pub (a bad one stops the deploy); one CI did not publish (a [skip ci] commit) is
#      built here instead, and says so;
#   1. a database dump next to the daily ones, before the new code migrates anything;
#   2. ./deploy.sh: builds (or takes that image), migrates, restarts, checks the app and HTTPS itself;
#   3. a check of its own: the console's sign-in page and API answer through the proxy;
#   4. on a failure of 2 or 3, the commit that ran before is deployed again (code only: the dump is kept for
#      a manual restore, since a restore would also undo what was written since).
# The last line is "RESULT status=deployed|rolled_back|failed sha=… previous=… dump=…" for the workflow.
set -euo pipefail
# The whole script is read before it runs: a file replaced or edited meanwhile (a pull, a deploy updating its
# own checkout) cannot change what this run does halfway through.
{

sha=${1:-}
cd "$(dirname "$0")/../.."
DUMPS=var/predeploy
KEEP_DUMPS=5

previous=$(git rev-parse HEAD)
dump=""
result() {
	echo "RESULT status=$1 sha=${sha:0:12} previous=${previous:0:12} dump=${dump:-none}"
	exit "$2"
}
say() { printf '==> %s\n' "$*"; }

[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "usage: $0 <40-character sha>" >&2 && result failed 2; }
# One deploy at a time on this host. CI's own queue covers CI's runs only: a deploy started by hand (a quick one,
# or ./deploy.sh) would otherwise move the checkout and recreate the same containers beside it. Its deploy.sh
# and the rollback's run under this lock (PBNIFY_DEPLOY_LOCKED), not waiting for it.
mkdir -p var
exec 9>var/deploy.lock
if ! flock -w 900 9; then
	echo "another deploy has held var/deploy.lock for 15 minutes: nothing done" >&2
	result failed 1
fi
export PBNIFY_DEPLOY_LOCKED=1
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
	echo "the checkout has local changes: commit or stash them, CI never overwrites them" >&2
	result failed 1
fi

say "Fetching $sha"
git fetch --quiet origin main
git merge-base --is-ancestor "$sha" origin/main || { echo "$sha is not on origin/main" >&2 && result failed 1; }
branch=$(git symbolic-ref --quiet --short HEAD || true)
if [ "$branch" != main ]; then
	[ -z "$branch" ] || { echo "the checkout is on $branch, not main" >&2 && result failed 1; }
	git switch --quiet main # detached after a rollback
fi
git merge --quiet --ff-only "$sha" || { echo "main cannot fast-forward to $sha (local commits?)" >&2 && result failed 1; }
# the checkout may hold a newer commit of main already (a later run, a push from this host): that one is deployed
if [ "$(git rev-parse HEAD)" != "$sha" ]; then
	echo "main is at $(git rev-parse --short HEAD), newer than ${sha:0:12}: deploying that"
	sha=$(git rev-parse HEAD)
fi

repo=$(sed -n 's/^PBNIFY_IMAGE_REPO=//p' .env | tail -n 1)
image_for() { # <sha>: PBNIFY_IMAGE becomes CI's image of it, by digest and verified; none published: built here
	unset PBNIFY_IMAGE
	[ -n "$repo" ] || return 0
	local image="$repo:$1" pinned
	if ! docker pull -q "$image" >/dev/null 2>&1; then
		echo "WARNING: $image is not in the registry (a [skip ci] commit, or not logged in): built here, not CI's image" >&2
		return 0
	fi
	pinned=$(docker image inspect -f '{{range .RepoDigests}}{{println .}}{{end}}' "$image" | grep -m1 "^$repo@" || true)
	[ -n "$pinned" ] || { echo "$image: pulled, but it has no digest from $repo" >&2 && return 1; }
	if [ -f deploy/cosign.pub ]; then
		command -v cosign >/dev/null || { echo "cosign is not installed: $pinned cannot be verified" >&2 && return 1; }
		# signed with the CI's key and no transparency log (.forgejo/workflows/ci.yml)
		cosign verify --key deploy/cosign.pub --insecure-ignore-tlog=true "$pinned" >/dev/null 2>&1 ||
			{ echo "$pinned: its signature does not verify with deploy/cosign.pub" >&2 && return 1; }
		echo "    $pinned: signature verified"
	else
		echo "WARNING: no deploy/cosign.pub: $pinned is CI's image, but its signature is not checked" >&2
	fi
	export PBNIFY_IMAGE="$pinned"
}

if ! image_for "$sha"; then
	git merge --quiet --ff-only "$previous" 2>/dev/null || git reset --quiet --keep "$previous"
	result failed 1
fi

say "Dumping the database"
mkdir -p "$DUMPS"
dump="$DUMPS/pbnify-$(date -u +%Y%m%dT%H%M%SZ)-${previous:0:12}.dump"
if docker compose exec -T db pg_dump -U pbnify -Fc pbnify >"$dump.part" && pg_ok=1 &&
	docker compose exec -T db pg_restore --list <"$dump.part" >/dev/null; then
	mv "$dump.part" "$dump"
else
	rm -f "$dump.part"
	[ "${pg_ok:-0}" = 1 ] || echo "no dump: is the database running?" >&2
	git merge --quiet --ff-only "$previous" 2>/dev/null || git reset --quiet --keep "$previous"
	result failed 1
fi
ls -1t "$DUMPS"/*.dump | tail -n +$((KEEP_DUMPS + 1)) | xargs -r rm -f

check() { # the console answers through the proxy: the sign-in page, and the API asks who is calling
	local address name page api
	address=$(sed -n 's/^SITE_ADDRESS=//p' .env | tail -n 1)
	name=${address#https://}
	page=$(curl -sk -o /dev/null -w '%{http_code}' --max-time 15 --resolve "$name:443:127.0.0.1" "https://$name/login")
	api=$(curl -sk -o /dev/null -w '%{http_code}' --max-time 15 --resolve "$name:443:127.0.0.1" "https://$name/api/auth/me/")
	echo "    /login: $page, /api/auth/me/: $api"
	[ "$page" = 200 ] && case "$api" in 200 | 401 | 403) true ;; *) false ;; esac
}

say "Deploying $sha"
if ./deploy.sh && check; then
	result deployed 0
fi

say "Rolling back to $previous"
git switch --quiet --detach "$previous"
if image_for "$previous" && ./deploy.sh && check; then
	result rolled_back 1
fi
result failed 1
exit
}
