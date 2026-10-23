#!/usr/bin/env bash
# One message to the team's Telegram chat (TELEGRAM_TOKEN, TELEGRAM_CHAT_ID); nothing when they are not set.
#   deploy/ci/notify.sh "<text>"
set -euo pipefail

if [ -z "${TELEGRAM_TOKEN:-}" ] || [ -z "${TELEGRAM_CHAT_ID:-}" ]; then
	echo "Telegram is not set up: not sent"
	exit 0
fi
# the token goes in a config file, not on the command line, where the process list would show it
curl -fsS --max-time 15 -o /dev/null -K - --data-urlencode "chat_id=$TELEGRAM_CHAT_ID" \
	--data-urlencode "text=${1:?usage: notify.sh <text>}" --data-urlencode disable_web_page_preview=true \
	<<<"url = \"https://api.telegram.org/bot$TELEGRAM_TOKEN/sendMessage\""
echo "sent"
