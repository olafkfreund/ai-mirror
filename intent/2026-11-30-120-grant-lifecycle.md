---
status: approved
issue: 120
author: olafkfreund
---

# Intent for make desktop grants reliable across clients and revocation

## Problem

Grant checks, manual stop, inactivity, and server exit apply different rules to the same desktop grant. The approval and indicator should agree about which client has control and when it ends.

## Proposed outcome

A human-approved grant belongs to one MCP server or to an explicit CLI owner. Manual stop, expiry, and holder exit release held input and publish the end of the grant promptly.

## Affected users and systems

MCP and CLI callers, the input helper, accessibility restoration, and the bar indicator.

## Constraints

Keep human stop unconditional. Verify each ownership change under concurrent calls. Preserve evidence of partial input and restore accessibility after revocation. Cover a held key at timeout and a dead or disconnected holder.

## Open questions

None at intent stage.
