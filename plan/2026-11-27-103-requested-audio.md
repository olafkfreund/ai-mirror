---
status: approved
issue: 103
spec: spec/2026-11-27-103-requested-audio.md
coders:
  1: "codex — bind visible capture state to the shared grant"
  2: "codex — implement bounded capture and verified sink selection"
  3: "codex — wire enablement, cancellation, and audio results through MCP"
  4: "agy — document setup and add isolated playback verification"
reviewers:
  - "agy (plan) — check consent, source binding, and cancellation"
  - "agy (diff) — independently verify the runtime boundaries"
---

# Plan for short desktop playback samples

Add one opt-in MCP tool, `audio_listen`, with required integer `seconds` from 1 through 5 and the active integer `generation`. The requesting MCP server must hold the grant. Capture starts after a distinct desktop-playback indicator is visible. Capture targets the current PipeWire output sink monitor and returns mono 16-bit PCM at 16 kHz in a WAV MCP audio result. Limit each request to 160,000 PCM bytes in memory. Source change, revoke, cancellation, timeout, and server exit stop capture and discard pending audio. Desktop playback can include other apps and calls. This delivery excludes microphone capture, transcription, speech output, and file recording.

Source locations refer to reviewed upstream `e012995`. Work on an implementation base containing #120's shared grant lifecycle and #114's request cancellation.

## Steps

1. **Own and display capture.** In `src/ai_mirror/control.py` at grant transitions and `require_agent` (lines 339 and 493), admit capture using #120's MCP holder and generation check. Store only request identity and lifecycle metadata under the control lock. Clear only the matching request. In `plugin/Overlay.qml` at the state watcher (line 41), show a persistent, distinct desktop-playback label. Use the packaged CLI invocation pattern in `plugin/AgentCommand.qml` (line 9) for an internal acknowledgement bound to the exact request and live overlay. Require visible indicator acknowledgement before capture, with a bounded wait. Recheck the indicator and grant during capture and before delivery. Preserve the always-mapped frame and unconditional stop. Test missing overlays, stale acknowledgement, hidden indicators, and cleanup.
2. **Capture only the resolved sink.** Add `src/ai_mirror/audio.py`. Resolve the current PipeWire default output to a live `Audio/Sink` with verifiable identity. Explicitly target its monitor with `pw-record` and disable fallback and reconnect. Verify the recorder links to the original sink monitor and recheck links and source during capture and before delivery. Refuse missing or ambiguous graph information. Read raw mono 16-bit PCM at 16 kHz through a private pipe with a monotonic deadline and a cap of 32,000 bytes per requested second. Assemble WAV in memory after a full sample. Stop, close, and reap the child on all exits, with a bounded kill fallback. Keep child output off MCP stdout. Verify source selection, short reads, timeout, oversized output, and sink changes with fixtures.
3. **Wire MCP and enablement.** In `src/ai_mirror/mcp.py` at registration, dispatch, and the stdio loop (lines 48, 266, and 345), validate before UI or PipeWire side effects and return MIME type `audio/wav`. Consume #114's request cancellation while keeping normal desktop actions serial. Use #120's revoke signal even when the capture pipe is silent. Check request, grant, indicator, source, and cancellation before sending audio. In `flake.nix` at wrapper and Home Manager options (lines 49 and 98), add opt-in enablement and matching PipeWire tools. Verify default discovery, opt-in, invalid input, cancellation, EOF, and stale generation with a stdio fixture.
4. **Verify and document.** Add `tests/test_audio.py` and an isolated playback check with a virtual sink and synthetic tone. Verify format, duration, size, indicator, and source. Separately revoke, cancel, remove the sink, and hide or close the overlay during capture. In each case assert child exit, state cleanup, and no audio result. Update `docs/usage.md` at MCP tools and control limits (lines 47 and 212). Document the scope of the playback mix. Verify at least one supported real MCP client before advertising audio support.

## Capture acceptance rules

- Use one human confirmation for each capture in the existing overlay. Show the exact duration and that it covers desktop playback. Keep a distinct recording label visible for the whole capture. Give the user 15 seconds to answer. An absent or inactive overlay, expiry, or a deny ends the request. Bind the answer to the unique capture request, the MCP holder, and the current generation. A reply for an earlier request cannot authorize a new one. The existing same-user shell trust boundary applies. The MCP tool cannot answer its own prompt.
- Bind the PipeWire target by object serial and verify that it still resolves to the same node ID and name with media class `Audio/Sink`. Set `stream.capture.sink`, `node.dont-fallback`, `node.dont-reconnect`, and `node.dont-move` on the recorder. Select by serial. Verify monitor-to-recorder links within two seconds and discard bytes read before link verification. Watch change events for that sink, recorder, and links during capture. Abort if their identity or topology changes or the graph observer loses synchronization. Check again before releasing data. The isolated test must show that a brief relink and a missing sink with a microphone present both fail without audio.
- After initial link verification, allow the requested seconds plus one second for a full sample. Silence is a valid full sample. A short or stalled stream is an error and returns no audio. Permit 250 ms for graceful child exit, then kill and reap within the remaining 750 ms cleanup budget. Any capture, confirmation, or cleanup wait must be monotonic and independent of clipboard or desktop queries.
- Verify #114 can receive cancellation and EOF while the active tool waits. Cancellation, expiry, source removal, and overlay loss must be noticed even without PCM arriving. Use a nonblocking read loop with timeout wakeups and leave queued desktop actions serialized. Test cancellation both during the confirmation wait and during a silent capture. Treat this dependency as unverified until the stdio fixture passes.

## Tests

Run `python3 -m unittest discover -s tests -v`, `nix flake check`, an opt-in module evaluation and the isolated playback check. Give the fixture separate desktop, D-Bus and PipeWire sockets. Use synthetic audio only and keep unit-test guards on production seams. Record the verified client's version and negotiated protocol.

## Rollback

Disable audio enablement and reconnect the affected MCP client. A code rollback removes the audio tool, indicator, recorder, and optional dependency. Keep the independent grant and MCP lifecycle changes. Samples are request-local and require no migration.

## References

[PipeWire recorder](https://docs.pipewire.org/page_man_pw-cat_1.html) · [PipeWire stream properties](https://docs.pipewire.org/page_man_pipewire-props_7.html)

## Deviations

The consent lifecycle lives in `audio.py` and the capture backend lives in
`playback.py`. The opt-in package adds a small read-only registry observer
linked against the pinned PipeWire library. Its core synchronization keeps
the initial snapshot, graph change notifications and delivery check ordered.

The pinned `pw-record` needs unbuffered stdout to distinguish PCM received
before source verification. It reports exit status 1 on raw sample-count
completion. Accept that exit only for the exact sample size, empty recorder
stderr and a freshly verified source. MCP 2024-11-05 omits the tool because
that revision has no audio content block.
