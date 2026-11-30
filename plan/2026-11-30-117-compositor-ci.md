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

## Steps

1. **Construct the ephemeral compositor fixture.** Add tests/compositor/ with a Hyprland Lua fixture, a small Qt or Wayland fixture with focus and key-event logging, and a runner with private XDG runtime, config, data and session bus. Use software-rendered virtual output and pin Hyprland/Quickshell through this flake. Load the real packaged overlay and confirmation dialog. Use the fixture shell described below without replacing consent code. Refuse to run without successful isolation checks. Verify mapped output and readiness with bounded queries, not fixed sleeps.
   Verify with `nix run .#compositor-check -- --check-isolation`.
   Trap. Default unit tests must stay unable to reach the desktop.
2. **Exercise the whole desktop control sequence.** In tests/compositor/, drive only the named fixture seat. Interact with the rendered QML dialog using the fixture's test input device, not control-confirm CLI. Deny one request, confirm another, verify visible control state, focus the fixture, deliver a held key and text using packaged ai-mirror, then revoke through the actual kill binding during a bounded batch. Assert key-up, partial result, rejected later input, and cleanup of helper and overlay. Expose only the reusable layout and shell hooks described below.
   Verify with `nix run .#compositor-check`.
   Trap. Use fixture-only test input, never a production CLI confirmation.
3. **Connect isolated acceptance to CI and document failures.** In flake.nix near checks (line 136) expose the fixture runner separately. Add a separate job in .github/workflows/check.yml alongside the current nix flake check job. Close and reap test subprocesses and collect synthetic logs and screenshots only on failure. Use no host display or D-Bus environment credentials. In AGENTS.md Develop and docs/usage.md distinguish this CI job from tests/smoke.py against a user's live desktop. Confirm the job on the existing Linux runner. If that runner cannot supply the intended virtual output or software rendering, report the failure and revise the runner design.
   Verify with `nix flake check`.
   Trap. The CI workflow must not upload host data.

## Implementation boundaries

- Include `flake.nix` in Step 1 for the pinned compositor and shell. Start with a small fixture shell that provides only the Omarchy theme and UI interfaces required by the actual packaged dialog and indicator. Exercise the real production components. Hyprland Lua is the deliberate 0.56+ format documented in the reviewed checkout. Validate the pinned binary accepts the fixture config before any input.

- Expose `nix run .#compositor-check` and an isolation-only mode. The first version tests its own grant, input and revoke scenario and offers documented hooks for a layout file and shell entry. #116, #119 and #120 own the extra cases and consume those hooks after the runner lands. The base fixture does not wait for those issues.

- Add a negative launch test for inherited host display or bus variables and an invalid runtime directory. Require refusal before input and verify no listener or process survives either failure. If GitHub Actions cannot run the pinned compositor safely, stop at the failing fixture and revise the plan before selecting another runner.

## Tests

Run nix flake check, then run the new isolated check three times on the pinned runner. Trigger a controlled failure and verify useful startup logs, fixture-only output and cleanup.

## Rollback

Remove the new check and isolated fixtures together. The fast check job remains the baseline.
