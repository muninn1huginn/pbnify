#!/usr/bin/env bash
# deploy/lib/args.sh: the values deploy.sh and install.sh take, right and wrong, and the scripts themselves
# refusing a missing or wrong one before they do anything.
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=deploy/lib/args.sh
. deploy/lib/args.sh
fails=0
ok() { args_check "$1" "$2" 2>/dev/null && echo "ok   $1 $2" || { echo "FAIL $1 '$2' refused" && fails=$((fails + 1)); }; }
no() { args_check "$1" "${2-}" 2>/dev/null && { echo "FAIL $1 '${2-}' taken" && fails=$((fails + 1)); } || echo "ok   $1 '${2-}' refused"; }

ok --ip 10.0.60.11; ok --ip 2001:db8::1; no --ip 256.1.1.1; no --ip 10.0.0; no --ip --allow; no --ip ""; no --ip pbnify.dev
ok --domain pbnify.example.com; ok --domain xn--80ak6aa92e.com; no --domain -bad.com; no --domain "a b.com"; no --domain localhost
no --domain https://pbnify.dev
ok --allow any; ok --allow 10.8.0.0/24; ok --allow "10.0.0.0/8, 203.0.113.7"; ok --allow 2001:db8::/32
no --allow 10.0.0.0/33; no --allow everyone; no --allow ""
ok --email ops@example.com; no --email ops; no --email "a b@c.d"
ok --admin boss; ok --admin ops.lead@team; no --admin "two words"; no --admin "x;rm"
ok --set PG_SHARED_BUFFERS=2GB; no --set --yes

# the scripts: exit 2 and the reason, before any check of the host
for cmd in "./deploy.sh --ip" "./deploy.sh --ip --allow any" "./install.sh --domain --yes" "./install.sh --allow 0/0"; do
	set +e
	out=$($cmd 2>&1 </dev/null)
	rc=$?
	set -e
	if [ "$rc" = 2 ] && [[ "$out" == *wants* ]] && [[ "$out" != *Checking* ]]; then echo "ok   $cmd: exit 2"; else
		echo "FAIL $cmd: exit $rc: $out" && fails=$((fails + 1))
	fi
done
[ "$fails" = 0 ]
