---
status: approved
issue: 120
spec: spec/2026-11-30-120-grant-lifecycle.md
coders:
  1: "codex — make authority and revocation atomic"
  2: "codex — expire grants and release both helper paths"
  3: "codex — apply the shared gate at the write seams"
  4: "agy — document the grant contract and verify the regression matrix"
reviewers:
  - "agy (plan) — check the plan against the approved outcome and testable failure paths"
  - "agy (diff) — independently check implementation and regressions"
---

# Make desktop consent and revocation reliable

The active grant belongs to the requesting MCP server's PID and process start identity, or to the explicit CLI owner. Owner, holder, generation and compositor instance must agree at side effects. Manual stop, expiry, dead holders and session loss publish revocation and release input before cleanup. Use the local runtime state and keep human stop unconditional. A legacy grant lacking a holder must be renewed. #113, #115 and #103 consume this gate.

Source line references are from reviewed upstream `e012995`.

## Steps

1. **Make authority and revocation atomic.** In src/ai_mirror/control.py around lines 76–93, 261–404 and 450–511, split the check of a locked state snapshot from the public read and mutation APIs. Make lock reentrancy thread-specific. Check the same snapshot inside any refresh or revocation transaction. Use one conditional revocation with expected holder, instance and generation for automatic paths. Human stop bypasses the match. Refuse a new agent request over a live grant or another client's pending request. An unanswered request still needs a human to confirm it. Write off and bump generation before signaling the recorded processes. Keep accessibility restoration and audit off the critical stop path. Serialize accessibility setup and restoration with a separate lock and a generation-tagged restoration record, with slow preflight outside the control lock. A confirmation must recheck the exact pending request before publication. Test a stop racing a refresh or confirm, a holder exiting after a later grant starts, and slow or failed cleanup.
   Verify with `python3 -m unittest tests.test_grant_ownership`.
   Trap. Never hold the state lock during compositor or AT-SPI I/O.
2. **Expire grants and release both helper paths.** In control.py near read_state and the registry (lines 281 and 521–556), add a monotonic deadline and a bounded per-grant watchdog that survives a one-shot CLI answer. Start it with the packaged Python entry point, bind it to the grant generation, check identity and idle deadline at bounded intervals, and let it exit on handoff. Handle startup failure as a failed grant. Register a CLI process only while it has a live input helper, using a separate process record that cannot claim an MCP holder identity. Install release handling before exposing either process record. Scope revocation signals to the prior grant and verify PID birth times. In cli.py around lines 150–190 and mcp.py around lines 339–371, unregister helpers reliably and conditionally release only the grant held by the exiting process. Test CLI and MCP holds at timeout, near-expiry refresh, hard client exit, and stale process records.
   Verify with `python3 -m unittest tests.test_grant_ownership tests.test_instance_resolve`.
   Trap. A watchdog must survive the short-lived confirmation CLI.
3. **Apply the shared gate at the write seams.** Wire control.run_batch (line 874) and api.py at window dispatch, spawn, clipboard write, and accessibility dispatch (lines 72–116 and 262–364) to the same decision just before delivery. In a11y.py near act (line 397), pass a recheck to each final AT-SPI mutation after target and interface resolution, including set-value and select. Check each input line after focus and target lookup, preserve partial-delivery reporting, and cancel the helper on every failure. Only allowed mutation admission refreshes inactivity. Use the shared non-refreshing holder predicate for events, comparison, and the Herdr reader where their existing policies agree. Keep public read behavior until #115. Add tests for a foreign MCP server, explicit CLI-owned grants, and revocation immediately before each seam.
   Verify with `python3 -m unittest tests.test_generation_required tests.test_verified_input tests.test_reporting_truth`.
   Trap. Input release must run even after partial delivery.
4. **Document the grant contract and verify the regression matrix.** Update the ownership model and errors in docs/usage.md, README.md and AGENTS.md. In tests/test_grant_ownership.py and tests/test_generation_required.py, assert rejection from the normal CLI and MCP routes and status agreement with expiry. Keep confirm outside MCP and the state audit CLI-only. Rerun the isolated #117 scenario when available.
   Verify with `nix flake check`.
   Trap. Keep confirmation and audit inaccessible through MCP.

## Implementation boundaries

- Use `HYPRLAND_INSTANCE_SIGNATURE` and the existing live-instance validation as the session key. A mismatched or dead session conditionally revokes in `read_state`, the watchdog and the final write gate. A legacy grant without a holder cannot authorize actions. Human stop still clears it. Test instance mismatch, legacy renewal, and contention over both pending and active grants.

- Use the shared `CLOCK_MONOTONIC` basis for the 600-second inactivity deadline. A watchdog starts with separate session and detached stdio and reports readiness over a private, bounded pipe. Keep the request pending until ready, then publish only if it still matches. On failed readiness, end the attempted grant and restore any provisional setup. The locked write guard also enforces expiry if the watchdog dies. Use an injectable clock in unit tests and a real subprocess fixture for CLI exit and watchdog startup failure.

- Step 1 defines the publish-before-signal order and Step 2 adds generation-tagged recipient records. Do not send an old revoke to an MCP process's later grant. Verify no-refresh behavior on events, screenshot comparison, and Herdr. Coordinate with #119 by checking authorization before revealing target/layout errors, refreshing only after a valid operation is admitted, and checking again just before delivery.

## Tests

The scoped signal registry covers helpers created by both stdio MCP and
one-shot CLI input. A caller in another compositor session cannot use a
live grant from this session. Reading status from a stale environment
leaves that live grant in place. The watchdog revokes when the recorded
compositor actually exits. The real-process fixture checks helper release
without exposing a display or an accessibility bus. Compositor acceptance
still depends on #117.

Run the Python suite, node --test tests/test_confirm_keys.mjs, and nix flake check. Run #117 in its isolated compositor before release. Test interleavings with controlled barriers and fake time. Check that a held key is released on idle and human stop and that input stops even if cleanup blocks.

## Rollback

Revert the change as a unit after stopping the current grant. Runtime grant and watchdog records expire with the session. Older readers can request a fresh grant.
