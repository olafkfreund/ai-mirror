---
status: approved
issue: 116
author: olafkfreund
---

# Intent for define and test the supported Hyprland configurations

## Problem

The package targets x86_64 Linux and the Home Manager fallback still assumes Omarchy-specific components. Doctor reports reachable Hyprland without explaining which desktop tools the session can actually use.

## Proposed outcome

The README documents the tested Nixarchy and plain Hyprland paths. A plain Hyprland user can confirm and revoke a grant with working desktop integration. Doctor identifies which capabilities are ready or unsupported.

## Affected users and systems

Flake outputs, Home Manager integration, doctor, plain Hyprland users, and prospective aarch64 users.

## Constraints

Retain a human confirmation dialog, visible grant, and unconditional stop on supported desktops. Claim aarch64 only after package and runtime checks. Document the prerequisites for a separate portal-based backend.

## Open questions

The spec should define the minimum tested versions and decide whether aarch64 can be verified in this delivery.
