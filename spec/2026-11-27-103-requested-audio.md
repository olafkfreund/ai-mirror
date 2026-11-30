---
status: approved
issue: 103
intent: intent/2026-11-27-103-requested-audio.md
---

# Spec for short desktop playback samples

## Design

Add a single MCP tool for short samples of desktop playback. A request names a duration from one to five seconds and the current grant generation. The requesting MCP server must hold the grant. Present capture as a distinct visible state before sampling starts. The user can stop it with the existing control switch.

Read from the resolved output sink monitor through PipeWire. Select the sink explicitly and disable fallback and reconnect. A missing or changed sink ends capture. Only desktop playback is in scope for this first delivery. Capture records can contain unrelated apps or calls, so the usage docs and indicator must identify the source as desktop playback.

Capture mono 16-bit PCM at 16 kHz and return a WAV audio result. Cap sample data at 160,000 bytes and keep it in memory. An unavailable source, capture error, revoked grant, or changed generation returns an error without audio. Stop and reap the capture process on cancellation, revocation, timeout, and server exit. Recheck the grant immediately before sending the result. Keep the shared grant lifecycle as a dependency so the audio tool uses its revocation signal.

## Alternatives rejected

- Microphone capture needs a separate consent design.
- Transcription and speech output need separate client and privacy decisions.
- Recording into a file would put desktop audio on disk and introduce file cleanup.

## Risks

A playback mix can contain unrelated conversations. Fail closed if the indicator or sink identity cannot be established. Clients may vary in whether they make MCP audio content available to the model. Verify client support before advertising it.

## Verification

- Unit-test capture bounds, source selection, cleanup, and refusal when the grant changes. Assert that no audio reaches the MCP response on failure.
- Use an isolated PipeWire session with a synthetic completion tone. Verify sample format, duration, indicator lifecycle, and revocation during capture.
- Confirm delivery through at least one supported MCP client and document the result.

## Reference

[PipeWire capture utility](https://docs.pipewire.org/page_man_pw-cat_1.html) · [PipeWire target and fallback properties](https://docs.pipewire.org/page_man_pipewire-props_7.html)
