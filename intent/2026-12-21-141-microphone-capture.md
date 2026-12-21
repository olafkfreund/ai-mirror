---
status: approved
issue: 141
author: olafkfreund
---

# Intent: requested microphone capture

Follow-up to #103.

## Problem

`audio_listen` (#103) gives an agent up to 5 s of desktop playback from the
sink monitor, with its own consent (`audio.consent`) and indicator. It
cannot hear the microphone. So an agent cannot take a spoken instruction,
check that a call's audio works, or hear what the owner says while it
works.

The microphone records the room, not only the desktop: other people, phone
calls, things never meant for the computer. The desktop control grant
does not imply consent to that, which is why #103 left it out.

## Proposed outcome

- **O1.** An agent holding control can ask for a bounded microphone
  recording (a hard cap of a few seconds) and receive the audio only after
  the human allows that specific request.
- **O2.** While the microphone is recording, a microphone-specific
  indicator is visible, distinct from the desktop-audio one.
- **O3.** Revoking control or denying the request stops capture at once and
  no captured audio reaches the agent.
- **O4.** Without a request, nothing reads the microphone: no background or
  ring-buffered capture.

## Affected users and systems

`src/ai_mirror/audio.py`, `mcp.py`, `api.py`, the overlay QML; PipeWire
source on the host; anyone in the room.

## Constraints

- Consent per request, not per grant; denial is the default on timeout.
- Not available over unattended SSH unless the owner decides otherwise.
- Tests cannot reach the desktop (`guard`); recording must sit behind a
  guarded seam.
- No new dependency beyond what the flake already ships.

## Decisions

Settled by the owner on 2026-12-21:

- A whisper.cpp transcript is out of scope; a later issue.
- The microphone is never available to unattended SSH sessions.
- Capture uses the default PipeWire source.
