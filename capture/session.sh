#!/bin/sh
# Launches a Chromium-based browser with ATK N9 byte capture enabled.
#
# The native messaging host inherits the browser's environment, so the capture
# flag must be set on the browser process itself. Any window opened from an
# already running instance keeps the environment of the original launch.
set -eu

export ATK_N9_CAPTURE=1
export ATK_N9_LOG="${ATK_N9_LOG:-${XDG_STATE_HOME:-$HOME/.local/state}/atk-n9/capture.log}"
mkdir -p "$(dirname "$ATK_N9_LOG")"

browser="${ATK_N9_BROWSER:-$HOME/browsers/vivaldi/vivaldi-snapshot/vivaldi-snapshot}"

printf '%s\n' "capture log: $ATK_N9_LOG"
printf '%s\n' "browser:     $browser"
exec "$browser" "$@"
