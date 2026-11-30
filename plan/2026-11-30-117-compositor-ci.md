---
status: approved
issue: 117
spec: spec/2026-11-30-117-compositor-ci.md
coders:
  1: "codex — construct the ephemeral compositor fixture"
  2: "codex — exercise the whole desktop control sequence"
  3: "agy — connect isolated acceptance to CI and document failures"
reviewers:
  - "agy (plan) — check the plan against the approved outcome and testable failure paths"
  - "agy (diff) — independently check implementation and regressions"
---

# Test consent and revocation in an isolated real compositor

Run the packaged ai-mirror helper and real QML consent and indicator components in a disposable x86_64 Linux Hyprland session. Use a synthetic fixture app and separate display, runtime and bus. Keep existing fast checks.

Source line references are from reviewed upstream `e012995`.

## Runner revision

The approved nested runner reached its stop condition. With Hyprland 0.56.2
and Weston 16 pinned by the flake, a private pixman Weston session rendered
its virtual output and Hyprland accepted the Lua config. The nested
compositor then failed three times at Aquamarine startup with
`Cannot open backend: no allocator available`. The shell had no usable DRM
device or DMA-BUF allocator. The isolated startup probe and diagnostics
record that result. No consent or input test reached the compositor.

Use a disposable x86_64 QEMU guest for the next attempt. Keep the existing
Linux Actions runner as the outer host and run the fixture in the guest.
Give the guest a virtual DRM adapter and a software-rendered graphics
stack. Disable external networking and host device passthrough. Use
differently scoped guest Wayland and D-Bus sockets and synthetic input
and application data. Boot the pinned guest, verify that its compositor
can allocate a frame and render one virtual screen, then run the
unchanged consent and revocation acceptance sequence. The
`compositor-check` command should retain an isolation preflight and emit
bounded guest logs on boot or startup failure.

Verify the guest startup and cleanup on the actual Actions runner before
adding it as a required job. Prefer acceleration where available, and
verify that a software-only path meets a measured job deadline before
claiming it as a fallback. If the guest also cannot initialize DRM and
render a frame, record the failure and leave the check experimental.

## Steps

1. **Construct the ephemeral compositor fixture.** In `flake.nix` and `tests/compositor/`, move the existing startup fixture into a disposable QEMU guest with guest-local runtime, config, data, and D-Bus. Use the pinned Hyprland, Quickshell and Mesa packages. Verify a virtual DRM adapter is visible in the guest and that the compositor both maps a screen and renders a capturable frame. Load the actual packaged overlay and dialog in the fixture shell. Use a small Qt or Wayland target with observable focus and key events. Bound startup probes and verify their isolation before enabling test input.
   Verify with `nix run .#compositor-check -- --check-isolation`.
   Trap. Default unit tests must stay unable to reach the desktop.
2. **Exercise the whole desktop control sequence.** In tests/compositor/, drive only the named fixture seat. Interact with the rendered QML dialog using the fixture's test input device, not control-confirm CLI. Deny one request, confirm another, verify visible control state, focus the fixture, deliver a held key and text using packaged ai-mirror, then revoke through the actual kill binding during a bounded batch. Assert key-up, partial result, rejected later input, and cleanup of helper and overlay. Expose only the reusable layout and shell hooks described below.
   Verify with `nix run .#compositor-check`.
   Trap. Use fixture-only test input, never a production CLI confirmation.
3. **Connect isolated acceptance to CI and document failures.** In flake.nix near checks (line 136) expose the fixture runner separately. Add a separate job in .github/workflows/check.yml alongside the current nix flake check job. Close and reap test subprocesses and collect synthetic logs and screenshots only on failure. Use no host display or D-Bus environment credentials. In AGENTS.md Develop and docs/usage.md distinguish this CI job from tests/smoke.py against a user's live desktop. Confirm the job on the existing Linux runner. If that runner cannot supply the intended virtual output or software rendering, report the failure and revise the runner design.
   Verify with `nix flake check`.
   Trap. The CI workflow must not upload host data.

## Implementation boundaries

- Include `flake.nix` in Step 1 for the pinned guest and shell. Use a small fixture shell that provides only the Omarchy theme and UI interfaces needed by the actual packaged dialog and indicator. Hyprland Lua is the deliberate 0.56+ format. Validate that the pinned binary accepts the config and has usable virtual DRM before any fixture input.

- Expose `nix run .#compositor-check` and an isolation-only mode. The first version tests its own grant, input and revoke scenario and offers documented hooks for a layout file and shell entry. #116, #119 and #120 own the extra cases and consume those hooks after the runner lands. The base fixture does not wait for those issues.

- Add a negative launch test for inherited host display or bus variables and an invalid runtime directory. Require refusal before input and verify no listener or process survives either failure. If GitHub Actions cannot run the pinned compositor safely, stop at the failing fixture and revise the plan before selecting another runner.

## Tests

Run nix flake check, then run the new isolated check three times on the pinned runner. Trigger a controlled failure and verify useful startup logs, fixture-only output and cleanup.

## Rollback

Remove the new check and isolated fixtures together. The fast check job remains the baseline.

## Deviations

The guest uses a VirtIO DRM adapter to allocate buffers, then maps a named
Hyprland headless output for the fixture. The runner requires KVM and checks
read/write access before starting the guest. Forced software emulation rendered
a frame but timed out waiting for the confirmation layer. The separate CI job is still manual. GitHub Actions run 46385981598
verified startup, consent and revocation, and QEMU cleanup in 32.36 seconds. The guest MCP client
uses the standard legacy handshake, and verifies both cancellation and
stale-generation partial responses from the physical stop binding.
