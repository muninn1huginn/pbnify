#!/usr/bin/env bash
# Moving PBNify to another machine, and the database's own backups and restores:
#
#   deploy/bundle.sh create                 everything a new host needs, in one file (var/bundles/…tar, mode 600):
#                                           a fresh dump of the database, .env (its FIELD_ENCRYPTION_KEY decrypts the
#                                           providers' keys in that dump) and secrets/ (the SSH keys the servers know)
#   deploy/bundle.sh unpack <bundle>        on the new host, before ./deploy.sh: .env and secrets/ in place, the dump
#                                           kept for "load" (install.sh --from does both steps)
#   deploy/bundle.sh load                   after ./deploy.sh: the unpacked dump becomes the database
#   deploy/bundle.sh dump                   a dump of the database now, into var/backups/
#   deploy/bundle.sh restore <file.dump>    that dump becomes the database (a dump of the current one first)
#
# A bundle holds every secret of the platform: keep it like a key, delete it once the new host runs.
set -euo pipefail
# The whole script is read before it runs: a file replaced or edited meanwhile (a pull, a deploy updating its
# own checkout) cannot change what this run does halfway through.
{

PBNIFY_ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$PBNIFY_ROOT"
# shellcheck source=deploy/lib/ui.sh
. deploy/lib/ui.sh

STAGE=var/restore
APP_SERVICES() { docker compose config --services | grep -vxE 'db|redis|proxy|migrate'; }

dump_to() { # file: a checked custom-format dump of the database (written aside, renamed once pg_restore reads it)
	mkdir -p "$(dirname "$1")"
	(umask 077 && docker compose exec -T db pg_dump -U pbnify -Fc pbnify >"$1.part") ||
		{ rm -f "$1.part" && ui_die "pg_dump failed: is the database running (docker compose ps db)?"; }
	docker compose exec -T db pg_restore --list <"$1.part" >/dev/null ||
		{ rm -f "$1.part" && ui_die "the dump does not read back: not kept"; }
	mv "$1.part" "$1"
}

load_dump() { # file: replace the database with it; the app is stopped meanwhile, then started and migrated
	local file=$1
	[ -s "$file" ] || ui_die "no dump at $file"
	ui_info "stopping the app (the database stays up)"
	# shellcheck disable=SC2046 # one service a word
	docker compose stop $(APP_SERVICES) >/dev/null
	docker compose up -d db >/dev/null
	until docker compose exec -T db pg_isready -U pbnify -q; do sleep 1; done
	ui_info "replacing the database"
	docker compose exec -T db psql -U pbnify -d pbnify -q -v ON_ERROR_STOP=1 \
		-c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public AUTHORIZATION pbnify;' >/dev/null
	docker compose exec -T db pg_restore -U pbnify -d pbnify --no-owner --exit-on-error <"$file"
	ui_info "bringing the schema up to this code"
	docker compose run --rm --no-deps migrate >/dev/null
	ui_info "starting the app"
	docker compose up -d >/dev/null
	ui_ok "the database is now $(basename "$file")"
}

case "${1:-}" in
create)
	[ -f .env ] || ui_die "no .env here: this is not an installed PBNify"
	stamp=$(date -u +%Y%m%dT%H%M%SZ)
	work=$(mktemp -d)
	trap 'rm -rf "$work"' EXIT
	ui_step "Packing PBNify for another host"
	dump_to "$work/pbnify.dump"
	ui_ok "database dumped ($(du -h "$work/pbnify.dump" | cut -f1))"
	cp -p .env "$work/env"
	cp -rp secrets "$work/secrets"
	printf 'created=%s\nhost=%s\ncommit=%s\n' "$stamp" "$(hostname)" "$(git rev-parse HEAD 2>/dev/null || echo unknown)" \
		>"$work/MANIFEST"
	mkdir -p var/bundles && chmod 700 var/bundles
	out="var/bundles/pbnify-bundle-$(hostname)-$stamp.tar"
	(umask 077 && tar -C "$work" -cf "$out" MANIFEST pbnify.dump env secrets)
	ui_ok "$out"
	ui_box "${B}Bundle ready${R}: $out" \
		"It holds every secret of the platform: copy it over SSH only, delete it afterwards." \
		"" \
		"Before the move: the servers let the platform's key in from this host's address only." \
		"Add the new host's IP to PLATFORM_SSH_EXTRA_SOURCES here and press Prepare on each server." \
		"" \
		"On the new host:  ${G2}./install.sh --from $(basename "$out")${R}"
	;;
unpack)
	bundle=${2:?usage: $0 unpack <bundle.tar>}
	[ -f "$bundle" ] || ui_die "no such file: $bundle"
	if [ -f .env ] && [ "${3:-}" != --force ]; then
		ui_die ".env exists here already: unpacking would replace this host's settings (add --force to do it)"
	fi
	listing=$(tar -tf "$bundle") || ui_die "$bundle is not a tar archive"
	grep -qx pbnify.dump <<<"$listing" || ui_die "$bundle is not a PBNify bundle (no pbnify.dump)"
	mkdir -p "$STAGE" && chmod 700 "$STAGE"
	(umask 077 && tar -C "$STAGE" -xf "$bundle")
	install -m 600 "$STAGE/env" .env
	mkdir -p secrets && chmod 700 secrets
	cp -p "$STAGE"/secrets/* secrets/
	rm -rf "$STAGE/env" "$STAGE/secrets"
	ui_ok "settings and keys from $(sed -n 's/^host=//p' "$STAGE/MANIFEST") ($(sed -n 's/^created=//p' "$STAGE/MANIFEST"))"
	;;
load)
	load_dump "$STAGE/pbnify.dump"
	rm -rf "$STAGE"
	;;
dump)
	out="var/backups/pbnify-$(date -u +%Y%m%dT%H%M%SZ).dump"
	dump_to "$out"
	ui_ok "$out ($(du -h "$out" | cut -f1))"
	;;
restore)
	file=${2:?usage: $0 restore <file.dump>}
	[ -s "$file" ] || ui_die "no such dump: $file"
	ui_warn "this replaces the whole database with $(basename "$file")"
	answer=""
	ui_ask answer "Type ${B}restore${R} to go on" ""
	[ "$answer" = restore ] || ui_die "nothing done"
	safety="var/backups/pbnify-before-restore-$(date -u +%Y%m%dT%H%M%SZ).dump"
	dump_to "$safety"
	ui_ok "the current database is kept as $safety"
	load_dump "$file"
	;;
*)
	sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
	exit 2
	;;
esac
exit
}
