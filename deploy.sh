#!/usr/bin/env bash
# One command that brings PBNify up: on this host or another one, by IP address or by domain.
# Safe to re-run: secrets in .env, SSH keys in secrets/ and all data are kept; the images are rebuilt
# and the services restarted. Without --domain/--ip a re-run keeps the address of the last deploy.
set -euo pipefail
# The whole script is read before it runs: a file replaced or edited meanwhile (a pull, a deploy updating its
# own checkout) cannot change what this run does halfway through.
{

usage() {
	cat <<'EOF'
Usage: ./deploy.sh [options]

  ./deploy.sh                                  this host, https://<its IP> (certificate from Caddy's own CA)
  ./deploy.sh --domain pbnify.dev --allow any  this host, https://pbnify.dev (Let's Encrypt)
  ./deploy.sh --host root@203.0.113.5 --domain pbnify.net --allow 10.8.0.0/24
                                               another host over SSH (the code is copied with rsync)

Options:
  --domain NAME       public name of the console; its A record must point at the host, ports 80/443 open
  --ip ADDR           address for the IP mode (default: the host's first address)
  --allow CIDRS       networks that may open the console (ADMIN_IP_ALLOWLIST), comma-separated, or "any".
                      Required with --domain on the first deploy; IP mode defaults to private networks.
  --email ADDR        contact for Let's Encrypt (optional)
  --admin NAME        create this admin account if there is none: asks for its password on a terminal; without
                      one (or with PBNIFY_YES=1) takes PBNIFY_ADMIN_PASSWORD, else makes one up and prints it once
  --host USER@HOST    deploy to another host: copies the code there and runs this script on it
  --dir PATH          where the code goes on the other host (default /opt/pbnify)
  --install-docker    install Docker with get.docker.com if it is missing (as root)
  --set KEY=VALUE     also write this setting into .env (repeatable; e.g. PG_SHARED_BUFFERS=2GB)

The guided way, with questions and checks first: ./install.sh (or: make install)
EOF
}

HOST="" DOMAIN="" IP="" ALLOW="" EMAIL="" ADMIN="" DIR="/opt/pbnify" INSTALL_DOCKER=0
FORWARD=() SETTINGS=()
# shellcheck source=deploy/lib/args.sh
. "$(dirname "$0")/deploy/lib/args.sh"
while [ $# -gt 0 ]; do
	case "$1" in
	--domain | --ip | --allow | --email | --admin | --set | --host | --dir) args_value "$1" "${2-}" ;;
	esac
	case "$1" in
	--domain) DOMAIN="$2" FORWARD+=("$1" "$2") && shift 2 ;;
	--ip) IP="$2" FORWARD+=("$1" "$2") && shift 2 ;;
	--allow) ALLOW="${2// /}" FORWARD+=("$1" "${2// /}") && shift 2 ;;
	--email) EMAIL="$2" FORWARD+=("$1" "$2") && shift 2 ;;
	--admin) ADMIN="$2" FORWARD+=("$1" "$2") && shift 2 ;;
	--install-docker) INSTALL_DOCKER=1 FORWARD+=("$1") && shift ;;
	--set)
		[[ "${2:-}" =~ ^[A-Z][A-Z0-9_]*=[^$'\n']*$ ]] || { echo "--set wants KEY=VALUE (KEY in capitals), got: ${2:-}" >&2 && exit 2; }
		SETTINGS+=("$2") FORWARD+=("$1" "$2") && shift 2
		;;
	--host) HOST="$2" && shift 2 ;;
	--dir) DIR="$2" && shift 2 ;;
	-h | --help) usage && exit 0 ;;
	*) echo "Unknown option: $1" >&2 && usage >&2 && exit 2 ;;
	esac
