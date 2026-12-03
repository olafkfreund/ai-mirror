---
status: approved
issue: 138
spec: spec/2026-12-03-138-stale-confirmation-helper.md
coders:
  1: "codex — keep the runtime probe bound to the dialog command and resolved desktop"
  2: "codex — work within the existing isolated compositor harness"
tiers:
  1: "standard — bounded read-only IPC and focused regression checks"
  2: "heavy — verify revocation and recovery across real Wayland processes"
reviewers:
  - "agy (plan) — check the live evidence, failure semantics, and guest fixture feasibility"
  - "claude (diff) — review probe behavior and guest isolation independently of implementation"
files:
  - plan/2026-12-03-138-stale-confirmation-helper.md
  - plugin/AgentCommand.qml
  - plugin/AgentOverlay.qml
  - src/ai_mirror/shell.py
  - src/ai_mirror/api.py
  - tests/test_confirm_wiring.py
  - tests/test_confirmation_doctor.py
  - tests/test_doctor_capabilities.py
  - tests/test_instance_resolve.py
  - tests/test_reporting_truth.py
  - tests/compositor/guest.nix
  - tests/compositor/driver.py
  - tests/compositor/scenario.py
  - docs/usage.md
dependencies: []
---

# Plan for detecting stale desktop confirmation helpers

The p620 dialog ran a 3.1.0 helper while the shell plugin on disk and MCP client were 4.0.0. A full shell restart restored manual approvals. Diagnostics must report what the live overlay would launch, keep the existing doctor output and exit behavior, and leave the grant lifecycle untouched.

## Steps

1. At `plugin/AgentCommand.qml:9` expose the substituted executable as a read-only property and reuse it in the command argv. At `plugin/AgentOverlay.qml:39`, add a read-only, no-argument Quickshell IPC method that returns that property from `dialogCommand`, shared by standalone and Omarchy. In `src/ai_mirror/shell.py:32`, reuse the single-process display selection and bounded literal IPC call without changing existing shell-state output. In `src/ai_mirror/api.py:400`, pass the display from the resolved Hyprland session to the probe and add an additive `confirmation_helper` result. Resolve the diagnostic launcher as `Path(__file__).resolve().parents[2] / "bin" / "ai-mirror"` from `api.py`, which works for the Nix wrapper layout and the checkout. Compare canonical, absolute executable paths and report missing launchers as unverified. Neither `sys.argv[0]` (the package uses `python -m ai_mirror`) nor a PATH lookup identifies the diagnostic build reliably. Report `matching` or `mismatch` with the compared paths, or `unverified` with the reason if the selected display or valid IPC evidence is unavailable. A mismatch describes different builds and never asserts their protocol is incompatible. Old overlays that do not expose the method are unverified with guidance to reload the relevant overlay process. The probe does not initiate control, capture, input, or shell reload. Verify with `PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_confirmation_doctor.py' -v` and the existing confirmation wiring tests. Cover exact, different and symlinked paths, malformed/relative responses, stale inherited display, missing or ambiguous shell, missing method and timeout, and unchanged doctor exit semantics. Assert the new IPC call is fixed, uses no arguments, and cannot be reached through the shell-state read list. Stub the new probe in the existing doctor tests in `tests/test_doctor_capabilities.py`, `tests/test_instance_resolve.py`, and `tests/test_reporting_truth.py` so those tests retain their scope and never contact a live Quickshell process.
2. At `tests/compositor/guest.nix:19` build a guest-only copy of the packaged plugin with a distinct fixture confirmation executable. The test double reproduces the 3.1.0 grant shape for the fixture's pending request, omitting the numeric idle deadline. Keep it outside every production package and require the guest fixture runtime and matching request ID. At `tests/compositor/driver.py:106`, run the mixed-build phase before launching the Quickshell test window, so the fixture overlay is the only Quickshell process on the selected display. Start the stale overlay, use the existing synthetic keyboard to answer one request, terminate the stale fixture shell, and start the normal packaged overlay. Verify the matching report before starting the second Quickshell process. At `tests/compositor/scenario.py:136`, use a fresh MCP holder to verify the diagnostic reports `mismatch` before requesting, the legacy publication is revoked with the existing audit reason, and a write from that same MCP holder is refused. Use a valid clipboard write with the attempted grant generation as the guarded mutation, so the refusal is independent of a fixture window or a frame. Assert the replacement reports `matching` and run the normal grant/release and SSH policy checks. Preserve the standalone fixture path, no host desktop credentials, no guest NIC, and no access to user accounts. Document statuses and recovery in `docs/usage.md:426` (full Omarchy shell restart or standalone process refresh, then reconnect an outdated MCP client). Verify with the existing isolated `compositor-check` and `nix flake check -L`. Record the mixed-fixture test failing against the pre-change behavior and passing after the change.

