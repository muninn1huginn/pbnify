# shellcheck shell=bash
# The terminal look of PBNify's scripts (install.sh, deploy.sh, deploy/bundle.sh, the Makefile): the banner, steps,
# notes, questions and the closing box. Sourced, not run. Colours only on a terminal, and never with NO_COLOR set
# (no-color.org) or TERM=dumb: CI logs and pipes get plain text.

shopt -s extglob # ui_box strips colour codes with a pattern

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ] && [ "${TERM:-dumb}" != dumb ]; then
	B=$'\033[1m' R=$'\033[0m'
	if [[ "${COLORTERM:-}" =~ ^(truecolor|24bit)$ ]]; then
		G1=$'\033[38;2;127;240;182m' G2=$'\033[38;2;95;215;156m' G3=$'\033[38;2;63;191;130m'
		G4=$'\033[38;2;47;160;108m' G5=$'\033[38;2;31;122;82m'
	else
		G1=$'\033[38;5;121m' G2=$'\033[38;5;115m' G3=$'\033[38;5;72m' G4=$'\033[38;5;36m' G5=$'\033[38;5;29m'
	fi
	RED=$'\033[38;5;203m' YEL=$'\033[38;5;221m' GRY=$'\033[38;5;245m'
else
	B="" R="" G1="" G2="" G3="" G4="" G5="" RED="" YEL="" GRY=""
fi

ui_banner() { # [subtitle]: the wordmark in the brand's greens, the version and the host under it
	local version host
	version=$(git -C "${PBNIFY_ROOT:-.}" describe --tags --always --dirty 2>/dev/null || echo "unknown")
	host=$(hostname 2>/dev/null || echo "?")
	printf '\n'
	printf '%s  ██████╗ ██████╗ ███╗   ██╗██╗███████╗██╗   ██╗%s\n' "$G1" "$R"
	printf '%s  ██╔══██╗██╔══██╗████╗  ██║██║██╔════╝╚██╗ ██╔╝%s\n' "$G2" "$R"
	printf '%s  ██████╔╝██████╔╝██╔██╗ ██║██║█████╗   ╚████╔╝ %s\n' "$G3" "$R"
	printf '%s  ██╔═══╝ ██╔══██╗██║╚██╗██║██║██╔══╝    ╚██╔╝  %s\n' "$G3" "$R"
	printf '%s  ██║     ██████╔╝██║ ╚████║██║██║        ██║   %s\n' "$G4" "$R"
	printf '%s  ╚═╝     ╚═════╝ ╚═╝  ╚═══╝╚═╝╚═╝        ╚═╝   %s\n' "$G5" "$R"
	printf '\n  %s%s%s  %s·%s  %s  %s·%s  %s\n' "$B" "${1:-From a domain to a live, guarded site}" "$R" \
		"$GRY" "$R" "$version" "$GRY" "$R" "$host"
	printf '  %s%s%s\n\n' "$GRY" "──────────────────────────────────────────────────────────────" "$R"
}

UI_STEP=0
ui_step() { # title: a numbered section
	UI_STEP=$((UI_STEP + 1))
	printf '\n%s%s[%s]%s %s%s%s\n' "$B" "$G3" "$UI_STEP" "$R" "$B" "$*" "$R"
}
ui_ok() { printf '  %s✔%s %s\n' "$G2" "$R" "$*"; }
ui_warn() { printf '  %s▲%s %s\n' "$YEL" "$R" "$*"; }
ui_err() { printf '  %s✖%s %s\n' "$RED" "$R" "$*" >&2; }
ui_info() { printf '  %s•%s %s\n' "$GRY" "$R" "$*"; }
ui_die() {
	ui_err "$*"
	exit 1
}

# Questions read the terminal itself, so they work when the script is piped in (curl … | bash).
UI_TTY=/dev/tty
ui_tty() { { : <"$UI_TTY"; } 2>/dev/null; } # a terminal to read: /dev/tty exists without one too (CI, cron)
ui_can_ask() { [ -z "${PBNIFY_YES:-}" ] && ui_tty; }

# Their locals are all __-prefixed: printf -v assigns the caller's variable by name, and a local of the same name
# here (ui_confirm and ui_choose pass "answer") would take the value instead, losing what was typed.
ui_ask() { # var prompt [default]: the answer, or the default on Enter (or without a terminal)
	local __var=$1 __prompt=$2 __default=${3:-} __answer=""
	if ui_can_ask; then
		printf '  %s?%s %s%s%s ' "$G1" "$R" "$__prompt" "${__default:+ ${GRY}[${__default}]${R}}" "$GRY›$R" >"$UI_TTY"
		IFS= read -r __answer <"$UI_TTY" || true
	fi
	printf -v "$__var" '%s' "${__answer:-$__default}"
}

ui_secret() { # var prompt: read without echo; empty is allowed (the caller decides)
	local __var=$1 __prompt=$2 __answer=""
	if ui_can_ask; then
		printf '  %s?%s %s %s›%s ' "$G1" "$R" "$__prompt" "$GRY" "$R" >"$UI_TTY"
		IFS= read -rs __answer <"$UI_TTY" || true
		printf '\n' >"$UI_TTY"
	fi
	printf -v "$__var" '%s' "$__answer"
}

ui_confirm() { # prompt [y|n default]: true for yes
	local __reply="" __default=${2:-y}
	ui_ask __reply "$1 $([ "$__default" = y ] && echo '(Y/n)' || echo '(y/N)')" ""
	__reply=${__reply:-$__default}
	[[ "$__reply" =~ ^[Yy] ]]
}

ui_choose() { # var prompt option…: a numbered menu; the first option is the default
	local __var=$1 __prompt=$2 __i=1 __reply="" __option
	shift 2
	if ui_can_ask; then
		printf '  %s?%s %s\n' "$G1" "$R" "$__prompt" >"$UI_TTY"
		for __option in "$@"; do
			printf '      %s%d)%s %s\n' "$G3" "$__i" "$R" "$__option" >"$UI_TTY"
			__i=$((__i + 1))
		done
	fi
	ui_ask __reply "Choose" 1
	[[ "$__reply" =~ ^[0-9]+$ ]] && [ "$__reply" -ge 1 ] && [ "$__reply" -le $# ] || __reply=1
	printf -v "$__var" '%s' "$__reply"
}

ui_box() { # line…: the closing summary in a frame
	local width=0 line
	for line in "$@"; do
		local plain=${line//$'\033'\[*([0-9;])m/}
		[ ${#plain} -le "$width" ] || width=${#plain}
	done
	width=$((width + 2))
	printf '\n  %s╭%s╮%s\n' "$G3" "$(printf '─%.0s' $(seq "$width"))" "$R"
	for line in "$@"; do
		local plain=${line//$'\033'\[*([0-9;])m/}
		printf '  %s│%s %s%*s %s│%s\n' "$G3" "$R" "$line" $((width - 2 - ${#plain})) "" "$G3" "$R"
	done
	printf '  %s╰%s╯%s\n\n' "$G3" "$(printf '─%.0s' $(seq "$width"))" "$R"
}
