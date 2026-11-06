#!/usr/bin/env bash
# PBNify on a new machine, guided: checks the host, asks what it needs (address, who may open the console, the first
# admin, the database's memory, backups off the host), shows the plan, then runs ./deploy.sh with it. Re-running is
# safe: deploy.sh keeps .env, the keys and the data.
#
#   ./install.sh                         questions, then the install
#   ./install.sh --from <bundle.tar>     move an installed PBNify here (deploy/bundle.sh create on the old host)
#   ./install.sh --check                 the host's checks only
#   ./install.sh --yes --domain pbnify.example --allow any --admin boss    no questions (automation): the admin's
#                                        password is PBNIFY_ADMIN_PASSWORD, or one made up and shown once at the end
#
# Not in a checkout yet (piped: curl -fsSL <raw url>/install.sh | bash): it asks for the repository and clones it.
# Every option deploy.sh knows is passed on to it (./deploy.sh --help).
set -euo pipefail
# The whole script is read before it runs: a file replaced or edited meanwhile (a pull, a deploy updating its
# own checkout) cannot change what this run does halfway through.
{

PBNIFY_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || pwd)
DEFAULT_REPO="https://git.infrapoint.dev/kly/pbnify.git"

# --- not in a checkout: clone one and run its installer --------------------------------------------------
if [ ! -f "$PBNIFY_ROOT/deploy.sh" ] || [ ! -f "$PBNIFY_ROOT/deploy/lib/ui.sh" ]; then
	command -v git >/dev/null || { echo "git is needed to fetch PBNify (apt install git)" >&2 && exit 1; }
	repo=${PBNIFY_REPO:-} dir=${PBNIFY_DIR:-/opt/pbnify}
	if [ -z "$repo" ] && { : </dev/tty; } 2>/dev/null; then
		printf 'PBNify repository [%s]: ' "$DEFAULT_REPO" >/dev/tty && read -r repo </dev/tty || true
		printf 'Install into [%s]: ' "$dir" >/dev/tty && read -r answer </dev/tty && dir=${answer:-$dir} || true
	fi
	repo=${repo:-$DEFAULT_REPO}
	[ -d "$dir/.git" ] || git clone --quiet "$repo" "$dir"
	exec "$dir/install.sh" "$@"
fi

cd "$PBNIFY_ROOT"
# shellcheck source=deploy/lib/ui.sh
. deploy/lib/ui.sh
# Piped in (curl … | bash): what runs from here on (createsuperuser asking for the password) reads the terminal
if [ ! -t 0 ] && ui_tty; then exec </dev/tty; fi

# --- options -----------------------------------------------------------------------------------------------
FROM="" CHECK_ONLY=0 DOMAIN="" IP="" ALLOW="" EMAIL="" ADMIN="" PASS=() mode="" who=""
# shellcheck source=deploy/lib/args.sh
. deploy/lib/args.sh
ask_valid() { # var option prompt [default] [optional]: ui_ask until the answer fits the option (three tries);
	# optional: an empty answer is one too
	local __try __why
	for __try in 1 2 3; do
		ui_ask "$1" "$3" "${4:-}"
		[ -z "${5:-}" ] || [ -n "${!1}" ] || return 0
		__why=$(args_check "$2" "${!1}" 2>&1) && return 0
		ui_err "$__why"
		ui_can_ask || break
	done
	ui_die "no valid answer for $2"
}
while [ $# -gt 0 ]; do
	case "$1" in
	--from | --domain | --ip | --allow | --email | --admin | --set | --host | --dir) args_value "$1" "${2-}" ;;
	esac
	case "$1" in
	--from) FROM="$2" && shift 2 ;;
	--check) CHECK_ONLY=1 && shift ;;
	--yes | -y) export PBNIFY_YES=1 && shift ;;
	--domain) DOMAIN="$2" && shift 2 ;;
	--ip) IP="$2" && shift 2 ;;
	--allow) ALLOW="${2// /}" && shift 2 ;;
	--email) EMAIL="$2" && shift 2 ;;
	--admin) ADMIN="$2" && shift 2 ;;
	-h | --help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//' && exit 0 ;;
	--set | --host | --dir) PASS+=("$1" "$2") && shift 2 ;;
	*) PASS+=("$1") && shift ;;
	esac
done

ui_banner "Install"