## Post-merge

1. Once the package is available on p620, check `ai-mirror doctor` against the live overlay and compare its helper path with the active CLI. Arrange a separate owner-approved manual approval only if live grant verification is needed. The issue does not change fleet rollout policy.

## Tests

Run `PYTHONPATH=src python3 -m unittest discover -s tests -v` and `nix flake check -L`. Run `nix run .#compositor-check -- --preflight` followed by the full check with host display and D-Bus credentials stripped as documented in `docs/usage.md`. Confirm legacy rejection, matching approval and release, and intact unattended checks. Distinguish no evidence from a confirmed mismatch.

## Rollback

Revert the diagnostic and fixture changes. Existing grant validation, stop, and rollout recovery remain the same.

## Deviations

None yet.

## Evidence

- 1: `PYTHONPATH=src python3 -m unittest discover -s tests -p test_confirmation_doctor.py` → 11 passed.
- 1: `nix build --no-link .#ai-mirror .#plugin` → both packages built.
- 2: `nix run .#compositor-check -- --preflight` → isolation preflight passed.
- 2 red: `nix run "path:$fixture_copy#compositor-check"` → exit 1 at the guest's expected `mismatch` assertion. The copy contained the new fixture and the pre-feature `src/ai_mirror/api.py` from `074407f`, so the report lacked `confirmation_helper`.
- 2: `nix run .#compositor-check` → mismatch detected, clipboard write refused, legacy revocation audited, matching replacement approved and released. Unattended and held-key checks passed.
- 2: `nix run .#compositor-check -- --shell Standalone.qml` → same mismatch, revocation, recovery, and unattended checks passed.
- 2: `nix run .#compositor-check -- --check-isolation` → packaged overlay mapped with no test keystrokes.
- 2: `nix flake check -L` → all x86_64 checks passed, including 639 Python tests and the Chromium VM scenario.

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 [blocker] Two fixture Quickshell processes make display selection ambiguous => fixed (step 2 runs both version probes before the fixture target starts)
- agy-plan r1 F2 [blocker] Existing doctor tests must stub the new probe and be listed as permitted files => fixed (step 1 and files list name the three affected suites)
- agy-plan r1 F3 Launcher identity must work for the Nix Python module wrapper and checkout => fixed (step 1 derives the launcher from the module location and handles a missing executable)

- claude-diff r1: 4 findings
- claude-diff r1 F1 [blocker] The reviewed plan had no step 2 results yet => fixed (step 2 evidence records the requested red and green runs and the flake check)
- claude-diff r1 F2 A watchdog could revoke the legacy state before the scenario observes it => rejected: only the normal answer path starts the watchdog, and the isolated test double publishes the legacy state directly without starting one. The write itself triggers revocation.
- claude-diff r1 F3 The helper comment overstates equivalence to the v3.1.0 tag => fixed (the comment names the missing deadline observed on p620, whose installed helper did include the instance field)
- claude-diff r1 F4 The new probe changed how shell-state parsed failed or incomplete listings => fixed (strict listing checks apply only to the diagnostic; the preexisting shell-state path keeps its original parsing)