done

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\033[31mError: %s\033[0m\n' "$*" >&2 && exit 1; }
need() { command -v "$1" >/dev/null || die "$1 is not installed${2:+ ($2)}"; }

cd "$(dirname "$0")"

# --- another host: copy the code, run this script there ------------------------------------------------
if [ -n "$HOST" ]; then
	need ssh
	need rsync
	say "Copying the code to $HOST:$DIR"
	ssh "$HOST" "command -v rsync >/dev/null" || die "rsync is missing on $HOST (apt install rsync)"
	ssh "$HOST" "mkdir -p $(printf %q "$DIR")"
	# .env, the keys and the data belong to that host: never sent, never deleted there.
	rsync -az --delete \
		--exclude=/.git/ --exclude=/.venv/ --exclude=/var/ --exclude=/.env --exclude=/secrets/ \
		--exclude=/frontend/node_modules/ --exclude=/frontend/dist/ --exclude=/staticfiles/ \
		--exclude=__pycache__/ --exclude=/.pytest_cache/ --exclude=/.ruff_cache/ \
		./ "$HOST:$DIR/"
	exec ssh -t "$HOST" "cd $(printf %q "$DIR") && ./deploy.sh $(printf '%q ' "${FORWARD[@]}")"
fi

# --- Docker ----------------------------------------------------------------------------------------------
if ! command -v docker >/dev/null; then
	[ "$INSTALL_DOCKER" = 1 ] || die "Docker is not installed: install it, or re-run as root with --install-docker"
	[ "$(id -u)" = 0 ] || die "--install-docker needs root"
	need curl
	say "Installing Docker (get.docker.com)"
	curl -fsSL https://get.docker.com | sh
fi
docker info >/dev/null 2>&1 || die "no access to Docker: run as root, or add $(id -un) to the docker group and log in again"
docker compose version >/dev/null 2>&1 || die "the Docker Compose plugin is missing (docker compose)"
need ssh-keygen "openssh-client"
need openssl
need curl

# --- .env ------------------------------------------------------------------------------------------------
get_env() { sed -n "s/^$1=//p" .env | tail -n 1; }
set_env() {
	if grep -q "^$1=" .env; then
		# The rewrite goes through a new file: created owner-only, or the secrets would be readable by everyone.
		(umask 077 && K="$1" V="$2" awk -F= '$1 == ENVIRON["K"] { print ENVIRON["K"] "=" ENVIRON["V"]; next } { print }' .env >.env.tmp)
		mv .env.tmp .env
	else
		printf '%s=%s\n' "$1" "$2" >>.env
	fi
}
secret() { openssl rand -hex 32; }
fernet_key() { openssl rand -base64 32 | tr '+/' '-_'; } # urlsafe base64 of 32 bytes, as Fernet wants

FIRST=0
if [ ! -f .env ]; then
	FIRST=1
	say "Creating .env with new secrets"
	cp .env.example .env
fi
chmod 600 .env
case "$(get_env DJANGO_SECRET_KEY)" in "" | change-me) set_env DJANGO_SECRET_KEY "$(secret)" ;; esac
[ -n "$(get_env FIELD_ENCRYPTION_KEY)" ] || set_env FIELD_ENCRYPTION_KEY "$(fernet_key)"
if [ -z "$(get_env POSTGRES_PASSWORD)" ]; then
	# A new install gets its own password; an older one keeps "pbnify", which its database was created with.
	if [ "$FIRST" = 1 ]; then set_env POSTGRES_PASSWORD "$(secret)"; else set_env POSTGRES_PASSWORD pbnify; fi
fi
set_env DATABASE_URL "postgres://pbnify:$(get_env POSTGRES_PASSWORD)@db:5432/pbnify"
# Redis keeps no data of its own worth a migration: every install gets a password, older ones too.
[ -n "$(get_env REDIS_PASSWORD)" ] || set_env REDIS_PASSWORD "$(secret)"
set_env REDIS_URL "redis://:$(get_env REDIS_PASSWORD)@redis:6379/0"

# Address: a domain, an IP, or (re-run without either) the one from the last deploy.
PREVIOUS="$(get_env SITE_ADDRESS)"
if [ -n "$DOMAIN" ]; then
	[[ "$DOMAIN" =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$ ]] || die "not a domain name: $DOMAIN"
	NAME="$DOMAIN" SITE_ADDRESS="$DOMAIN" TLS_MODE=""
elif [ -n "$IP" ] || [ -z "$PREVIOUS" ]; then
	IP="${IP:-$(hostname -I | awk '{ print $1 }')}"
	[[ "$IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "not an IPv4 address: $IP (give one with --ip)"
	NAME="$IP" SITE_ADDRESS="https://$IP" TLS_MODE="tls internal"
else
	SITE_ADDRESS="$PREVIOUS" TLS_MODE="$(get_env TLS_MODE)"
	NAME="${SITE_ADDRESS#https://}"
fi

# Who may open the console: given, kept from the last deploy, or the default for the mode.
if [ "$ALLOW" = any ]; then
	ALLOW=""
elif [ -z "$ALLOW" ]; then
	if [ -n "$PREVIOUS" ]; then
		ALLOW="$(get_env ADMIN_IP_ALLOWLIST)"
	elif [ -n "$DOMAIN" ]; then
		die "say who may open the console: --allow <your VPN/office CIDRs>, or --allow any (sign-in and 2FA only)"
	else
		ALLOW="10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
	fi
fi

SUBNET="$(get_env PBNIFY_SUBNET)"
SUBNET="${SUBNET:-172.31.250.0/24}"
PROXY_IP="$(get_env PBNIFY_PROXY_IP)"
PROXY_IP="${PROXY_IP:-${SUBNET%.*/*}.250}"  # Docker hands out addresses from .2 up
TUNNEL_IP="$(get_env PBNIFY_TUNNEL_IP)"
TUNNEL_IP="${TUNNEL_IP:-${SUBNET%.*/*}.249}" # the console's Cloudflare Tunnel (docs/CONSOLE_TUNNEL.md), when on
for kv in "${SETTINGS[@]}"; do set_env "${kv%%=*}" "${kv#*=}"; done
set_env DJANGO_DEBUG false
set_env DJANGO_ALLOWED_HOSTS "$NAME"
set_env DJANGO_CSRF_TRUSTED_ORIGINS "https://$NAME"
set_env ADMIN_IP_ALLOWLIST "$ALLOW"
set_env PBNIFY_SUBNET "$SUBNET"
set_env PBNIFY_PROXY_IP "$PROXY_IP"
set_env PBNIFY_TUNNEL_IP "$TUNNEL_IP"
set_env TRUSTED_PROXIES "$PROXY_IP/32"
set_env SITE_ADDRESS "$SITE_ADDRESS"
set_env DEFAULT_SNI "$NAME"
set_env TLS_MODE "$TLS_MODE"
[ -z "$EMAIL" ] || set_env CADDY_GLOBAL "email $EMAIL"
set_env DEPLOY_SSH_KEY_PATH /run/secrets/deploy_key
set_env ADMIN_SSH_KEY_PATH /run/secrets/admin_key
set_env PBNIFY_DATA_DIR /data

# --- SSH keys --------------------------------------------------------------------------------------------
mkdir -p secrets
chmod 700 secrets
for kind in deploy admin; do
	key="secrets/${kind}_key"
	if [ ! -f "$key" ]; then
		say "Generating the $kind SSH key"
		ssh-keygen -t ed25519 -N "" -C "pbnify-$kind" -f "$key" -q
	fi
	[ -f "$key.pub" ] || ssh-keygen -y -f "$key" >"$key.pub"
	chmod 600 "$key" && chmod 644 "$key.pub"
done
# Compose hands file secrets over with the host's owner and mode: the app runs as uid 1000 in the image.
if [ "$(id -u)" = 0 ]; then
	chown 1000:1000 secrets/*_key secrets/*_key.pub
elif [ "$(id -u)" != 1000 ]; then
	echo "Warning: secrets/ belongs to uid $(id -u), the app runs as 1000: run as root or chown 1000 secrets/*" >&2
fi

# --- build and start -------------------------------------------------------------------------------------
# One deploy at a time (the same lock as deploy/ci/server-deploy.sh, which holds it already when it runs this)
if [ -z "${PBNIFY_DEPLOY_LOCKED:-}" ]; then
	mkdir -p var
	exec 9>var/deploy.lock
	flock -w 900 9 || die "another deploy has held var/deploy.lock for 15 minutes"
fi
started=$(date +%s)
if [ -n "${PBNIFY_IMAGE:-}" ]; then
	# the image CI built, scanned and signed (deploy/ci/server-deploy.sh pulls and verifies it): not rebuilt here,
	# which would put a different image under its name; only the renderer's own images are built
	say "Using $PBNIFY_IMAGE"
	docker image inspect "$PBNIFY_IMAGE" >/dev/null 2>&1 || docker pull -q "$PBNIFY_IMAGE" >/dev/null ||
		die "$PBNIFY_IMAGE: not here and not pulled"
	# shellcheck disable=SC2046 # one service a word
	docker compose build $(docker compose config --services | grep -vx migrate)
else
	say "Building the images"
	docker compose build
fi
built=$(date +%s)
# The web app is swapped blue-green: the new container starts beside the old one and gets traffic once its
# /healthz answers (the proxy balances over every web container: deploy/caddy/Caddyfile), then the old one stops,
# finishing the requests it has. A new one that never comes up is removed and the old one keeps serving.
healthy() { # container id: its /healthz answers 200 (asked directly, as the proxy does)
	docker exec "$1" python -c "
import urllib.request
print(urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).status)" 2>/dev/null | grep -q '^200$'
}
old_web=$(docker compose ps -q web 2>/dev/null || true)
if [ -n "$old_web" ]; then
	say "Migrating the database (the old web keeps serving: migrations only add, CI checks it)"
	docker compose up -d db redis
	docker compose run --rm --no-deps migrate >/dev/null
	count=$(printf '%s\n' "$old_web" | wc -l)
	say "Starting the new web beside the old one"
	docker compose up -d --no-deps --no-recreate --scale web=$((count * 2)) web
	new_web=$(docker compose ps -q web | grep -vxF "$old_web" || true)
	[ -n "$new_web" ] || die "no new web container started"
	for c in $new_web; do
		for _ in $(seq 90); do healthy "$c" && break; sleep 2; done
		if ! healthy "$c"; then
			docker logs --tail 40 "$c" >&2 || true
			# shellcheck disable=SC2086 # one id a word
			docker rm -f $new_web >/dev/null
			die "the new web did not come up: the old one still serves"
		fi
	done
	say "Retiring the old web (it finishes its requests first)"
	# shellcheck disable=SC2086 # one id a word
	docker stop -t 30 $old_web >/dev/null && docker rm $old_web >/dev/null
fi
say "Starting the services"
docker compose up -d --remove-orphans
# deploy/caddy/Caddyfile is mounted, not built in: a running proxy keeps its old config until told to read it again.
# The proxy must see this commit's file first: a container started with the old single-file mount sees the file
# that was there then, whatever git has put in its place since; recreated, it mounts the directory.
if ! docker compose exec -T proxy cat /etc/caddy/Caddyfile 2>/dev/null | cmp -s - deploy/caddy/Caddyfile; then
	docker compose up -d --force-recreate proxy >/dev/null
fi
docker compose exec -T proxy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 ||
	docker compose restart proxy >/dev/null
if ! docker compose exec -T proxy cat /etc/caddy/Caddyfile 2>/dev/null | cmp -s - deploy/caddy/Caddyfile; then
	die "the proxy does not see deploy/caddy/Caddyfile of this commit"
fi

# Every service up, not only the web: running, healthy where it has a health check (the web, the workers:
# docker-compose.yml), and not restarting. A worker that crashes as it starts (an import the image lacks, a setting
# it refuses) fails the deploy here, and deploy/ci/server-deploy.sh puts the previous commit back.
services_state() { # one "name state health restarts" line per container but the one-off migrate
	docker compose ps -a -q | xargs -r docker inspect -f \
		'{{index .Config.Labels "com.docker.compose.service"}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} {{.RestartCount}}' |
		grep -v '^migrate ' | sort
}
not_up() { # the services of a state that are not up, or nothing
	awk '!(($2 == "running") && ($3 == "healthy" || $3 == "none")) {printf " %s(%s/%s)", $1, $2, $3}' <<<"$1"
}
say "Waiting for every service"
bad="" restarted=""
for _ in $(seq 90); do # up to 3 minutes: the workers answer a ping a few seconds after they start
	before=$(services_state)
	bad=$(not_up "$before")
	if [ -z "$bad" ]; then
		sleep 10 # and still so 10 s later, none restarted meanwhile (a crash loop looks running between crashes)
		after=$(services_state)
		bad=$(not_up "$after")
		restarted=$(join <(awk '{print $1, $4}' <<<"$before") <(awk '{print $1, $4}' <<<"$after") |
			awk '$2 != $3 {printf " %s(restarted)", $1}')
		[ -n "$bad$restarted" ] || break
	fi
	sleep 2
done
if [ -n "$bad$restarted" ]; then
	for svc in $bad $restarted; do docker compose logs --tail 30 "${svc%%(*}" >&2 || true; done
	die "not every service is up:$bad$restarted"
fi

# The app answers 401 (signed out), or 403 when the allowlist has no room for this loopback check.
say "Waiting for the app"
for _ in $(seq 90); do
	code=$(docker compose exec -T web python -c "
import urllib.error, urllib.request
r = urllib.request.Request('http://127.0.0.1:8000/api/auth/me/', headers={'Host': '$NAME'})
try:
    print(urllib.request.urlopen(r, timeout=5).status)
except urllib.error.HTTPError as e:
    print(e.code)
" 2>/dev/null || true)
	case "$code" in 401 | 403) break ;; esac
	sleep 2
done
case "$code" in 401 | 403) ;; *) docker compose logs --tail 40 web >&2 && die "the app did not come up (answer: ${code:-none})" ;; esac

say "Checking HTTPS through the proxy"
https=""
for _ in $(seq 30); do
	https=$(curl -sk -o /dev/null -w '%{http_code}' --resolve "$NAME:443:127.0.0.1" "https://$NAME/api/auth/me/" || true)
	[ "$https" = 401 ] && break
	sleep 2
done
ready=$(date +%s)

# --- first admin -----------------------------------------------------------------------------------------
admins=$(docker compose exec -T web python manage.py shell -c \
	"from django.contrib.auth import get_user_model as m; print(m().objects.filter(is_superuser=True).count())" 2>/dev/null | tail -n 1)
made_password=""
if [ "${admins:-0}" = 0 ] && [ -n "$ADMIN" ]; then
	say "Creating the admin account $ADMIN"
	if [ -z "${PBNIFY_ADMIN_PASSWORD:-}" ] && [ -z "${PBNIFY_YES:-}" ] && [ -t 0 ]; then
		docker compose exec web python manage.py createsuperuser --username "$ADMIN" --email ""
	else # no one to ask (automation): the password given, or one made up and shown once below
		password=${PBNIFY_ADMIN_PASSWORD:-}
		[ -n "$password" ] || { password=$(openssl rand -base64 32 | tr -dc 'A-Za-z0-9' | cut -c1-24) && made_password=$password; }
		# name and password on stdin, never in a command line (ps) or the container's environment; Django's
		# password rules apply as they do in createsuperuser
		printf '%s\n%s' "$ADMIN" "$password" | docker compose exec -T web python manage.py shell --no-imports -c '
import sys
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
name, password = sys.stdin.read().split("\n", 1)
User = get_user_model()
if User.objects.filter(username=name).exists():
    sys.exit(f"a user named {name} exists already: make it an admin in Settings, People")
try:
    validate_password(password, User(username=name))
except ValidationError as e:
    sys.exit("PBNIFY_ADMIN_PASSWORD: " + " ".join(e.messages))
User.objects.create_superuser(name, "", password)
' || die "the admin account was not created"
		# install.sh shows a made-up password in its closing box: it asks for it in this file (its own, 0600)
		[ -z "$made_password" ] || [ -z "${PBNIFY_ADMIN_PASSWORD_FILE:-}" ] || printf '%s' "$made_password" >"$PBNIFY_ADMIN_PASSWORD_FILE"
		unset password
	fi
	admins=1
fi

# --- summary ---------------------------------------------------------------------------------------------
echo
say "PBNify is up: https://$NAME/"
echo "    build $((built - started)) s, start $((ready - built)) s, total $((ready - started)) s"
docker compose ps --format '    {{.Service}}: {{.State}}' | sort
if [ "$https" != 401 ]; then
	echo "    HTTPS did not answer yet (got: ${https:-nothing}). With a domain: its A record must point at this host"
	echo "    and ports 80 and 443 must be open, then the certificate comes within a minute (docker compose logs proxy)."
fi
[ -z "$TLS_MODE" ] || echo "    The certificate is Caddy's own: the browser asks once to trust it."
[ -n "$ALLOW" ] && echo "    Open from: $ALLOW" || echo "    Open from anywhere: sign-in and the authenticator app protect it."
[ -z "$made_password" ] || echo "    Admin: $ADMIN, password: $made_password  (shown once: keep it, or change it in the console)"
[ "${admins:-0}" != 0 ] || echo "    No admin yet: ./deploy.sh --admin <name>  (or docker compose exec web python manage.py createsuperuser)"
echo "    Servers set up before the admin key existed: press Prepare on each once."
exit
}
