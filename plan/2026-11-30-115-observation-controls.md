---
status: approved
issue: 115
spec: spec/2026-11-30-115-observation-controls.md
coders:
  1: "codex — persist and expose a human-owned policy"
  2: "codex — check every MCP content route before and after observation"
  3: "codex — keep action results usable without desktop readback"
reviewers:
  - "agy (plan) — check the plan against the approved outcome and testable failure paths"
  - "agy (diff) — independently check implementation and regressions"
---

# Unify watching visibility and human observation controls

Support normal, grant-only and paused observation. Normal preserves existing defaults. Grant-only requires a current grant from this MCP holder. Paused allows tool discovery, minimal status and control while withholding desktop content, including embedded data on action results. Check admission and delivery. Keep input separate from observation and preserve the existing restrictions on sensitive and grant-scoped readers. Requires #120.

Source line references are from reviewed upstream `e012995`.

## Steps

1. **Persist and expose a human-owned policy.** At control.py runtime state helpers (lines 55–93), store the observation mode separately with an incrementing policy revision. Default missing state to normal and parse invalid stored policy conservatively. In cli.py build_parser and main (lines 62 and 150) and api.py run (line 188), add a local-only read/set command with validated modes. In plugin/Widget.qml (from line 18) and AgentCommand.qml (line 9), expose the current policy and a pause or resume action accessible without interfering with stop. Do not advertise a write tool in MCP. Verify upgrade behavior, visible toggle state and the ability to stop while paused.
   Verify with `python3 -m unittest tests.test_observation_policy`.
   Trap. Human-only API commands also need a direct MCP dispatch refusal.
2. **Check every MCP content route before and after observation.** In mcp.py observe, compare_capture and call_tool (lines 126, 175 and 266), define one observation check used before work and immediately before sharing results. Carry the policy revision so a pause/resume during a pending read cannot expose that read. Use #120's non-refreshing holder/generation check for grant-only. Ordinary unpaused screenshots must go through the same watching hook as OCR and other applicable reads. Apply policy to no-image captures and files, event and window metadata, index, shell state, accessibility, clipboard, exact readers, attached captures and wrapped desktop failures. Keep comparison/frame entries private until allowed and discard provisional results on denial. A paused MCP client must have no desktop-derived path through action readback. Preserve stricter Herdr, comparison and privacy checks.
   Verify with `python3 -m unittest tests.test_observation_policy tests.test_window_capture`.
   Trap. Check the policy at delivery even when the result is an error.
3. **Keep action results usable without desktop readback.** At api.py status and action branches (lines 194 and 322–365), and mcp.py result assembly (line 266), make minimal status available without querying desktop assets when required. For actions whose readback is denied, retain safe fields such as acknowledgement and partial counts and emit a separate observation error. Use an explicit safe-field allowlist for success and error results under restriction, including wait predicates and action event attachments. Keep caller-required controls and tool discovery working. Add tests across all policy modes for action completion without replay, policy changes mid-read and content-free failures. Update README.md and docs/usage.md with default, coverage and same-user shell scope.
   Verify with `python3 -m unittest tests.test_observation_policy tests.test_reporting_truth`.
   Trap. Preserve action completion status so callers do not repeat it.

## Implementation boundaries

- Atomically replace observation policy under the control lock and use a fresh revision for each write. Missing state upgrades to normal. Invalid or unreadable stored policy maps to paused and cannot authorize a result. Persist the prior mode when pausing and resume to that mode. A grant-only request without a valid holder uses the same content-denial path as paused. Unauthorized MCP policy-set calls are refused in dispatch and cannot reach the human-only CLI handler.

- Restricted policy denies desktop-reading `wait` predicates at admission. Basic status keeps only `owner`, `generation`, `observation_mode` and request lifecycle state with no desktop details. Safe action fields are operation and acknowledgement flags, input delivery and partial counts, caller-supplied target identifiers where needed, and a sanitized error code/observation-error indicator. Omit titles, events, geometry, focus, app metadata, and exception messages containing desktop content. Recheck policy before publishing files or storing frame metadata, with no retained path on denial.

- Test missing, corrupt and changing policy state, pause and resume from grant-only, direct MCP setting attempts, wait admission and stale, foreign, or absent grants. #117 is needed for the documented UI verification but not for the headless implementation and tests.

## Tests

Run the Python suite, node --test tests/test_confirm_keys.mjs and nix flake check. Exercise the local toggle in #117 and test every content-bearing route over MCP with synthetic secrets confined to fixtures.

## Rollback

Reset the local policy to normal if rolling back. Revert API/UI behavior together while keeping #120's authorization behavior.

## Deviations

Apply observation policy to event collection and action readback in `events.py` and `a11y.py` so a pause cannot expose data collected for the next MCP result. The bar uses its existing right-click interaction for pause or resume, leaving left-click stop available. Grant-only tests in the standalone feature worktree inject #120's holder predicate. The integrated branch uses the real predicate.
