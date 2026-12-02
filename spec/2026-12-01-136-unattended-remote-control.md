---
status: approved
issue: 136
intent: intent/2026-12-01-136-unattended-remote-control.md
---

# Spec for unattended remote desktop control

## Design

1. Add the default-off Home Manager option `programs.ai-mirror.remote.unattended.enable` in [flake.nix](../flake.nix). When enabled, install an unattended MCP launcher and a policy marker managed by the target configuration. Use a fixed launcher invocation that ignores SSH-supplied commands and arguments. Document configuring a dedicated OpenSSH key with a restricted forced command to invoke that launcher for the desktop user. The module leaves SSH configuration to the host owner. The launcher uses the desktop user's runtime directory, resolves a live Hyprland instance, and fails closed when it cannot select the intended session. An ordinary `ai-mirror mcp` connection stays on manual approval.
2. The owner explicitly arms unattended control for the current Hyprland session through a CLI-only operation. It can be run from a separate trusted SSH session. Store the armed instance in the existing runtime state under the control lock in [control.py](../src/ai_mirror/control.py). Missing or unreadable state, a mismatched compositor instance, or a disabled policy makes unattended control unavailable. A new compositor session requires fresh arming. The policy marker must be checked on each unattended request and again before publishing a grant, so an obsolete launcher cannot acquire control after the host option is disabled.
3. Keep the [MCP control tool](../src/ai_mirror/mcp.py) schema unchanged. Only a server started by the dedicated launcher can request unattended control, and it does so via the existing explicit `control agent` call. The request and arming checks are internal to the server. An authorized request reserves the existing pending slot and uses the shared grant finalization path for the exact request. It inherits the live-instance and holder checks, baseline capture, watchdog setup, generation increment, and inactivity handling. Check arming and policy again under the control lock before publishing the grant. A disabled or suspended dedicated connection gets a clear error without opening a prompt. Ordinary control requests still go through desktop or CLI confirmation.
4. Use explicit internal request metadata to prevent a policy request from opening the confirmation dialog in [AgentOverlay.qml](../plugin/AgentOverlay.qml) or being answered by the manual confirmation route. Keep the active-control indicator and record `remote-policy` as the authorization source in grant state and audit. Give the dedicated MCP connection instructions matching its approval behavior. The existing observation policy and separate desktop audio consent still apply.
5. An owner `control off` clears the arming state and revokes any pending or active grant in the same locked state transition, even when control is already off. Revocation keeps the existing signal and held-input release path. Disconnect, agent release, and idle expiry end the grant while preserving arming for the live session. A reconnect after an owner stop cannot take over until the owner explicitly re-arms. Disabling the feature blocks new unattended grants. For immediate teardown of an active grant, use the owner stop.
6. Document the setup, arming, stopping, and rollback in [docs/usage.md](../docs/usage.md). Update the grant descriptions in [README.md](../README.md) and [AGENTS.md](../AGENTS.md) to reflect the two approval paths and the same-user trust boundary.

## Alternatives rejected

- Authorizing based on SSH environment variables would let ordinary remote sessions acquire control and would treat transport metadata as authorization.
- Automating the CLI's manual confirmation would introduce a second process racing the shared pending slot and would record the wrong authorization source.
- A separate grant writer would duplicate the watchdog and revocation checks. Sharing finalization keeps the same protections for both approval paths.

## Risks

- Anyone able to use the configured key has the unattended control capability while the session is armed. The SSH restriction applies to that key. A general shell under the desktop account can already answer ai-mirror requests and can manage the same account's session. Desktop control itself can operate applications available to that account.
- An owner stop can race an admitted request while grant setup runs. The locked final check must reject the stopped request, including if an owner re-arms while the old request is still unwinding.
- A stale or ambiguous desktop session could target the wrong display. Bind arming and the grant to the resolved live Hyprland instance and use the corresponding Wayland socket.

## Verification

- Evaluate the Home Manager module with the option off and on. Verify launcher and policy availability and exercise SSH forced-command selection with disposable credentials. Check that ordinary SSH/MCP connections and client-supplied arguments cannot select unattended approval.
- Extend the grant and audit tests for policy checks, single-holder ownership, stale generations, owner stop while idle and during finalization, reconnect refusal, explicit re-arming, policy disablement, and compositor replacement. Verify disconnect still releases a grant without suspending authorization.
- On an isolated compositor, verify that ordinary requests show the approval dialog and the dedicated launcher grants control without opening it. Observe the active indicator, successful input and key release on owner stop. Check that reconnect stays blocked until an explicit re-arm. Keep audio and observation behavior covered by their current tests.

[OpenSSH authorized key options](https://man.openbsd.org/sshd.8#AUTHORIZED_KEYS_FILE_FORMAT)
