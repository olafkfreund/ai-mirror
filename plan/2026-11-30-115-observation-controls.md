---
status: draft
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
2. **Check every MCP content route before and after observation.** In mcp.py observe, compare_capture and call_tool (lines 126, 175 and 266), define one observation check used before work and immediately before sharing results. Carry the policy revision so a pause/resume during a pending read cannot expose that read. Use #120's non-refreshing holder/generation check for grant-only. Ordinary unpaused screenshots must go through the same watching hook as OCR and other applicable reads. Apply policy to no-image captures and files, event and window metadata, index, shell state, accessibility, clipboard, exact readers, attached captures and wrapped desktop failures. Keep comparison/frame entries private until allowed and discard provisional results on denial. A paused MCP client must have no desktop-derived path through action readback. Preserve stricter Herdr, comparison and privacy checks.
3. **Keep action results usable without desktop readback.** At api.py status and action branches (lines 194 and 322–365), and mcp.py result assembly (line 266), make minimal status available without querying desktop assets when required. For actions whose readback is denied, retain safe fields such as acknowledgement and partial counts and emit a separate observation error. Use an explicit safe-field allowlist for success and error results under restriction, including wait predicates and action event attachments. Keep caller-required controls and tool discovery working. Add tests across all policy modes for action completion without replay, policy changes mid-read and content-free failures. Update README.md and docs/usage.md with default, coverage and same-user shell scope.

## Tests

Run the Python suite, node --test tests/test_confirm_keys.mjs and nix flake check. Exercise the local toggle in #117 and test every content-bearing route over MCP with synthetic secrets confined to fixtures.

## Rollback

Reset the local policy to normal if rolling back. Revert API/UI behavior together while keeping #120's authorization behavior.
