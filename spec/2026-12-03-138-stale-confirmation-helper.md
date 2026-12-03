---
status: approved
issue: 138
intent: intent/2026-12-03-138-stale-confirmation-helper.md
---

# Detecting stale desktop confirmation helpers

## Design

Expose a read-only Quickshell IPC function on the shared overlay. It reports the executable configured on the exact `AgentCommand` instance that answers the consent dialog. Use the same property to assemble the actual confirmation command. Both the Omarchy plugin and standalone overlay use this component. The IPC function returns data only and takes no arguments.

Add a `confirmation_helper` entry to `ai-mirror doctor`. Use the resolved Wayland display and the existing bounded Quickshell instance lookup. Query the fixed, read-only IPC target and compare the reported executable with the launcher belonging to the running diagnostic build. Distinguish three outcomes:

- `matching` means the live helper and diagnostic build resolve to the same executable. A matching executable does not verify that a live approval has succeeded.
- `mismatch` means the two executable paths resolve to different builds. Report both, with recovery guidance. Different builds may still be compatible with each other.
- `unverified` means the diagnostic could not get or compare a valid response. Include a reason for missing, ambiguous, timed-out, or pre-diagnostic overlays. An older overlay that lacks the IPC function cannot attest to its helper version. Give actionable guidance when a stale overlay is plausible.

For stale Omarchy code, advise a full Omarchy shell restart, then rerun the check and reconnect outdated MCP clients. For a standalone overlay, advise refreshing the running standalone instance. Keep the current `doctor` keys and exit behavior so existing readiness callers continue to work. Diagnostics send no input and change no grant state.

## Alternatives rejected

The installed plugin path, manifest, and shell process start time cannot identify which command the running QML instance will launch. A temporary consent request would change desktop state and require the owner to respond. Accepting the legacy grant would weaken the existing lifecycle checks.

## Risks

Old overlays and ambiguous Quickshell instances will produce an unverified result. A different build can share the same grant format. The report describes the observed build relationship and leaves compatibility enforcement to the existing grant check. A loaded entry point can also outlive a nested QML change, so the reported path must come from the dialog command itself.

## Verification

- Test matching, mixed, malformed, missing, ambiguous and timeout responses. Check that the probe uses the resolved Wayland session, a fixed IPC call with no arguments, and no capture, input or grant operation.
- Extend the isolated compositor check with an older or deliberately stale confirmation helper and a fresh diagnostic build. Verify that the mismatch is visible before the test request, the incompatible grant cannot authorize input, and a refreshed matching overlay supports normal approval and release. Cover the pre-diagnostic response separately if the mixed fixture advertises the new IPC function.
- Check the report on p620 after packaging. Verify its result against the live overlay and running version. Any live approval remains an owner-approved follow-up.
