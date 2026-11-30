---
status: draft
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

## Steps

1. **Construct the ephemeral compositor fixture.** Add tests/compositor/ with a Hyprland Lua fixture, a small Qt or Wayland fixture with focus and key-event logging, and a runner with private XDG runtime, config, data and session bus. Use software-rendered virtual output and pin Hyprland/Quickshell through this flake. Load the real packaged overlay and confirmation dialog. Prefer loading the pinned Nixarchy QML imports. If the full shell is unavailable, provide a small fixture host supplying its theme and widget interface without replacing consent code. Refuse to run without successful isolation checks. Verify mapped output and readiness with bounded queries, not fixed sleeps.
2. **Exercise the whole desktop control sequence.** In tests/compositor/, drive only the named fixture seat. Interact with the rendered QML dialog using the fixture's test input device, not control-confirm CLI. Deny one request, confirm another, verify visible control state, focus the fixture, deliver a held key and text using packaged ai-mirror, then revoke through the actual kill binding during a bounded batch. Assert key-up, partial result, rejected later input, and cleanup of helper and overlay. Expose reusable layout configuration to #119 and run the scenario for #120. If plain Hyprland support lands, point a second run at #116's standalone shell entry point.
3. **Connect isolated acceptance to CI and document failures.** In flake.nix near checks (line 136) expose the fixture runner separately. Add a separate job in .github/workflows/check.yml alongside the current nix flake check job. Close and reap test subprocesses and collect synthetic logs and screenshots only on failure. Use no host display or D-Bus environment credentials. In AGENTS.md Develop and docs/usage.md distinguish this CI job from tests/smoke.py against a user's live desktop. Confirm the job on the existing Linux runner. If that runner cannot supply the intended virtual output or software rendering, report the failure and prove a disposable VM path before changing the CI support claim.

## Tests

Run nix flake check, then run the new isolated check three times on the pinned runner. Trigger a controlled failure and verify useful startup logs, fixture-only output and cleanup.

## Rollback

Remove the new check and isolated fixtures together. The fast check job remains the baseline.
