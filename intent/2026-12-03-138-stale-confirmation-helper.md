---
status: approved
issue: 138
author: olafkfreund
---

# Intent for detecting stale desktop confirmation helpers

## Problem

After an update on p620, the desktop prompt accepted an approval but the fresh MCP client immediately lost control. The installed CLI and plugin were 4.0.0, while the running Omarchy shell still invoked the 3.1.0 confirmation helper. The plugin reload left the stale helper active. A full shell restart restored manual approvals.

## Proposed outcome

Before asking for desktop control, an operator can run `ai-mirror doctor` and see whether the live confirmation path is compatible. A mismatch identifies the affected component and tells the operator how to recover. If the live helper cannot be verified, the report says so. An isolated rollout regression reproduces the mixed-version incident and verifies recovery.

## Affected users and systems

Owners using the manual desktop prompt on Hyprland, operators deploying ai-mirror on the NixOS fleet, and MCP clients that stay connected across upgrades.

## Constraints

- Preserve manual consent, the existing grant checks, and owner stop.
- Keep diagnostics read-only. A check must never initiate a grant, restart the shell, or send desktop input.
- Use live runtime evidence for compatibility claims. The presence of an updated plugin on disk is insufficient.
- Keep the existing doctor output usable by current callers.

## Open questions

None for intent approval.
