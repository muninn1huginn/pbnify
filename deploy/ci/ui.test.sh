#!/usr/bin/env bash
# deploy/lib/ui.sh's questions give the caller what was typed (a local of the same name in a helper once took it:
# every ui_confirm answered its default, every ui_choose died on an unbound variable). Each case runs on a real
# terminal (script(1), util-linux) with its answer typed in.
set -euo pipefail
cd "$(dirname "$0")/../.."
UI=${UI_SH:-deploy/lib/ui.sh}
fails=0
case_() { # name answer code want: run code after sourcing ui.sh, its last "R=" line is the result
	local got
	got=$(printf '%s\n' "$2" | TERM=dumb script -qec "bash -euc '. $UI; $3'" /dev/null 2>&1 | tr -d '\r' | sed -n 's/.*R=//p' | tail -n 1 || true)
	[ "$got" = "$4" ] && echo "ok   $1" || { echo "FAIL $1: got '$got', want '$4'" && fails=$((fails + 1)); }
}
case_ "confirm: n over a yes default" n 'ui_confirm Go && echo R=yes || echo R=no' no
case_ "confirm: y over a no default" y 'ui_confirm Go n && echo R=yes || echo R=no' yes
case_ "confirm: Enter keeps the default" "" 'ui_confirm Go n && echo R=yes || echo R=no' no
case_ "choose: 2" 2 'ui_choose mode How a b c; echo R=$mode' 2
case_ "choose: out of range is the first" 9 'ui_choose mode How a b; echo R=$mode' 1
case_ "ask into a variable named answer" restore 'answer=; ui_ask answer Type; echo R=$answer' restore
case_ "ask: Enter is the default" "" 'ui_ask ADMIN User admin; echo R=$ADMIN' admin
case_ "secret" s3cret 'ui_secret secret Key; echo R=$secret' s3cret
[ "$fails" = 0 ]