# --- 1. the host -------------------------------------------------------------------------------------------
ui_step "Checking this machine"
problems=0
os=$(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-unknown}" || uname -s)
ui_info "$os, $(uname -m), kernel $(uname -r)"
cpus=$(nproc 2>/dev/null || echo 1)
ram_mb=$(awk '/^MemTotal:/ {print int($2 / 1024)}' /proc/meminfo 2>/dev/null || echo 0)
disk_gb=$(df -Pk "$PBNIFY_ROOT" | awk 'NR == 2 {print int($4 / 1048576)}')
[ "$cpus" -ge 2 ] && ui_ok "$cpus CPUs" || ui_warn "$cpus CPU: 2 or more keep the workers from waiting on each other"
if [ "$ram_mb" -ge 7000 ]; then ui_ok "$((ram_mb / 1024)) GB RAM"; elif [ "$ram_mb" -ge 3500 ]; then
	ui_warn "$((ram_mb / 1024)) GB RAM: enough to start, 8 GB for a network of thousands of sites"
else
	ui_err "$((ram_mb / 1024)) GB RAM: PBNify runs ~26 processes, give it at least 4 GB" && problems=$((problems + 1))
fi
[ "$disk_gb" -ge 20 ] && ui_ok "$disk_gb GB free disk" || ui_warn "$disk_gb GB free disk: restored sites and dumps want 20 GB+"
for tool in git curl openssl ssh-keygen; do
	command -v "$tool" >/dev/null && ui_ok "$tool" || { ui_err "$tool is missing (apt install ${tool/ssh-keygen/openssh-client})" && problems=$((problems + 1)); }
done
command -v flock >/dev/null || { ui_err "flock is missing (apt install util-linux)" && problems=$((problems + 1)); }
if command -v docker >/dev/null; then
	if docker info >/dev/null 2>&1; then
		ui_ok "Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null)"
		docker compose version >/dev/null 2>&1 && ui_ok "Docker Compose $(docker compose version --short)" ||
			{ ui_err "the Docker Compose plugin is missing (apt install docker-compose-plugin)" && problems=$((problems + 1)); }
	else
		ui_err "no access to Docker: run as root, or add $(id -un) to the docker group and log in again"
		problems=$((problems + 1))
	fi
elif [ "$(id -u)" = 0 ] && [ "$CHECK_ONLY" = 0 ] && ui_confirm "Docker is not installed. Install it now (get.docker.com)?"; then
	PASS+=(--install-docker)
	ui_ok "Docker will be installed first"
else
	ui_err "Docker is not installed (as root, this installer can install it)" && problems=$((problems + 1))
fi
ours=$(docker compose ps -q proxy 2>/dev/null || true)
for port in 80 443; do
	if [ -n "$(ss -Hltn "sport = :$port" 2>/dev/null)" ] && [ -z "$ours" ]; then
		ui_err "port $port is taken by another program: the console's proxy needs 80 and 443" && problems=$((problems + 1))
	else
		ui_ok "port $port"
	fi
done
[ -f .env ] && ui_info "an installed PBNify is here: its settings, keys and data stay" || true
if [ "$problems" -gt 0 ]; then
	ui_die "$problems problem(s) to fix first"
fi
[ "$CHECK_ONLY" = 0 ] || { ui_ok "this machine is ready" && exit 0; }

# --- 2. a move from another host -------------------------------------------------------------------------
if [ -z "$FROM" ] && [ ! -f .env ] && ui_can_ask && ui_confirm "Is this a move of an existing PBNify (a bundle from the old host)?" n; then
	ui_ask FROM "Path to the bundle (deploy/bundle.sh create made it)" ""
fi
if [ -n "$FROM" ]; then
	[ -f "$FROM" ] || ui_die "no such bundle: $FROM"
	ui_step "Unpacking the bundle"
	bash deploy/bundle.sh unpack "$FROM"
fi

# --- 3. the questions ------------------------------------------------------------------------------------
get_env() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -n 1 || true; }
previous=$(get_env SITE_ADDRESS)
ui_step "The console's address"
if [ -z "$DOMAIN$IP" ]; then
	if [ -n "$previous" ] && ui_confirm "Keep ${B}${previous#https://}${R}?"; then
		:
	else
		ui_choose mode "How will people open the console?" \
			"A domain name, with a Let's Encrypt certificate (pbnify.example.com)" \
			"This machine's IP address, with a certificate of its own (a LAN or VPN)"
		if [ "$mode" = 1 ]; then
			ask_valid DOMAIN --domain "Domain" ""
			[ -n "$DOMAIN" ] || ui_die "a domain is needed for this choice"
		else
			ask_valid IP --ip "IP address" "$(hostname -I 2>/dev/null | awk '{print $1}')"
		fi
	fi
