# shellcheck shell=bash
# The options deploy.sh and install.sh take a value with: the value must be there, must not be the next option
# ("--ip --allow any" once gave the console the address "--allow") and must have the shape of what it names.
# Sourced, not run; a wrong value stops the script with exit 2 before anything is done.

args_ipv4() { # addr: a dotted quad, each part 0-255
	local IFS=. part parts
	[[ "$1" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || return 1
	read -ra parts <<<"$1"
	for part in "${parts[@]}"; do [ "$((10#$part))" -le 255 ] || return 1; done
}
args_ipv6() { [[ "$1" == *:* && "$1" =~ ^[0-9A-Fa-f:.]{2,45}$ ]]; }
args_ip() { args_ipv4 "$1" || args_ipv6 "$1"; }
args_cidr() { # addr[/len]
	local addr=${1%/*} len=${1##*/}
	[ "$addr" = "$1" ] && len=""
	if args_ipv4 "$addr"; then [ -z "$len" ] || { [[ "$len" =~ ^[0-9]{1,2}$ ]] && [ "$len" -le 32 ]; }; else
		args_ipv6 "$addr" && { [ -z "$len" ] || { [[ "$len" =~ ^[0-9]{1,3}$ ]] && [ "$len" -le 128 ]; }; }
	fi
}
args_allow() { # "any", or addresses and CIDRs separated by commas
	local IFS=, item items
	[ "$1" = any ] && return 0
	read -ra items <<<"$1"
	[ "${#items[@]}" -gt 0 ] || return 1
	for item in "${items[@]}"; do args_cidr "${item// /}" || return 1; done
}

args_check() { # option value: true when the value fits the option, else says why (on stderr) and is false
	local option=$1 value=${2-}
	if [ -z "$value" ] || [[ "$value" == -* ]]; then
		echo "$option wants a value${value:+, got the option $value}" >&2
		return 1
	fi
	case "$option" in
	--ip) args_ip "$value" ;;
	--domain) [[ "$value" =~ ^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z][A-Za-z0-9-]{0,62}$ ]] && [ "${#value}" -le 253 ] ;;
	--allow) args_allow "$value" ;;
	--email) [[ "$value" =~ ^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$ ]] ;;
	--admin) [[ "$value" =~ ^[A-Za-z0-9@.+_-]{1,150}$ ]] ;; # Django's username characters
	*) true ;;
	esac || {
		case "$option" in
		--ip) echo "--ip wants an IPv4 or IPv6 address, got: $value" >&2 ;;
		--domain) echo "--domain wants a host name such as pbnify.example.com, got: $value" >&2 ;;
		--allow) echo "--allow wants \"any\" or addresses/CIDRs separated by commas (10.8.0.0/24,203.0.113.7), got: $value" >&2 ;;
		--email) echo "--email wants an e-mail address, got: $value" >&2 ;;
		--admin) echo "--admin wants a username: letters, digits and @ . + - _ (up to 150), got: $value" >&2 ;;
		esac
		return 1
	}
}

args_value() { args_check "$@" || exit 2; } # option value: the command line's check, exit 2 on a wrong value
