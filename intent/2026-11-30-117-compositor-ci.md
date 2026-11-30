---
status: approved
issue: 117
author: olafkfreund
---

# Intent for run desktop consent and input release checks in isolated CI

## Problem

The existing CI builds and tests ai-mirror without a desktop. Source-level QML assertions and unit stubs cannot prove that the consent dialog takes focus or the compositor releases held input.

## Proposed outcome

An isolated CI test demonstrates request, denial or confirmation, visible control state, input delivery, mid-action stop, and key release using a fixture app.

## Affected users and systems

The GitHub Actions check workflow, Nix packaging, the Hyprland fixture session, and the ai-mirror plugin.

## Constraints

Use a disposable session with synthetic data and test-owned input. Preserve the fast checks. Report runtime diagnostics when compositor, shell, or helper startup fails.

## Open questions

Choose the smallest CI-compatible session that renders the actual confirmation UI.
