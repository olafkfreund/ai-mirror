#!/usr/bin/env bash
# Keep the daemon, session bus, graph configuration and generated tone private.
set -euo pipefail
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
mkdir -m 700 "$scratch"/{runtime,home,config}
mkdir -p "$scratch/config/pipewire/pipewire.conf.d" "$scratch/config/wireplumber/wireplumber.conf.d"
cat > "$scratch/config/pipewire/pipewire.conf.d/ai-mirror.conf" <<'CONF'
context.objects = [
  { factory = adapter args = {
    factory.name = support.null-audio-sink node.name = aim-fixture
    media.class = Audio/Sink object.linger = true
    audio.position = [ FL FR ] monitor.channel-volumes = true
  } }
  { factory = adapter args = {
    factory.name = support.null-audio-sink node.name = aim-fake-mic
    media.class = Audio/Source/Virtual object.linger = true
    audio.position = [ MONO ]
  } }
]
CONF
cat > "$scratch/config/wireplumber/wireplumber.conf.d/ai-mirror.conf" <<'CONF'
wireplumber.profiles = {
  main = {
    monitor.alsa = disabled
    monitor.alsa-midi = disabled
    monitor.bluez = disabled
    monitor.bluez-midi = disabled
    monitor.libcamera = disabled
    monitor.v4l2 = disabled
  }
}
CONF

cat > "$scratch/bus.conf" <<CONF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:path=$scratch/runtime/dbus</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*"/>
    <allow receive_sender="*"/>
    <allow own="*"/>
  </policy>
</busconfig>
CONF

env -i PATH="$PATH" HOME="$scratch/home" XDG_CONFIG_HOME="$scratch/config"   XDG_RUNTIME_DIR="$scratch/runtime" PIPEWIRE_RUNTIME_DIR="$scratch/runtime"   AI_MIRROR_PLAYBACK_OBSERVER="${AI_MIRROR_PLAYBACK_OBSERVER:?}"   AI_MIRROR_TEST_PIPEWIRE=isolated dbus-run-session --config-file="$scratch/bus.conf" -- bash -s -- "$scratch" <<'SESSION'
set -euo pipefail
scratch=$1
pipewire > "$scratch/pipewire.log" 2>&1 &
pipewire_pid=$!
trap 'kill "$pipewire_pid" "${wireplumber_pid:-}" "${tone_pid:-}" "${mic_pid:-}" 2>/dev/null || true; wait 2>/dev/null || true' EXIT
for n in $(seq 1 50); do
  test -S "$XDG_RUNTIME_DIR/pipewire-0" && break
  sleep 0.04
done
test -S "$XDG_RUNTIME_DIR/pipewire-0"
wireplumber > "$scratch/wireplumber.log" 2>&1 &
wireplumber_pid=$!
for n in $(seq 1 50); do
  pw-dump > "$scratch/graph.json"
  jq -e 'any(.[]; any(.metadata[]?; .key == "default.audio.sink" and .value.name == "aim-fixture"))' "$scratch/graph.json" >/dev/null && break
  sleep 0.04
done
jq -e 'any(.[]; any(.metadata[]?; .key == "default.audio.sink" and .value.name == "aim-fixture"))' "$scratch/graph.json" >/dev/null
jq -e '[.[] | select(.type == "PipeWire:Interface:Node") | .info.props
  | select(."media.class" | strings | startswith("Audio/")) | ."node.name"]
  | sort == ["aim-fake-mic", "aim-fixture"]' "$scratch/graph.json" >/dev/null
python3 - "$scratch/tone.wav" <<'PY'
from math import sin, tau
import struct
import sys
import wave

with wave.open(sys.argv[1], 'wb') as tone:
    tone.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
    tone.writeframes(b''.join(struct.pack('<h', int(4000 * sin(tau * 440 * n / 16000))) for n in range(16000 * 8)))
PY
pw-play --target aim-fixture "$scratch/tone.wav" > "$scratch/tone.log" 2>&1 &
tone_pid=$!
python3 tests/test_playback.py pipewire positive
python3 tests/test_playback.py pipewire brief-relink
# A null-audio-sink of class Audio/Source has no ports, so a tone player stands in for the microphone.
pw-play --target 0 -P '{ "media.class": "Audio/Source", "node.name": "aim-default-mic", "priority.session": 3000 }' \
  "$scratch/tone.wav" > "$scratch/mic.log" 2>&1 &
mic_pid=$!
default_mic='any(.[]; any(.metadata[]?; .key == "default.audio.source" and .value.name == "aim-default-mic"))'
for n in $(seq 1 50); do
  pw-dump > "$scratch/graph.json"
  jq -e "$default_mic" "$scratch/graph.json" >/dev/null && break
  sleep 0.04
done
jq -e "$default_mic" "$scratch/graph.json" >/dev/null
python3 tests/test_playback.py pipewire microphone
python3 tests/test_playback.py pipewire microphone-monitor
python3 tests/test_playback.py pipewire missing
SESSION
