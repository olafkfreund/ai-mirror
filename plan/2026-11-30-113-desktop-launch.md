---
status: draft
issue: 113
spec: spec/2026-11-30-113-desktop-launch.md
coders:
  1: "codex — separate app activation from CLI process execution"
  2: "codex — report only attributable window identities"
  3: "agy — migrate the MCP tool and verify existing caller paths"
reviewers:
  - "agy (plan) — check the plan against the approved outcome and testable failure paths"
  - "agy (diff) — independently check implementation and regressions"
---

# Scope MCP launches to installed desktop applications

Use installed XDG desktop-entry IDs for MCP app activation. Keep direct argv for the human CLI. Apply #120 immediately before activation and return a specific window only with trusted process-to-window evidence. Distinguish observed uncertainty from activation failure so clients do not blindly repeat launches.

Source line references are from reviewed upstream `e012995`.

## Steps

1. **Separate app activation from CLI process execution.** At api.py _spawn, _launch and run (lines 98–139 and 357–364), resolve an MCP desktop ID from XDG application directories by standard precedence, honoring a higher-priority Hidden entry and refusing non-Application entries. Accept IDs, never paths or caller-provided arguments, desktop actions, or URLs. Use the packaged GLib gio launcher with the resolved file and no file arguments. Keep cli.py launch argv parsing at lines 150–157 and the existing argv subprocess behavior. At the final side effect, use the shared holder/generation check from #120. Keep stdout and stderr private and the real subprocess seam guarded. Test duplicates, hidden entries, malformed IDs and legacy CLI argv.
2. **Report only attributable window identities.** In api.py _launch (line 105) and host.py windows (line 135), distinguish command acceptance from window verification. For direct CLI processes, record the launched PID and birth identity and return a new window only if that process is still the owner. Desktop activation through gio only yields a launcher PID, so return an explicit unverified window result unless a trusted compositor launch identity is available. Do not use title, StartupWMClass or a lone new window as proof. After activation was sent, preserve the no-repeat result through scan timeout and observation failure. Test unrelated windows, PID reuse, no window, process reuse and observation failure.
3. **Migrate the MCP tool and verify existing caller paths.** Update mcp.py TOOLS and validate near lines 75 and 242 to accept desktop_id, generation and timeout, with a specific migration error for argv. Check docs/usage.md, README.md and index gotchas and remove MCP examples that pass programs or flags. Update tests/test_launch_window.py to cover MCP desktop ID, CLI legacy behavior, and the old MCP response. In flake.nix around the wrapper PATH at line 54, ensure gio resolves from the pinned GLib output. Run a synthetic activation against the isolated desktop fixture; verify a D-Bus single-instance app receives activation without a speculative window identity.

## Tests

Run the Python test suite and nix flake check. Test a synthetic installed desktop entry from a temp XDG profile and prove that unrelated window activity yields no attributed window.

## Rollback

Revert the MCP launch contract and its docs together. Desktop files are read, so no migration is required.
