---
status: approved
issue: 141
spec: spec/2026-12-21-141-microphone-capture.md
coders:
  2: claude   # independent and heavy: playback.py and the C observer share no file with step 1, and pass tests/test_playback.py alone; Claude, so the Codex diff review is another provider
  3: claude   # independent: QML wording and badge, checked by tests/test_agent_indicator.py alone
tiers:
  1: "heavy — consent and the gate: who may record the room, refusal over unattended SSH, one question at a time"
  2: "heavy — privacy: link verification decides which device's audio is recorded"
  3: "standard — QML wording and badge fill, with an indicator regression test"
  4: "heavy — the opt-in that decides whether room recording exists on a host; checked by new module-eval and wrapper cases"
  5: "light — documentation only"
reviewers:
  - codex       # plan review (agent-team default)
  - codex-diff  # diff review; Codex implemented no step, so it does not share the implementers' blind spots
files:
  - plan/2026-12-21-141-microphone-capture.md
  - src/ai_mirror/audio.py
  - src/ai_mirror/mcp.py
  - src/ai_mirror/playback.py
  - src/playback-observer/main.c
  - plugin/AgentConfirmDialog.qml
  - plugin/AgentOverlay.qml
  - flake.nix              # enableMicrophone wrapper flag and the audio.microphone.enable option
  - tests/test_audio_consent.py
  - tests/test_playback.py
  - tests/test_agent_indicator.py
  - tests/test_invariants.py
  - tests/check_playback.sh   # real-PipeWire check gains a default Audio/Source
  - docs/usage.md
  - README.md
  - AGENTS.md
dependencies: []
---

# Plan: requested microphone capture

