#!/usr/bin/env bash
# Which parts of the repository a change touches, as "<area>=true|false" lines for $GITHUB_OUTPUT (printed too).
#   changed-areas.sh <base> <head>     base: a commit, or "all" (nightly, manual, "[full ci]", unknown base)
# A base git does not know (a force push, a shallow clone) and a change to the pipeline (.forgejo/, deploy/ci/) turn
# every area on: better a check too many.
set -euo pipefail

base=${1:-all}
head=${2:-HEAD}

if [ "$base" = all ] || [ "$base" = 0000000000000000000000000000000000000000 ] ||
	! git cat-file -e "$base^{commit}" 2>/dev/null; then
	files=ALL
else
	files=$(git diff --name-only "$base" "$head")
	# a change to the pipeline itself is checked by every job it runs
	if grep -Eq '^(\.forgejo/|deploy/ci/)' <<<"$files"; then files=ALL; fi
fi

on() { # area, then the path patterns (extended regex) that belong to it
	local area=$1
	shift
	if [ "$files" = ALL ]; then
		echo "$area=true"
		return
	fi
	local pattern
	pattern=$(IFS='|' && echo "$*")
	if grep -Eq "^($pattern)" <<<"$files"; then echo "$area=true"; else echo "$area=false"; fi
}

{
	on python 'apps/' 'config/' 'tests/' 'site_templates/' 'manage\.py' 'pyproject\.toml' 'uv\.lock' 'ansible/' 'e2e/'
	on frontend 'frontend/'
	on shell '.*\.sh$' 'deploy\.sh'
	on workflow '\.forgejo/'
	on docker 'Dockerfile' 'docker-compose\.yml' '\.dockerignore' 'deploy/' 'apps/' 'config/' 'frontend/' \
		'site_templates/' 'pyproject\.toml' 'uv\.lock' 'ansible/'
} | tee -a "${GITHUB_OUTPUT:-/dev/null}"
