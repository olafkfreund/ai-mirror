---
status: approved
issue: 136
author: olafkfreund
---

# Intent for unattended remote desktop control

## Problem

A remote ai-mirror operator can request a desktop grant but may have no usable keyboard on the target host. Approving the request from a second SSH session works for a person at a terminal. It still needs someone present for every takeover.

## Proposed outcome

An owner can opt in on a selected host and pre-authorize a dedicated remote launcher. An MCP connection through that launcher can explicitly request control and receive a grant without a dialog. Other connections retain the usual human approval flow.

The desktop still shows active control, and the audit trail identifies the grant as authorized by host policy. The owner can stop control from the desktop or by CLI. An owner stop also suspends unattended authorization across reconnects until the owner explicitly re-enables it.

## Affected users and systems

Owners and operators of remote NixOS hosts running ai-mirror in a live Hyprland session, the SSH launcher for that host, and the existing grant and revocation flow.

## Constraints

- Default to manual approval. Require deliberate host-owner authorization for the dedicated launcher. SSH origin alone conveys no authorization.
- Keep grants bound to the requesting MCP process and selected live Hyprland instance. Retain generation checks, single-holder ownership, input release, and revocation on disconnect or inactivity.
- Preserve the existing observation policy and the separate consent requirement for desktop audio.
- Document the trust boundary for a dedicated SSH entry point and for accounts where the agent already has shell access.
- Verify the approved and ordinary connection paths, including a stop during grant setup and a reconnect after an owner stop, against an isolated desktop.

## Open questions

None for intent approval.
