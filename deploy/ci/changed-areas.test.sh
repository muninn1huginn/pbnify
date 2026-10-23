#!/usr/bin/env bash
# deploy/ci/changed-areas.sh on a scratch repository: each kind of change turns on its areas only.
set -euo pipefail

script=$(cd "$(dirname "$0")" && pwd)/changed-areas.sh
repo=$(mktemp -d)
trap 'rm -rf "$repo"' EXIT
cd "$repo"
git init -q && git config user.email t@t && git config user.name t
mkdir -p apps frontend .forgejo deploy/ci && echo a >apps/a.py && echo b >frontend/b.ts && echo c >README.md
git add -A && git commit -qm base
base=$(git rev-parse HEAD)
fail=0

expect() { # expect "<changed file>" "<areas on, space-separated>"
	git checkout -q "$base" && echo "$RANDOM" >>"$1" && git add -A && git commit -qm change
	local out want
	out=$(bash "$script" "$base" HEAD | { grep '=true' || true; } | cut -d= -f1 | sort | xargs)
	want=$(tr ' ' '\n' <<<"$2" | sort | xargs)
	if [ "$out" != "$want" ]; then
		echo "FAIL $1: on [$out], expected [$want]"
		fail=1
	fi
}

expect apps/a.py "python docker"
expect frontend/b.ts "frontend docker"
expect README.md ""
expect .forgejo/ci.yml "python frontend shell workflow docker"
expect deploy/ci/x.sh "python frontend shell workflow docker"
expect deploy.sh "shell"
[ "$(bash "$script" all HEAD | grep -c '=true')" = 5 ] || { echo "FAIL all: not every area" && fail=1; }
[ "$(bash "$script" 0123456789abcdef0123456789abcdef01234567 HEAD | grep -c '=true')" = 5 ] ||
	{ echo "FAIL unknown base: not every area" && fail=1; }
[ "$fail" = 0 ] && echo "changed-areas: ok"
exit "$fail"
