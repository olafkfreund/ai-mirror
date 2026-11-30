---
status: approved
issue: 116
intent: intent/2026-11-30-116-desktop-compatibility.md
---

# Tested desktop configurations and capability diagnostics

## Design

Publish a matrix for pinned Nixarchy and plain Hyprland. Plain Hyprland uses a native Lua kill binding and a small standalone Quickshell host for the existing confirmation and indicator. Reuse the UI and control state. Keep the Nixarchy plugin integration and its startup behavior. Treat plain Hyprland as supported only after the same consent and kill checks pass there.

Extend `doctor` with per-capability available, unavailable, or unsupported results. Check the selected compositor and Wayland display together, registry support needed by keyboard and pointer, monitor and per-window capture support, AT-SPI, and optional Herdr. Keep diagnostics read-only and bounded. Document version requirements verified against the Nix pin, including the use of Hyprland Lua and the distinction between monitor and window capture. Evaluate aarch64 package builds and run a consent/input smoke test before advertising aarch64. Record missing hardware as unverified. Document the portal backend requirements for GNOME and KDE for a later issue.

[Hyprland Lua configuration](https://wiki.hypr.land/0.57.0/configuring/core/) · [XDG Remote Desktop portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.RemoteDesktop.html)

## Alternatives rejected

A plugin copy alone cannot provide the Omarchy shell API. Replacing the Hyprland backend with portals would expand the scope before the first additional session is verified.

## Risks

A compositor can advertise a protocol and still refuse a client. Treat diagnostic readiness as availability evidence and use runtime smoke checks for support claims. The standalone shell must show consent and stop reliably on supported layouts.

## Verification

Evaluate both module branches and build the package with the pinned inputs. Run confirmation, input, and revoke in each supported session using #117's fixture. Test doctor with each missing optional capability and with a stale or mismatched display environment.