fi
public_ip=$(get_env PLATFORM_PUBLIC_IP)
[ -n "$public_ip" ] || public_ip=$(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || true)
if [ -n "$DOMAIN" ]; then
	DOMAIN=$(tr '[:upper:]' '[:lower:]' <<<"$DOMAIN")
	resolved=$(getent ahostsv4 "$DOMAIN" 2>/dev/null | awk '{print $1; exit}' || true)
	if [ -z "$resolved" ]; then
		ui_warn "$DOMAIN does not resolve yet: point its A record at ${public_ip:-this host}; the certificate comes once it does"
	elif [ -n "$public_ip" ] && [ "$resolved" != "$public_ip" ]; then
		ui_warn "$DOMAIN points at $resolved, this host is $public_ip: fine behind a NAT or a proxy, else fix the A record"
	else
		ui_ok "$DOMAIN → $resolved"
	fi
	[ -n "$EMAIL" ] || ask_valid EMAIL --email "E-mail for Let's Encrypt notices (optional)" "" optional
fi

ui_step "Who may open the console"
if [ -z "$ALLOW" ] && { [ -z "$previous" ] || [ -n "$DOMAIN$IP" ]; }; then
	ui_choose who "Sign-in and 2FA always protect it. Also limit it to networks?" \
		"Private networks only (LAN, VPN: 10/8, 172.16/12, 192.168/16)" \
		"These networks (CIDRs, e.g. your VPN's)" \
		"Anywhere"
	case "$who" in
	1) ALLOW="10.0.0.0/8,172.16.0.0/12,192.168.0.0/16" ;;
	2) ask_valid ALLOW --allow "CIDRs, comma-separated" "" && ALLOW=${ALLOW// /} ;;
	3) ALLOW=any ;;
	esac
fi
[ -z "$ALLOW" ] || ui_ok "${ALLOW/any/anywhere}"

if [ -z "$FROM" ] && [ -z "$ADMIN" ] && [ ! -f .env ]; then
	ui_step "The first admin"
	ask_valid ADMIN --admin "Username (its password is asked at the end)" "admin"
fi

ui_step "Resources"
SET=()
if [ -z "$(get_env PG_SHARED_BUFFERS)" ] && [ "$ram_mb" -ge 12000 ]; then # the defaults (512 MB, 2 GB) suit 8 GB
	buffers=$((ram_mb / 4 / 1024))
	[ "$buffers" -le 8 ] || buffers=8
	SET+=(--set "PG_SHARED_BUFFERS=${buffers}GB" --set "PG_EFFECTIVE_CACHE_SIZE=$((ram_mb * 3 / 4 / 1024))GB")
	ui_ok "PostgreSQL: ${buffers} GB shared buffers, $((ram_mb * 3 / 4 / 1024)) GB cache (for $((ram_mb / 1024)) GB RAM)"
else
	ui_ok "PostgreSQL: $(get_env PG_SHARED_BUFFERS | grep . || echo 512MB) shared buffers"
fi
if [ -z "$(get_env PLATFORM_PUBLIC_IP)" ] && [ -n "$public_ip" ]; then
	ask_valid public_ip --ip "Outbound IP, for the providers' API whitelists" "$public_ip" optional
	[ -z "$public_ip" ] || SET+=(--set "PLATFORM_PUBLIC_IP=$public_ip")
fi

