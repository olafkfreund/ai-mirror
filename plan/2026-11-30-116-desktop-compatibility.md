---
status: draft
issue: 116
spec: spec/2026-11-30-116-desktop-compatibility.md
coders:
  1: "codex — host the same consent UI in plain Hyprland"
  2: "codex — report protocol and session readiness in doctor"
  3: "agy — evaluate architecture and publish the tested matrix"
reviewers:
  - "agy (plan) — check the plan against the approved outcome and testable failure paths"
  - "agy (diff) — independently check implementation and regressions"
---

# Publish working Nixarchy and plain Hyprland support

Retain Nixarchy integration. Give plain Hyprland a standalone Quickshell host for the real consent UI and visible indicator plus a native Lua kill binding. Publish measured platform and protocol requirements. Evaluate aarch64 but claim runtime support only after a smoke test. Add bounded read-only capability diagnostics and document future portal backend prerequisites.

Source line references are from reviewed upstream `e012995`.

## Steps

1. **Host the same consent UI in plain Hyprland.** At plugin/Overlay.qml and AgentConfirmDialog.qml near imports and component setup, share the production consent and overlay logic through a small standalone Quickshell entry point. Factor Omarchy theme and widget imports at the host edge so no copied consent logic appears. Map one dialog, keep a visible control indicator, and keep the frame mapped. In flake.nix Home Manager config (lines 95–133), leave the Nixarchy plugin registration/kill binding working and provide a native Hyprland Lua kill script plus the standalone host entry only in the plain Hyprland branch. Verify both Home Manager configurations and use #117's fixture for consent and mid-batch revoke. Measure exactly when the standalone shell starts before documenting setup.
2. **Report protocol and session readiness in doctor.** In api.py doctor (line 145) and host.py resolve/ctl (lines 18–74), verify the selected Hyprland instance and its Wayland socket match. Use the Wayland registry through a read-only bounded probe for virtual keyboard, virtual pointer version and monitor/per-window capture support. Inspect the selected grim and stable-ID prerequisites. Check AT-SPI availability without enabling accessibility or instantiating input devices, and report Herdr as optional. Expose available, unavailable and unsupported per capability while preserving existing doctor JSON fields. Treat advertised protocols as probe evidence only. Test absent capabilities, stale environment, mismatched socket and timeouts.
3. **Evaluate architecture and publish the tested matrix.** In flake.nix outputs (lines 6–11 and 93–136), evaluate and attempt a native or cross aarch64 package build using the same pin. Factor system selection only if package and module outputs can use it correctly. Require a consent/input smoke on that architecture before marking it supported. Use README.md installation and docs/usage.md troubleshooting to record tested Hyprland/Quickshell versions, captures, helper expectations, setup/stop, and unverified rows. Describe GNOME/KDE ScreenCast/RemoteDesktop portal, consent and revocation prerequisites without implementing a second backend.

## Tests

Build the packages and evaluate each Home Manager integration. Run doctor fixture tests and #117's isolated grant, input and revoke in each supported session. Check aarch64 separately and publish test evidence.

## Rollback

Revert standalone shell packaging and diagnostics together. Restore the previous Nixarchy-only instructions if dropping plain Hyprland support.