A new MCP-only tool, `microphone_listen {seconds 1-5, generation}`. It is
`audio_listen` (#103) pointed at the default PipeWire source, and it is
listed only when the owner sets `programs.ai-mirror.audio.microphone.enable`
(off by default, requires `audio.enable`). It reuses the `audio.json`
consent request, with a new `source` field. That gives it per-request
human consent, a 15 s timeout that denies, one question at a time, and
holder, generation and instance binding. It also reuses the dialog, the
`visible` indicator handshake and the cancel path. Only these differ:

- the target node (`Audio/Source` from `default.audio.source`);
- the link rule (non-monitor output ports of that source only);
- the dialog and badge wording, and a filled urgent badge.

Unattended SSH sessions never see the tool, and are refused if they call
it. PCM stays in memory and is dropped on any exception. Nothing is
written to disk, and there is no capture outside an approved call. No
whisper transcript.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a bounded microphone recording reaches the agent only after the human allows that request | tests/test_audio_consent.py (confirm, unanswered, deny, timeout, unattended refusal, hidden from unattended and 2024-11-05 tools/list); tests/test_playback.py source fixtures; nix flake check playback (real PipeWire source) | pre-merge |
| O2 a microphone-specific indicator shows while recording | tests/test_agent_indicator.py badge text and fill per source; dialog title and body with the room warning per source | pre-merge |
| O3 revoke or deny stops capture at once and no audio reaches the agent | tests/test_audio_consent.py revocation mid-capture, lost indicator, deny discards the request; stdio test revoking after capture and before delivery sends no audio | pre-merge |
| O4 nothing reads the microphone without a request | tests/test_audio_consent.py real capture entry with playback._spawn intercepted for denied, expired and approved-but-never-visible; tests/test_invariants.py pw-record only in playback.capture | pre-merge |

## Steps

1. **`src/ai_mirror/audio.py` and `src/ai_mirror/mcp.py`: the request and
   the tool.**
   - `audio.consent(seconds, generation, cancel=None, source='playback')`
     (line 100). Validate that `source` is `'playback'` or `'microphone'`,
     store it in the request dict (line 120), and let the denied and
     expired error text name it ("microphone recording was denied").
     `ui()`, `pending()` and `require_visible` stay unchanged.
   - `audio.consent` keeps `source='playback'` as its default, and
     `playback.capture` (step 2) does the same. Existing callers and the
     `tests/test_playback.py` fixtures (`capture(1, 'fixture', ...)` at
     lines 103 and 395) are unchanged.
   - `mcp.py` line 130: append a `microphone_listen` tool with the same
     schema as `audio_listen` when `AI_MIRROR_MICROPHONE == '1'`. The
     description says it records the room.
   - Delivery (around line 741): `options = {'delivery': delivery}` is set
     only for `audio_listen`. Extend it to `microphone_listen`, so a
     revocation after capture and before the response is written still
     runs `delivery.verify` and sends no audio.
   - Legacy protocol 2024-11-05 (lines 713 and 719): both the `tools/list`
     exclusion and the `tools/call` refusal name only `audio_listen`.
     Apply both to `microphone_listen` too, through one shared tuple
     `AUDIO_TOOLS`.
   - Add it to the reading set at line 525, next to `audio_listen`.
   - Dispatch it at line 529 by sharing the `audio_listen` branch, which
     passes `source` to `consent` and `capture`.
   - In `_call_tool`, refuse `microphone_listen` with `not_owner` when
     `unattended is not None`, before `consent` writes anything.
   - In `tools/list` (line 711), leave it out when `self.unattended` is
     set.
   - Tests in `tests/test_audio_consent.py`. For the consent outcomes,
     capture is stubbed:
     - it returns audio only after `_audio-ui confirm`;
     - unanswered, deny and timeout give `not_owner`;
     - the request file has `source: microphone`;
     - unattended calls are refused with no `audio.json` written, and the
       tool is absent from the unattended `tools/list`;
     - a revocation mid-capture (generation bump and cancel) returns no
       audio content;
     - a lost indicator gives `unavailable`;
     - O4 calls the REAL `playback.capture` through the MCP dispatch,
       with `playback._spawn` replaced by a recorder that fails the test
       if it is called. That covers deny, timeout, and approved but the
       indicator never visible. With `guard` armed, it is never reached.
   - In the stdio tests in `tests/test_playback.py`, next to
     `test_revoke_at_delivery_discards_audio` (line 326) and the
     2024-11-05 case (line 294):
     - a capture succeeds, control is revoked before delivery, and the
       written response carries no audio content;
     - under protocol 2024-11-05, `microphone_listen` is absent from
       `tools/list`, and a direct `tools/call` gives -32602.
   - `tests/test_invariants.py`: `pw-record` appears only inside
     `playback.capture` (source grep), and the microphone tool is never
     spawned from any other module.
   → verify by `python3 -m unittest discover -s tests -p 'test_audio_consent.py' -v && python3 -m unittest discover -s tests -p 'test_playback.py' -v && python3 -m unittest discover -s tests -p 'test_invariants.py' -v`
   Deps: none
   Traps:
   - Tests cannot reach the desktop: `guard.arm()` in `setUp`, and the
     check stays on `playback._spawn`.
   - Unexpected exceptions become `isError` results, never a dead server.
   - Revocation publishes the generation before signaling; do not add
     state reads under the lock that delay it.
   - `audio_listen` behaviour and its tests stay unchanged.
   Skills: none

2. **`src/ai_mirror/playback.py` and `src/playback-observer/main.c`:
   record the default source.**
   - `main.c`: after `pw_init`, take an optional metadata key from
     `argv[1]` (default `default.audio.sink`), and compare it in
     `metadata()` (line 92) instead of the literal.
   - `playback.py`: `capture(seconds, request_id, check, cancel, scope,
     source='playback')` (line 235). For the microphone it:
     - spawns the observer with `default.audio.source`;
     - replaces `Graph.sink()` (line 155) with
       `Graph.target_node(media_class)`, which takes `Audio/Sink` or
       `Audio/Source` and keeps the same uniqueness and liveness checks;
     - names the recorder `ai-mirror-microphone-<id>` and leaves
       `stream.capture.sink` out of the pw-record properties.
   - In `monitor_links()` (line 166), each recorder link must come from
     the approved node. For playback the port must be a monitor output,
     as today. For the microphone it must be an output port whose
     `port.monitor` is not `true`. Anything else raises `unavailable`.
   - `verify()` (line 301) compares the default against the target for
     whichever source is in use.
   - Fixtures in `tests/test_playback.py`: a default `Audio/Source`
     linked from a plain output port passes. These are refused: a monitor
     port, another node, two candidate sources, and a default source that
     changes before delivery. All existing playback cases pass unchanged.
   - `tests/check_playback.sh` (the real-PipeWire flake check, `checks.playback`):
     - add a `support.null-audio-sink` node with
       `media.class = Audio/Source` and make it the default source;
     - capture 1 s with `source='microphone'` and assert the expected byte
       length;
     - assert that a recorder linked to the sink monitor is refused.
   → verify by `python3 -m unittest discover -s tests -p 'test_playback.py' -v && nix build .#ai-mirror-with-audio && nix build .#checks.x86_64-linux.playback`
   Deps: none
   Traps:
   - The `guard` check stays on `_spawn`, the innermost real call.
   - Child processes get `DEVNULL` or pipes, never the MCP stdout.
   - No PCM is read before the topology is verified.
   - `pw_init` may consume argv, so read the key after it.
   Skills: none

3. **`plugin/AgentConfirmDialog.qml` and `plugin/AgentOverlay.qml`:
   wording and badge.**
   - Dialog (lines 123-151): when `request.source === "microphone"`, the
     title reads "Allow microphone recording?" and the body "Record N
     seconds from the microphone. It hears everyone in the room. <kill
     key> stops it. This request expires in Ns."
   - Overlay (lines 236-247): while `audioRecording` and
     `audio.source === "microphone"`, the badge text reads "Recording
     microphone · <kill key> to stop", with `appearance.urgent` as its
     fill.
   - `ConfirmKeys.js`, the `_audio-ui` handshake and the frame surface do
     not change.
   - `tests/test_agent_indicator.py` pins these strings in the QML
     source:
     - the badge text and fill per source;
     - for the microphone: the dialog title "Allow microphone
       recording?", the body "seconds from the microphone" and the room
       warning "It hears everyone in the room.";
     - for playback: the unchanged "Allow desktop playback capture?" title
       and body.
   → verify by `python3 -m unittest discover -s tests -p 'test_agent_indicator.py' -v && node --test tests/ && nix build .#plugin`
   Deps: none
   Traps:
   - #78: the frame stays always mapped; no new layer surface.
   - No symlinks in `plugin/`.
   - The key rule is untouched.
   Skills: none

4. **`flake.nix`: the opt-in.**
   - `packagesFor` (line 40) gains `enableMicrophone`. The wrapper
     (lines 84-87) sets `AI_MIRROR_MICROPHONE 1` only when both audio and
     microphone are on, and otherwise uses `--unset AI_MIRROR_MICROPHONE`.
   - Home Manager (line 325): add `audio.microphone.enable =
     lib.mkEnableOption "consent-gated MCP microphone capture"`, with an
     assertion that it requires `audio.enable`, and pass it through at
     line 298.
   - Update every other `packagesFor` caller, including
     `ai-mirror-with-audio` at line 290 (microphone off).
   - Add a flake check, `checks.microphone-option`. It runs
     `lib.evalModules` on `homeManagerModules.default` plus a stub module:
     a freeform type for the Home Manager options the module sets, and a
     declared `assertions` option. It covers three cases:
     - **default:** microphone off, and the built `bin/ai-mirror` wrapper
       contains `--unset AI_MIRROR_MICROPHONE`;
     - **audio and microphone on:** the wrapper sets
       `AI_MIRROR_MICROPHONE 1`;
     - **microphone alone:** a failing assertion that names
       `audio.enable`.
   → verify by `nix build .#checks.x86_64-linux.microphone-option && nix flake check`
   Deps: 1 (the env name)
   Traps:
   - The plugin and package versions are unchanged (that is the release's
     job).
   - Do not add a home-manager flake input; stub the options instead.
   - The microphone stays off unless explicitly enabled.
   Skills: nix-language

5. **`docs/usage.md`, `README.md`, `AGENTS.md`: docs.**
   - Add a `microphone_listen` row next to `audio_listen` (line 186).
   - Add a "Microphone" paragraph after the audio section (line 569):
     the opt-in, per-request consent, never over unattended SSH, the
     badge, in memory only.
   - Add the HM option to the README.
   - Add one line to the AGENTS.md code map for `audio.py`/`playback.py`
     covering the source field.
   → verify by `python3 -m unittest discover -s tests` (the docs tests still pass)
   Deps: 1, 4
   Traps: none
   Skills: none

## Post-merge

1. With the owner's OK, enable `audio.microphone.enable` on p620 and
   apply Home Manager. In a scratch window, request control, call
   `microphone_listen {seconds: 2, generation: <from status>}`, and confirm in the dialog. Check
   that the WAV is non-silent and that a screenshot during capture shows
   the microphone badge. Then repeat, and press the kill key mid-capture:
   no audio is returned. If a USB or Bluetooth headset is refused with
   `unavailable`, record its link layout in `measured.md` and open a
   follow-up issue. Do not widen the link rule here.

## Tests

- `python3 -m unittest discover -s tests -v`: all pass, including the new
  cases in `test_audio_consent`, `test_playback` and `test_agent_indicator`.
- `node --test tests/`: passes.
- `nix flake check`: passes.
- `nix build .#ai-mirror .#ai-mirror-input .#plugin`: builds.
- `nix run .#compositor-check`: passes unchanged (no microphone in the
  guest; this guards against regressions in consent and revocation).

## Rollback

Set `programs.ai-mirror.audio.microphone.enable = false` (the default) and
apply Home Manager. The tool disappears from `tools/list`. For a code
rollback, revert the merge commit. `audio.json` requests written without
`source` default to playback, so no state migration is needed.

## Deviations

- Step 2: a `support.null-audio-sink` with media.class Audio/Source exposes no ports, so `tests/check_playback.sh` uses a `pw-play` stream posing as the default source instead; it also proves real sound. Some playback error texts now name the source kind ("output sink" instead of "output"); no test assertion changed.
- Step 2: the class match is exactly Audio/Source as planned, so a default source reporting Audio/Source/Virtual (some echo-cancel or filter-chain setups) is refused with `unavailable`.
- Step 3: on the urgent microphone fill the badge text uses appearance.background, not foreground, for contrast (about 5.6:1 against 3:1). `node --test tests/` fails on Node 24; the check runs `node --test tests/*.mjs`.
- Step 4: the stub module also declares `home` as a freeform submodule with a typed `packages` list, because a bare freeform `home.packages` rejects the module's merged definitions as conflicting. The microphone wrapper flag sits before the audio block so neither branch needs a trailing continuation.
- After the Codex PR review (P1 on audio.py:130): an overlay older than this change treats a microphone request as playback, so its "Allow desktop playback capture?" answer would authorize the microphone. The overlay now names the source it showed (`_audio-ui confirm|visible <id> <source>`), and `audio.ui` refuses a confirm or visible whose source differs from the request; an old overlay names none and is read as playback, so it fails closed for the microphone. Deny needs no source.

## Evidence

- 1: `python3 -m unittest discover -s tests -p 'test_audio_consent.py'` → Ran 20 tests, OK
- 1: `python3 -m unittest discover -s tests -p 'test_playback.py'` → Ran 21 tests, OK
- 1: `python3 -m unittest discover -s tests -p 'test_invariants.py'` → Ran 95 tests, OK
- 1: `python3 -m unittest discover -s tests` → Ran 1108 tests, OK
- 1 red: `python3 -m unittest discover -s tests -p 'test_audio_consent.py'` on unchanged src → FAILED (errors=13); `-p 'test_playback.py'` → FAILED (failures=2, errors=1)
- 2: `python3 -m unittest discover -s tests` → Ran 1114 tests, OK
- 2: `nix build .#ai-mirror-with-audio .#checks.x86_64-linux.playback` → exit 0 (microphone tone captured from a live Audio/Source, sink-monitor recorder refused)
- 2 red: `python3 -m unittest discover -s tests -p 'test_playback.py'` with the new tests on f6da200 source → FAILED (errors=6)
- 3: `python3 -m unittest discover -s tests -p 'test_agent_indicator.py'` → OK; full suite Ran 1114 tests, OK
- 3: `node --test tests/test_confirm_keys.mjs` → pass 7, fail 0; `nix build .#plugin` → exit 0
- 4: `nix build .#checks.x86_64-linux.microphone-option` → exit 0 (default wrapper unsets AI_MIRROR_MICROPHONE; audio+microphone sets AI_MIRROR_MICROPHONE='1'; audio alone does not; microphone alone fails an assertion naming audio.enable)
- 4: `nix flake check` → all checks passed
- 4: built `.#ai-mirror` wrapper → unset AI_MIRROR_MICROPHONE, unset AI_MIRROR_AUDIO; `.#ai-mirror-with-audio` → unset AI_MIRROR_MICROPHONE, AI_MIRROR_AUDIO='1'
- 4 red: `nix build .#checks.x86_64-linux.microphone-option` with the assertion replaced by `true` → error: assertion '((lib).any ((lib).hasInfix "audio.enable") alone)' failed, exit 1
- 5: `python3 -m unittest discover -s tests` → OK after docs/usage.md, README.md and AGENTS.md
- O1: `PYTHONPATH=tests python3 -B -m unittest test_audio_consent test_playback test_invariants` → OK: microphone_listen returns a WAV only after its own confirmation; only with AI_MIRROR_AUDIO=1 and AI_MIRROR_MICROPHONE=1; refused over unattended SSH
- O1: `nix build .#checks.x86_64-linux.playback` → exit 0 (step 2): an isolated PipeWire source is recorded; monitor and virtual sources are refused
- O2: `node --test tests/*.mjs` → pass; the dialog asks "Allow microphone recording?" and the frame shows "Recording microphone" (a4d1a14)
- O3: `PYTHONPATH=tests python3 -B -m unittest test_audio_consent test_playback` → OK: deny, expiry, revocation after capture and before delivery return no audio
- O4: `PYTHONPATH=tests python3 -B -m unittest test_invariants` → OK: test_recording_starts_only_in_playback_capture; `nix build .#checks.x86_64-linux.microphone-option` → exit 0 (off by default)
- 3: after the Codex PR review fix, `python3 -m unittest discover -s tests` → OK; `nix build .#plugin .#checks.x86_64-linux.overlay-load` → exit 0
- 3 red: `python3 -m unittest test_audio_consent.MicrophoneListen.test_an_overlay_that_names_no_source_cannot_approve_or_show_the_microphone` without the audio.py fix → FAIL, 0 != 1 (the old overlay's confirm was accepted)

## Review triage

- codex r1: 6 findings
- codex r1 F1 [blocker] delivery scope forwarded only for audio_listen; extend to microphone_listen and test revoke after capture, before delivery => fixed (plan/2026-12-21-141-microphone-capture.md)
- codex r1 F2 legacy 2024-11-05 exclusions name only audio_listen; apply to both and test discovery and direct call => fixed (plan/2026-12-21-141-microphone-capture.md)
- codex r1 F3 O4 invariant test had no step and the spawn assertion was vacuous with capture stubbed; assign to step 1 and exercise real capture with _spawn intercepted => fixed (plan/2026-12-21-141-microphone-capture.md)
- codex r1 F4 step 1 verify command fails and step 2 should build .#ai-mirror-with-audio => fixed (plan/2026-12-21-141-microphone-capture.md)
- codex r1 F5 step 4 module eval does not instantiate configs; add eval cases and wrapper check, raise to heavy => fixed (plan/2026-12-21-141-microphone-capture.md)
- codex r1 F6 dialog test must pin the microphone body and room warning => fixed (plan/2026-12-21-141-microphone-capture.md)
- codex-diff r1: 3 findings
- codex-diff r1 F1 [blocker] require a device-backed microphone, since Audio/Source does not prove a physical device => rejected: the approved spec records the person's default source with per-request consent; a device requirement would refuse real noise-suppression sources (EasyEffects, RNNoise filter chains are Audio/Source nodes with ordinary ports), and monitor and Audio/Source/Virtual sources are already refused
- codex-diff r1 F2 [blocker] pw-record starts before its links are verified, so a monitor link can be sampled into the pipe before rejection => rejected: nothing is delivered until the links are verified, and a rejected sample is discarded from a private pipe; this is the approved audio_listen design the spec reuses
- codex-diff r1 F3 the audio-only wrapper check used `! grep`, which errexit ignores => fixed (flake.nix)