if [ -z "$(get_env RESTIC_REPOSITORY)" ]; then
	ui_step "Backups off this host"
	ui_info "every day a dump of the database is kept here; a copy elsewhere survives the loss of this machine"
	if ui_confirm "Set up the encrypted copy now (S3, Backblaze B2, R2 or SFTP)?" n; then
		ui_ask repo "restic repository (s3:https://…/bucket, b2:bucket:path, sftp:user@host:/path)" ""
		ui_secret pass "Password for the copies (keep it outside this host too)"
		[ -n "$repo" ] && [ -n "$pass" ] || ui_die "a repository and a password are both needed"
		SET+=(--set "RESTIC_REPOSITORY=$repo" --set "RESTIC_PASSWORD=$pass")
		key="" secret=""  # set by ui_ask/ui_secret below
		case "$repo" in
		s3:*)
			ui_ask key "S3 access key id" "" && ui_secret secret "S3 secret key"
			SET+=(--set "BACKUP_S3_KEY_ID=$key" --set "BACKUP_S3_SECRET=$secret")
			;;
		b2:*)
			ui_ask key "B2 account id" "" && ui_secret secret "B2 application key"
			SET+=(--set "BACKUP_B2_ID=$key" --set "BACKUP_B2_KEY=$secret")
			;;
		esac
		ui_ok "off-host copies to ${repo%%:*}"
	else
		ui_warn "later: RESTIC_* in .env and docker compose up -d backup-offsite (docs/BACKUPS.md)"
	fi
fi

# --- 4. the plan -----------------------------------------------------------------------------------------
ARGS=()
[ -z "$DOMAIN" ] || ARGS+=(--domain "$DOMAIN")
[ -z "$IP" ] || ARGS+=(--ip "$IP")
[ -z "$ALLOW" ] || ARGS+=(--allow "$ALLOW")
[ -z "$EMAIL" ] || ARGS+=(--email "$EMAIL")
[ -z "$ADMIN" ] || ARGS+=(--admin "$ADMIN")
ARGS+=("${SET[@]}" "${PASS[@]}")
address=${DOMAIN:-${IP:-${previous#https://}}}
ui_step "The plan"
ui_info "address      https://${address:-<this host>}/"
ui_info "open from    ${ALLOW:-as before}"
if [ -n "$ADMIN" ]; then admin_plan="$ADMIN (new)"; elif [ -n "$FROM" ]; then admin_plan="the bundle's users"; else admin_plan="as before"; fi
ui_info "admin        $admin_plan"
[ -z "$FROM" ] || ui_info "data         $(basename "$FROM")"
ui_info "then         ./deploy.sh ${ARGS[*]//RESTIC_PASSWORD=*/RESTIC_PASSWORD=…}"
ui_confirm "Go?" || ui_die "nothing done"

# --- 5. the install --------------------------------------------------------------------------------------
ui_step "Installing"
started=$(date +%s)
# a password deploy.sh makes up for the admin (no one to ask it of: --yes, no terminal) comes back in this file
PBNIFY_ADMIN_PASSWORD_FILE=$(umask 077 && mktemp) && export PBNIFY_ADMIN_PASSWORD_FILE
trap 'rm -f "$PBNIFY_ADMIN_PASSWORD_FILE"' EXIT
./deploy.sh "${ARGS[@]}"
made_password=$(cat "$PBNIFY_ADMIN_PASSWORD_FILE" 2>/dev/null || true)
rm -f "$PBNIFY_ADMIN_PASSWORD_FILE"
if [ -n "$FROM" ]; then
	ui_step "Restoring the data from the bundle"
	bash deploy/bundle.sh load
	./deploy.sh >/dev/null # every service healthy on the restored data, as after any deploy
	ui_ok "every service up on the restored data"
fi
took=$(($(date +%s) - started))

address=$(get_env SITE_ADDRESS)
admin_line=()
[ -z "$made_password" ] || admin_line=("Admin        ${B}$ADMIN${R} / ${B}$made_password${R}  ${YEL}shown once${R}")
ui_box "${B}${G1}PBNify is up${R}  ${GRY}in $((took / 60)) min $((took % 60)) s${R}" \
	"" \
	"Console      ${B}https://${address#https://}/${R}" \
	"Open from    $(get_env ADMIN_IP_ALLOWLIST | grep . || echo anywhere)" \
	"${admin_line[@]}" \
	"" \
	"Next:" \
	"  1. Sign in and set up the authenticator app (2FA)" \
	"  2. Providers: a registrar, a DNS account, a server or a hosting account" \
	"  3. Settings: the Claude key, DataForSEO for SEO and indexing" \
	"$([ -n "$FROM" ] && echo "  4. Servers: press Prepare on each (they learn this host's address)" || echo "  4. New site: a domain, then Launch")" \
	"" \
	"Every day:   ${G2}make help${R}   (status, logs, update, backup, restore, bundle)"
exit
}
