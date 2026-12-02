---
status: approved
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
  - tests/test_agent_indicator.py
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

1. **Share grant finalization and make owner stop disarm.** In `control.py:240` and `control.py:381`, keep the armed Hyprland signature in the existing runtime state, under the existing control lock. A missing or unreadable state file, missing arming, disabled policy, or a mismatched or dead instance must refuse unattended admission. Carry matching arming through the whole-state writes in `_revoke_locked`, the pending write in `set_owner`, and the grant write in shared finalization. Agent release, disconnect, and idle expiry retain arming for the same live instance. In the existing owner-stop branch at `control.py:447`, remove arming in the same atomic write that revokes the grant, even if already off. Preserve generation bumps, signal order, and held-input cleanup. Reserve the pending slot with internal authorization metadata tied to the requesting registered MCP server and exact instance. A disabled, disarmed, or mismatched dedicated session returns a policy error before creating any reservation. It never falls back to manual approval. In `control.py:530`, share finalization. Manual CLI and dialog answers must refuse policy reservations. Policy finalization must recheck the exact reservation, holder, live instance, policy marker, and arming under the lock before publishing the grant. Keep baseline capture, accessibility cleanup, the watchdog handshake in `control.py:700`, and the current lease lifecycle. Record `remote-policy` in grant state and audit. In `tests/test_grant_ownership.py:18` and `tests/test_audit_answerer.py:18`, cover the enabled path, missing and unreadable state, disabled policy at admission and finalization, manual answers to a policy reservation, disarmed dedicated requests leaving no manual pending state, competing holders, stale generations, owner stop when already off, and owner stop during finalization followed by re-arm. Verify the old reservation still fails. Cover disconnect, idle expiry, re-arming, and compositor replacement. Run the two test modules.
2. **Wire the host-owned entry point and surface the grant.** In `flake.nix:288`, add the default-off `programs.ai-mirror.remote.unattended.enable` option. When enabled, install a fixed launcher plus a managed policy marker at the desktop user's configured XDG config path. Define one launcher constructor in `flake.nix` for the module and fixture, using the chosen ai-mirror package and fixed runtime and configuration paths. Production derives `XDG_RUNTIME_DIR` from `/run/user/<effective-uid>` and sets `XDG_CONFIG_HOME` from the user's Home Manager configuration. The constructor's runtime path override is internal and used by the fixture. Set `DBUS_SESSION_BUS_ADDRESS` to the selected runtime directory's `bus` socket. Clear inherited compositor signature, Wayland display and socket, and bus overrides. Use a host-controlled executable search path so `hyprctl` matches the running compositor. In `host.py:22`, resolve the signature and matching `WAYLAND_DISPLAY` from live Hyprland metadata, checking the reported socket is inside the selected runtime and failing before serving if selection is ambiguous or the instance or socket is unavailable. Launch the installed package's private `_mcp-unattended` entry with fixed arguments and a managed marker path. The OpenSSH forced command ignores `SSH_ORIGINAL_COMMAND` and forwards no client args. The server derives capability from this entry point and the host policy check. A general shell under that user can also invoke the launcher, within the same-user trust boundary. Keep the policy path available to the server and check it again in step 1 to cover stale launchers and already-connected clients. At `cli.py:63` and `api.py:444`, add `ai-mirror control arm` for a trusted owner shell and reuse the existing owner stop. Guard arming in `api.run` with `by == 'human'`, exclude the mode from the MCP schema, and test both boundaries. Resolve with `host.resolve()` for an independent SSH shell, require a live and unambiguous instance and enabled policy, then store that instance under the control lock. At `mcp.py:69`, `mcp.py:501`, and `mcp.py:786`, preserve the `control` schema and return correct instructions for both manual and dedicated connections. At `plugin/AgentOverlay.qml:15` and `plugin/Widget.qml:21`, exclude policy reservations from the confirmation UI and retain the active indicator. Extend `tests/test_mcp_stdio.py`, `tests/test_confirm_wiring.py`, and `tests/test_agent_indicator.py` to verify discovery, rejection of the arming mode and authorization arguments over ordinary MCP, and the indicator. Evaluate the module in a temporary NixOS configuration using nixpkgs `f5c082a40f7571c266e74e80ae2e68aadd8a9fc7` and Home Manager `84b10ba48b25ae0e8a87867684e5f025f550db58`, from the host flake lock. Verify off omits both launcher and marker and on supplies both. Use the step 1 runtime tests to verify stale launcher refusal after marker removal.
3. **Verify the packaged SSH path and document it.** At `tests/compositor/guest.nix:19`, instantiate the shared launcher with the fixture runtime `/run/ai-mirror-fixture` and config directory `/run/ai-mirror-fixture/config`, using those paths in the driver and scenario as well. Keep the fixture bus private and rename its socket to `bus` in `guest.nix` and `driver.py` so the launcher derives it the same way as production. Start a disposable OpenSSH daemon on guest loopback with ephemeral host and client keys and `UsePAM no` so SSH disconnect cannot destroy the fixture runtime. Keep the fixture account usable for key authentication only. Budget a 100-second scenario deadline and 300-second guest timeout for the added SSH work. Use a restricted forced-command key for the dedicated launcher and a separate fixture credential restricted to ordinary MCP. Keep the guest NIC disabled. In `tests/compositor/scenario.py` and `tests/compositor/driver.py:44`, drive both via stdio, with the existing QEMU keyboard answering the ordinary request and issuing the owner stop. Check that overridden commands and arguments cannot select a different entry point. Before sending the dedicated request, attach a guest Python listener directly to the fixture compositor socket2 and wait for listener readiness. Observe approval-layer open events through grant completion and confirm with a layer query. Verify no approval layer, active indicator, delivered input, key-up on owner stop, reconnect refusal, and success only after explicit re-arming. Verify the listener sees the ordinary approval layer as a positive control. Use the existing private bus, display, target, and diagnostics. Retain the audio and observation tests. Update `docs/usage.md:3`, `README.md:243`, and `AGENTS.md:49` with setup, the key and same-user shell trust boundary, per-session arming, stop, and rollback. Explain that disabling the option stops new unattended grants and owner stop tears down the current grant immediately.

## Tests

- Run `python3 -m unittest discover -s tests -v` and `nix flake check -L`. Use the existing desktop guards and verify the audio and observation suites pass.
- Run the temporary Home Manager evaluation and check the generated files in both configurations. Record the evaluated pin and launcher and marker results in the PR.
- Run `nix run .#compositor-check -- --preflight` and the full compositor check in the isolated QEMU fixture. Record the ordinary and restricted SSH results, indicator and held-input assertions, and stop/reconnect results. The fixture must keep host desktop credentials unset and guest networking limited to loopback. Verify hosted compositor acceptance on the change before merge.

## Rollback

Use owner `ai-mirror control off` to revoke a live grant and disarm the session. Remove the dedicated key binding and disable the Home Manager switch to remove the launcher and marker. The ordinary command continues to request manual approval.

## Deviations

Shared finalization limits accessibility rollback to the provisional grant
generation for both approval paths. This keeps a failed reservation from
restoring another generation's accessibility settings.
