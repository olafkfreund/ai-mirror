---
status: approved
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
   Verify with `python3 -m unittest tests.test_launch_window`.
   Trap. The Nix store can provide valid desktop entries through symlinks.
2. **Report only attributable window identities.** In api.py _launch (line 105) and host.py windows (line 135), distinguish command acceptance from window verification. For direct CLI processes, record the launched PID and birth identity and return a new window only if that process is still the owner. Desktop activation through gio only yields a launcher PID, so return an explicit unverified window result unless a trusted compositor launch identity is available. Do not use title, StartupWMClass or a lone new window as proof. After activation was sent, preserve the no-repeat result through scan timeout and observation failure. Test unrelated windows, PID reuse, no window, process reuse and observation failure.
   Verify with `python3 -m unittest tests.test_launch_window tests.test_reporting_truth`.
   Trap. A launcher process ID is not application window ownership.
3. **Migrate the MCP tool and verify existing caller paths.** Update mcp.py TOOLS and validate near lines 75 and 242 to accept desktop_id, generation and timeout, with a specific migration error for argv. Check docs/usage.md, README.md and index gotchas and remove MCP examples that pass programs or flags. Update tests/test_launch_window.py to cover MCP desktop ID, CLI legacy behavior, and the legacy MCP argv migration error. Run a synthetic activation against the isolated desktop fixture; verify a D-Bus single-instance app receives activation without a speculative window identity.
   Verify with `nix flake check`.
   Trap. Changes to public MCP parameters require updated examples.

## Implementation boundaries

- Package the pinned GLib launcher alongside its API consumer in Step 1 so wrapped builds work at that checkpoint. Accept ASCII desktop IDs ending in `.desktop` with a bounded basename made of letters, digits, dot, underscore and hyphen. Reject `..` and path separators. Apply XDG desktop-ID subdirectory mapping, stop on a hidden override, and reject malformed entries, `NoDisplay`, visibility restrictions for the configured desktop, or a failed `TryExec`. Nix store symlinks from trusted XDG directories are valid inputs.

- Bind `timeout` to a total deadline for launcher wait and optional window observation. Return `ok: true, verified: false` when activation was sent and no window can be attributed. If the launcher was started but its result is unclear, report `activation: uncertain` and no-repeat guidance instead of retrying. Definitive refusal before activation returns an explicit error. Never infer descendant ownership just from a PID tree. Test immediate pre-spawn revocation, argv migration, non-Application entries, command failure, timeout, and child stream isolation.

## Tests

The packaged MCP path was verified against an already-running synthetic
Gio.Application on a private D-Bus session. It reported activation sent
and no attributed window. A nonzero exit after gio starts remains uncertain,
since a D-Bus acknowledgement can fail after the app acts. Direct CLI window
attribution is limited to a verified native Wayland client PID. A full
compositor run remains pending #117.

Run the Python test suite and nix flake check. Test a synthetic installed desktop entry from a temp XDG profile and prove that unrelated window activity yields no attributed window.

## Rollback

Revert the MCP launch contract and its docs together. Desktop files are read, so no migration is required.
