#!/usr/bin/env bash
# The real libatspi against fake applications, on a D-Bus of its own. Never touches the desktop.
set -euo pipefail
cd "$(dirname "$0")"
unset DISPLAY WAYLAND_DISPLAY HYPRLAND_INSTANCE_SIGNATURE AT_SPI_BUS_ADDRESS
XDG_RUNTIME_DIR=$(mktemp -d)
export XDG_RUNTIME_DIR
trap 'rm -rf "$XDG_RUNTIME_DIR"' EXIT
# Four buses at once: each has one fake registry at a time, and a stalled application costs real seconds.
jobs=()
for part in mute error type rest; do
  # shellcheck disable=SC2016
  dbus-run-session ${DBUS_SESSION_CONFIG:+--config-file="$DBUS_SESSION_CONFIG"} -- bash -c '
    export AT_SPI_BUS_ADDRESS=$DBUS_SESSION_BUS_ADDRESS AI_MIRROR_PRIVATE_BUS=$DBUS_SESSION_BUS_ADDRESS
    exec python3 check_atspi_failures.py "$1"' bash "$part" &
  jobs+=($!)
done
status=0
for job in "${jobs[@]}"; do wait "$job" || status=1; done
exit "$status"
