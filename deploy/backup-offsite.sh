#!/bin/sh
# The database dumps off this host, with restic (docs/BACKUPS.md). Runs in the backup-offsite container, next to
# the dumps the backup service writes; tells how it went in /backups/offsite.json (apps.monitoring.tasks.check_backups).
set -u
status=/backups/offsite.json
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
# {"configured", "last_ok", "dump", "verified_at", "error", "at"}: the last values are kept from the previous file
field() { sed -n "s/.*\"$1\": *\"\([^\"]*\)\".*/\1/p" "$status" 2>/dev/null | head -n 1; }
say() {  # say <configured> <last_ok> <dump> <verified_at> <error>
	# shellcheck disable=SC1003 # a backslash, not a quote
	err=$(printf '%s' "$5" | tr -d '"' | tr -d '\\' | tr '\n' ' ' | cut -c1-500)
	printf '{"configured": %s, "last_ok": "%s", "dump": "%s", "verified_at": "%s", "error": "%s", "at": "%s"}\n' \
		"$1" "$2" "$3" "$4" "$err" "$(now)" >"$status.part" && mv "$status.part" "$status"
}

if [ -z "${RESTIC_REPOSITORY:-}" ] || [ -z "${RESTIC_PASSWORD:-}" ]; then
	say false "" "" "" ""
	echo "RESTIC_REPOSITORY / RESTIC_PASSWORD not set: no copies off this host (docs/BACKUPS.md)"
	exec sleep infinity
fi

while true; do
	last_ok=$(field last_ok) done_dump=$(field dump) verified=$(field verified_at)
	if ! out=$(restic cat config 2>&1 >/dev/null); then
		if printf '%s' "$out" | grep -q "does not exist\|Is there a repository"; then
			out=$(restic init 2>&1) || { say true "$last_ok" "$done_dump" "$verified" "init: $out"; sleep 600; continue; }
		else
			say true "$last_ok" "$done_dump" "$verified" "repository: $out"; sleep 600; continue
		fi
	fi
	dump=$(find /backups -maxdepth 1 -name 'pbnify-*.dump' | sort | tail -n 1)
	if [ -n "$dump" ] && [ "$(basename "$dump")" != "$done_dump" ]; then
		if out=$(restic backup --host pbnify --tag dump "$dump" 2>&1) &&
			out=$(restic forget --host pbnify --tag dump --keep-daily 14 --keep-weekly 8 --keep-monthly 12 --prune 2>&1); then
			last_ok=$(now) done_dump=$(basename "$dump")
			say true "$last_ok" "$done_dump" "$verified" ""
			echo "copied $done_dump"
		else
			say true "$last_ok" "$done_dump" "$verified" "backup: $out"
			sleep 600
			continue
		fi
	fi
	# once a week: read a part of the data back, and restore the newest copy to compare it with the dump
	age=999999
	[ -n "$verified" ] && age=$(($(date -u +%s) - $(date -u -d "$(echo "$verified" | sed 's/T/ /; s/Z//')" +%s 2>/dev/null || echo 0)))
	if [ -n "$done_dump" ] && [ -f "/backups/$done_dump" ] && [ "$age" -gt 604800 ]; then
		tmp=/backups/.restore-check
		rm -rf "$tmp"
		if out=$(restic check --read-data-subset=5% 2>&1) &&
			out=$(restic restore latest --host pbnify --tag dump --target "$tmp" 2>&1) &&
			cmp -s "$tmp/backups/$done_dump" "/backups/$done_dump"; then
			verified=$(now)
			say true "$last_ok" "$done_dump" "$verified" ""
			echo "restore check: $done_dump comes back the same"
		else
			[ -f "$tmp/backups/$done_dump" ] && out="${out:-} restored copy differs from the dump"
			say true "$last_ok" "$done_dump" "$verified" "restore check: ${out:-the restored copy is missing}"
		fi
		rm -rf "$tmp"
	fi
	sleep 3600
done
