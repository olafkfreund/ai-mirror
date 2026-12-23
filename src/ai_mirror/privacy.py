"""Windows whose contents must never reach a capture.

Seeded from omarchy-hermes-companion (MIT, Philippe Sthely),
daemon/perception.py, which solves the same problem for an always-on
screen-watcher. Its lists are a good floor; the rectangle logic here is not
its, because it only ever captures the focused window and `screenshot` takes a
region or a whole output.

**This is a heuristic.** It matches on window class and title, so it misses
things and it misfires. Nothing here makes a screen safe to photograph.
"""
from __future__ import annotations

import re

# (category, pattern). The category is what a refusal is allowed to say. The
# pattern is never reported: on this desktop window titles carry an inbox
# count, an email address and what is being watched, so quoting the thing we
# refused would leak it.
#
# Class and title are both tested because neither alone is enough. Measured
# here, a Gmail window reports class `chrome-<extension id>-Profile_4`, which
# identifies nothing; `pinentry` and `gcr-prompter` have generic titles and are
# identified only by class.
SENSITIVE = (
    ('a password manager',
     r'1password|bitwarden|keepass|keepassxc|proton.?pass|gnome-keyring|seahorse'),
    ('a credential prompt',
     r'polkit|pinentry|gcr-prompter|kwalletd|hyprlock|omarchy-lock|swaylock'),
    ('a private browsing window',
     r'private browsing|incognito|inprivate|private window|navigation priv'),
    ('a credential or one-time code',
     r'password|passcode|2fa|one-time|\botp\b'),
    ('a banking or payment page',
     r'\bbank\b|banque|revolut|paypal|stripe dashboard|credit card|carte bancaire'),
)


UNKNOWN = 'a window that could not be identified'


def kind(cls: str, title: str) -> str | None:
    """What kind of private thing this window is, or None.

    Returns a category from SENSITIVE and never the text it matched on.
    """
    haystack = f'{cls}\n{title}'
    for category, pattern in SENSITIVE:
        if re.search(pattern, haystack, re.I):
            return category
    return None


def of(win: dict) -> str | None:
    """The verdict host.windows() took on the full title, which the row may no longer hold."""
    if 'private' in win:
        return win['private']
    return kind(str(win.get('class') or ''), str(win.get('title') or ''))


def _shown(win, visible) -> bool:
    return win.get('workspace') is None or str(win['workspace']) in visible


def _placed(win) -> bool:
    try:
        (x, y), (w, h) = win['at'], win['size']
    except (KeyError, TypeError, ValueError):
        return False
    return all(type(n) is int for n in (x, y, w, h))


def covering(rect, windows, visible) -> list[dict]:
    """Windows from `windows` that lie inside `rect` and are on screen.

    `rect` is (x, y, w, h) in global layout pixels. The unit is the rectangle,
    not the focused window: `screenshot` takes a region or a whole output, so a
    password manager BESIDE the thing being captured is inside the frame and is
    exactly the case worth catching.

    Pure, so it can be tested without a compositor.
    """
    x, y, w, h = rect
    found = []
    for win in windows:
        if not _shown(win, visible):
            continue
        try:
            wx, wy = win['at']
            ww, wh = win['size']
        except (KeyError, TypeError, ValueError):
            continue
        if wx < x + w and x < wx + ww and wy < y + h and y < wy + wh:
            found.append(win)
    return found


def refuse(rect, windows, visible) -> str | None:
    """Why this rectangle must not be captured, or None."""
    # A private window whose place is unknown may be anywhere, so it counts as inside.
    placed = covering(rect, windows, visible)
    for win in placed + [w for w in windows if not _placed(w) and _shown(w, visible)]:
        found = of(win)
        if found:
            return (f'{found} is visible in that area, so nothing was captured. Capture a '
                    'specific region that excludes it, or ask the user to close it. This '
                    'matches on window class and title, so it misses things and it misfires.')
    return None


def overlaps(a, b):
    x, y, w, h = a
    u, v, s, t = b
    return x < u+s and u < x+w and y < v+t and v < y+h


def maskable(area, windows, focus, cursor):
    """Visible private boxes in global pixels, or a title-free refusal."""
    boxes = []
    for win in windows:
        if not of(win):
            continue
        try:
            x, y = win['at']
            w, h = win['size']
            box = [x, y, w, h]
            if any(type(n) is not int for n in box) or min(w, h) <= 0:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            return 'private window geometry is unknown'
        if not overlaps(area, box):
            continue
        if (win.get('floating') is not False or win.get('pinned') is not False
                or win.get('fullscreen') != 0 or not win.get('address') or focus == win['address']
                or cursor is None or overlaps(box, [*cursor, 1, 1])):
            return 'private window cannot be safely masked'
        boxes.append(box)
    return sorted(boxes)
