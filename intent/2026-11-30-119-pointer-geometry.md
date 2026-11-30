---
status: approved
issue: 119
author: olafkfreund
---

# Intent for validate pointer targets across display and window changes

## Problem

Monitors left of or above the origin are valid Hyprland layouts. Their screenshot coordinates cannot currently round-trip through the input encoder. A saved frame also ages when a window or output changes.

## Proposed outcome

Clicks and drags use current signed layout coordinates. A frame whose target or layout changed produces a clear refusal before input is sent.

## Affected users and systems

Screenshot and OCR coordinate callers, monitor topology, input encoding, and the virtual pointer helper.

## Constraints

Keep integer validation and unsigned helper-relative coordinates. Cover stale, out-of-range, and gap coordinates as well as rotation, fractional scale, and hotplug.

## Open questions

The spec should establish the evidence required to act on a window frame when overlays are present.
