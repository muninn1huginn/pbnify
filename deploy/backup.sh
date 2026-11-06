#!/bin/sh
# The daily database dump (docs/BACKUPS.md). Runs in the backup container, next to the dumps it keeps in /backups.
# A dump is written aside, checked to be a readable archive, and only then takes the day's name; old ones go only
# after a good one. A failure (the database restarting) is retried in 5 minutes, not tomorrow, and worker-monitoring
# alerts when there is no fresh dump (apps.monitoring.tasks.check_backups).
set -u
while true; do
	until pg_isready -h db -U pbnify -q; do sleep 5; done
	f=/backups/pbnify-$(date +%F).dump
	if pg_dump -h db -U pbnify -Fc pbnify >"$f.part" && pg_restore --list "$f.part" >/dev/null; then
		mv "$f.part" "$f"
		find /backups -name "*.dump" -mtime +14 -delete
		sleep 86400
	else
		rm -f "$f.part"
		echo "backup failed: retrying in 5 minutes" >&2
		sleep 300
	fi
done
