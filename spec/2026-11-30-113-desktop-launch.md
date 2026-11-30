---
status: approved
issue: 113
intent: intent/2026-11-30-113-desktop-launch.md
---

# Desktop entry activation with attributed window results

## Design

Change MCP `launch` to accept an installed desktop-entry ID and bounded timeout. Resolve application entries using XDG precedence and use the existing desktop application's activation mechanism. Exclude direct executable arguments, arbitrary file paths, and desktop action overrides from MCP. Keep the CLI argv path. Return a migration error for old MCP requests with argv, and update tool descriptions and docs. Apply #120's authorization gate immediately before activation.

Separate launch acknowledgement from window attribution. Return a specific compositor window only with evidence of a matching launch, such as a verified launched process identity and window ownership. Treat class hints as metadata. For D-Bus activation or process reuse without a reliable link, return an explicit unverified result and ask callers to observe the desktop before taking the next action. Preserve the existing rule that a lookup failure after sending activation does not invite a second launch.

[Desktop Entry Specification](https://specifications.freedesktop.org/desktop-entry/latest-single/)

## Alternatives rejected

Matching the first new window misattributes independent activity. Matching by title or StartupWMClass alone still cannot distinguish concurrent instances. Keeping MCP argv as a fallback would preserve the broader launch surface this issue addresses.

## Risks

Current MCP argv clients need a migration. D-Bus activation and single-instance apps may return fewer automatically attributed windows. Native desktop entry activation must be tested on the supported Nixarchy setup.

## Verification

Use synthetic desktop entries and mocked compositor events. Cover missing and invalid entries, XDG precedence, legacy MCP arguments, explicit CLI argv, one attributable window, unrelated windows, app reuse, and activation failure or an observation timeout.
