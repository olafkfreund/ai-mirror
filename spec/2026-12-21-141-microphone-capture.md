---
status: approved
issue: 141
intent: intent/2026-12-21-141-microphone-capture.md
---

# Spec: requested microphone capture

## Design

Microphone capture is `audio_listen` (#103) pointed at a different PipeWire
node. It reuses the consent file, dialog, indicator handshake, cancel path
and verified recorder. Only the target node, the link rule and the words
the human sees change.

**Tool.** A new MCP tool `microphone_listen {seconds 1-5, generation}`,
next to `audio_listen` in `src/ai_mirror/mcp.py` (`TOOLS`, around line 131).
It is listed only when `AI_MIRROR_MICROPHONE=1`. The flake wrapper sets
that from a new Home Manager option, `programs.ai-mirror.audio.microphone.enable`
(default off, needs `audio.enable`), the way `AI_MIRROR_AUDIO` is set
today (`flake.nix` lines 84-87 and 325). The tool is MCP-only like
`audio_listen`: `audio.consent` already requires `control.SERVER`, an
MCP-owned grant, so there is no CLI subcommand.

**Unattended SSH: never.** `_call_tool` (`mcp.py` line 516) refuses
`microphone_listen` with `not_owner` when `unattended is not None`, before
any consent is written. The unattended server also leaves it out of its
tool list, so a remote agent never sees it.

**Consent per request** (`src/ai_mirror/audio.py`). `consent(seconds,
generation, cancel, source='playback')` writes `source` into the request
in `audio.json`. Everything else stays: a 15 s answer window, denial or
timeout ends it, one question at a time (`ask.taken()`), held input
released first (`control.HELPER.cancel()`), and the request is bound to
holder, generation and instance (`_matches`). Error text names the source
("microphone recording was denied"). `ui()` and `require_visible` do not
change. No second state file, so the dialog still shows one question at a
time.

**Dialog** (`plugin/AgentConfirmDialog.qml` lines 123-151). When
`request.source === "microphone"`, the title reads "Allow microphone
recording?" and the body "Record N seconds from the microphone. It hears
everyone in the room. <kill key> stops it." The key rule
(`ConfirmKeys.js`) does not change.

**Indicator** (`plugin/AgentOverlay.qml` lines 236-247). The badge already
appears only after approval, and the server waits for its `visible`
handshake before capture (`require_visible`, renewed every
`INDICATOR_TIMEOUT` = 2 s). For the microphone the badge reads
"Recording microphone · <kill key> to stop" and uses
`appearance.urgent` as its fill, not only as its border. That makes it
different from the playback badge at a glance (O2).

**Capture** (`src/ai_mirror/playback.py`). `capture(..., source='playback')`:

- `Graph.sink()` becomes `Graph.target_node(media_class)`: the unique
  live node named by the default metadata, with media class
  `Audio/Sink` (playback) or `Audio/Source` (microphone).
- `monitor_links()` checks, for the microphone, that every recorder link
  comes from an output port of the approved source with
  `port.monitor` not `true`. For playback it still requires the sink
  monitor port (`out[1:] != (source, 'true', 'o')`). A link from any other
  node still raises `unavailable`.
- `pw-record` gets the same argv without `stream.capture.sink`, with
  `--target` set to the source's serial. The node name becomes
  `ai-mirror-microphone-<id>`.
- `verify()` before delivery checks that the default source did not
  change.

**Observer** (`src/playback-observer/main.c` line 92). It reports only
`default.audio.sink` today. It takes the metadata key as an optional
`argv[1]` (default `default.audio.sink`), and `capture` passes
`default.audio.source` for the microphone. This is a three-line C
change, with no new dependency.

**Revocation and denial (O3)** go through the existing path. Every read
loop calls `check()`, which calls `observation.check()` and
`audio.require_visible()`, and that calls `control.require_agent()`.
Revocation sends SIGUSR1, then `HELPER.abort()`, then `cancel`, so
`Graph.wait` returns at once. The `ExitStack` stops `pw-record` and the
observer. The PCM is held in a local `bytearray` and never returned when
an exception unwinds. Nothing is written to disk.

**No background capture (O4).** `pw-record` is spawned only from
`playback.capture`, which runs only after `audio.consent` yields an
approved, visible request. There is no buffer and nothing survives the
call.

**Docs.** Add the tool to `docs/usage.md` next to `audio_listen`, a line
to the AGENTS.md code map for `playback.py`/`audio.py`, and the HM option
to the README.

## Alternatives rejected

- **A separate `mic.py` with its own state file and dialog kind.** It
  would duplicate about 140 lines of consent logic, and it could put two
  questions on screen at once. Sharing `audio.json` keeps one question at
  a time.
- **Consent once per grant.** The owner ruled it out in the intent: the
  room is not the desktop.
- **`audio.enable` covering the microphone too.** Hosts that enabled
  playback capture would start offering room recording after an upgrade.
  A separate opt-in keeps the microphone off until the owner turns it on.
- **`pw-record` without a target, letting PipeWire pick.** The node could
  move to another source without anyone seeing it. The verified link
  topology is what makes the capture provably the default microphone.
- **Using `parecord` or `arecord`.** That means another code path, and it
  cannot report the PipeWire link identity that `playback.py` verifies.
- **A whisper.cpp transcript.** Out of scope by the owner's decision.

## Risks

- **Link layout on real hardware.** A USB or Bluetooth headset source may
  expose several output ports, or link through an adapter node.
  `monitor_links` would then refuse with `unavailable`. That is safe, but
  it may not work on p620's devices until they are measured. Measure on
  the target host before merge (post-merge check below).
- **Echo cancellation and filter-chain sources**, where the default
  source is a virtual `Audio/Source` node. They pass the class check by
  design, because the default source is what the owner chose.
- **Shared `audio.json`.** A bug in `source` handling could show the
  playback wording for a microphone request. Tests pin the wording per
  source.
- **QML.** A wrong binding could hide the badge, but capture then fails
  closed: no `visible` handshake, no audio.

## Verification

- O1: in `tests/test_audio_consent.py`, `microphone_listen` with a stubbed
  capture returns audio only after `_audio-ui confirm`. It is refused when
  the request is unanswered, denied or timed out, and when the call comes
  over unattended SSH (`unattended` set) before any request is written.
  `tests/test_playback.py` observer fixtures accept a default
  `Audio/Source` linked from a non-monitor port, and reject a monitor port,
  another node or a changed default source. Live, post-merge on p620 in a
  scratch window: a 2 s recording after a real confirm returns a WAV with
  non-silent PCM.
- O2: `tests/test_agent_indicator.py` checks the badge text and fill for
  `source: microphone` against playback. The dialog title and body per
  source are pinned the same way. Live: a screenshot during the
  post-merge recording shows the microphone badge.
- O3: in `tests/test_audio_consent.py`, revocation mid-capture
  (generation bump plus cancel) raises `not_owner` and no audio content is
  returned. A lost indicator raises `unavailable`. Deny discards the
  request file. The existing `audio_listen` tests keep passing unchanged.
- O4: a test arms `guard` and asserts that `playback._spawn` is never
  reached without an approved, visible request. A grep test asserts that
  `pw-record` is spawned only in `playback.capture`.
