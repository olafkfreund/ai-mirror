---
status: draft
issue: 136
spec: spec/2026-12-01-136-unattended-remote-control.md
coders:
  1: "codex — implement and test the shared state transition and revocation race"
  2: "codex — connect the dedicated launcher, CLI, MCP instructions, and indicator"
  3: "codex — exercise the packaged path in the isolated guest and document it"
reviewers:
  - "claude (plan) — check the authorization boundary, arming races, and test feasibility"
  - "claude (diff) — check the implementation independently against the plan"
files:
  - plan/2026-12-01-136-unattended-remote-control.md
  - src/ai_mirror/control.py
  - src/ai_mirror/api.py
  - src/ai_mirror/cli.py
  - src/ai_mirror/mcp.py
  - src/ai_mirror/host.py
  - flake.nix
  - plugin/AgentOverlay.qml
  - plugin/Widget.qml
  - tests/test_grant_ownership.py
  - tests/test_audit_answerer.py
  - tests/test_mcp_stdio.py
  - tests/test_confirm_wiring.py
  - tests/compositor/guest.nix
  - tests/compositor/driver.py
  - tests/compositor/scenario.py
  - docs/usage.md
  - README.md
  - AGENTS.md
dependencies: []
---

# Plan for unattended remote desktop control

A target host can opt in to a dedicated SSH launcher for ai-mirror. The owner arms the current live Hyprland session once. An explicit `control agent` from that launcher uses the existing grant checks and watchdog without a confirmation dialog. Ordinary connections keep manual approval. An owner stop ends control and disarms unattended requests across reconnects. Replacing the Hyprland session requires fresh arming.

## Steps

1. **Share grant finalization and make owner stop disarm.** In `control.py:240` and `control.py:381`, keep the armed Hyprland signature in the existing runtime state, under the existing control lock. A missing or unreadable state file, missing arming, disabled policy, or a mismatched or dead instance must refuse unattended admission. Preserve matching arming across ordinary state transitions, including agent release, disconnect, and idle expiry. In the existing owner-stop branch at `control.py:447`, remove arming in the same atomic write that revokes the grant, even if already off. Preserve generation bumps, signal order, and held-input cleanup. Reserve the pending slot with internal authorization metadata tied to the requesting registered MCP server and exact instance. In `control.py:530`, share finalization. Manual CLI and dialog answers must refuse policy reservations. Policy finalization must recheck the exact reservation, holder, live instance, policy marker, and arming under the lock before publishing the grant. Keep baseline capture, accessibility cleanup, the watchdog handshake in `control.py:700`, and the current lease lifecycle. Record `remote-policy` in grant state and audit. In `tests/test_grant_ownership.py:18` and `tests/test_audit_answerer.py:18`, cover the enabled path, missing and unreadable state, disabled policy at admission and finalization, manual answers to a policy reservation, competing holders, stale generations, owner stop when already off, and owner stop during finalization followed by re-arm. Verify the old reservation still fails. Cover disconnect, idle expiry, re-arming, and compositor replacement. Run the two test modules.
2. **Wire the host-owned entry point and surface the grant.** In `flake.nix:288`, add the default-off `programs.ai-mirror.remote.unattended.enable` option. When enabled, install a fixed launcher plus a managed policy marker at the desktop user's configured XDG config path. Use the installed ai-mirror package chosen by Home Manager. The launcher accepts no client arguments, does not execute the SSH original command, and starts MCP with server-local authorization context, never derived from SSH or MCP client environment data. Resolve the desktop user's canonical runtime directory and the matching Wayland socket using `host.py:22`; fail before serving if the intended live session cannot be selected. Keep the policy path available to the server and check it again in step 1 to cover stale launchers and already-connected clients. At `cli.py:63` and `api.py:444`, add a CLI-only arming command for a trusted owner shell and reuse the existing owner stop. At `mcp.py:69`, `mcp.py:501`, and `mcp.py:786`, preserve the `control` schema and return correct instructions for both manual and dedicated connections. At `plugin/AgentOverlay.qml:15` and `plugin/Widget.qml:21`, exclude policy reservations from the confirmation UI and retain the active indicator. Extend `tests/test_mcp_stdio.py` and `tests/test_confirm_wiring.py` to verify the discovery and request paths, including an ordinary client attempting to supply authorization through tool arguments. Evaluate the module both ways using a temporary Home Manager evaluation against the intended NixOS pin. Verify that off omits both launcher and marker and on supplies both. Repeat after disabling to demonstrate that a stale launcher cannot authorize a new grant.
3. **Verify the packaged SSH path and document it.** At `tests/compositor/guest.nix:19`, expose the same launcher construction used by the module to the existing offline guest. Align the fixture user, runtime directory, and policy path with the production layout. Start a disposable OpenSSH daemon on guest loopback with ephemeral host and client keys. Use a restricted forced-command key for the dedicated launcher and a separate fixture credential restricted to ordinary MCP. Keep the guest NIC disabled. In `tests/compositor/scenario.py` and `tests/compositor/driver.py:44`, drive both via stdio, with the existing QEMU keyboard answering the ordinary request and issuing the owner stop. Check that overridden commands and arguments cannot select a different entry point. Observe confirmation-layer events throughout the dedicated request, and verify no mapped approval layer, active indicator, delivered input, key-up on owner stop, reconnect refusal, and success only after explicit re-arming. Use the existing private bus, display, target, and diagnostics. Retain the audio and observation tests. Update `docs/usage.md:3`, `README.md:243`, and `AGENTS.md:49` with setup, the key and same-user shell trust boundary, per-session arming, stop, and rollback. Explain that disabling the option stops new unattended grants and owner stop tears down the current grant immediately.

## Tests

- Run `python3 -m unittest discover -s tests -v` and `nix flake check -L`. Use the existing desktop guards and verify the audio and observation suites pass.
- Run the temporary Home Manager evaluation and check the generated files in both configurations. Record the evaluated pin and launcher and marker results in the PR.
- Run `nix run .#compositor-check -- --preflight` and the full compositor check in the isolated QEMU fixture. Record the ordinary and restricted SSH results, indicator and held-input assertions, and stop/reconnect results. The fixture must keep host desktop credentials unset and guest networking limited to loopback. Verify hosted compositor acceptance on the change before merge.

## Rollback

Use owner `ai-mirror control off` to revoke a live grant and disarm the session. Remove the dedicated key binding and disable the Home Manager switch to remove the launcher and marker. The ordinary command continues to request manual approval.

## Deviations

None yet.
