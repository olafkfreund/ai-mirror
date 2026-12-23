"""Best-effort black boxes over showing AT-SPI password fields in captures (#144).

Walks AT-SPI with enable=False (never turns the accessibility bus on), computes boxes
from window-relative extents plus Hyprland window positions, paints raw P6 PPM bytes
black, and writes 8-bit RGB PNG with stdlib zlib and struct only.
"""
from __future__ import annotations

import datetime
import json
import math
import struct
import time
import zlib

from . import a11y, control, host, privacy
from .control import MirrorError, capture_budget

MAX_NODES = 2000
MAX_SECONDS = 0.150
MAX_DEPTH = 64


def _a11y_enabled(deadline=None) -> bool:
    try:
        values = {prop: a11y.bus_property(prop, **({'timeout': capture_budget(deadline, 5)} if deadline is not None else {}))
                  for prop in a11y.A11Y_PROPS}
    except (MirrorError, OSError):
        return False
    if values['IsEnabled'] is not True:
        return False
    if values['ScreenReaderEnabled'] is True:
        return True
    # at-spi2-core 2.62.1 has no ScreenReaderEnabled and enable_bus skips it; only that confirmed
    # absence counts, never a failed read.
    try:
        result = a11y._busctl('get-property', 'ScreenReaderEnabled',
                              **({'timeout': capture_budget(deadline, 5)} if deadline is not None else {}))
    except (MirrorError, OSError):
        return False
    return values['ScreenReaderEnabled'] is None and result.returncode != 0 and 'No such property' in result.stderr


def _win_key(win: dict):
    return win.get('address') if 'address' in win else id(win)


def _app_matches_class(app_name: str, win_class: str) -> bool:
    a, c = app_name.lower().strip(), win_class.lower().strip()
    return bool(a and c and (a == c or a in c or c in a))


def _pick(candidates: list[dict], covered_keys: set) -> tuple[str, dict | None]:
    if len(candidates) == 1:
        w = candidates[0]
        return ('match', w) if _win_key(w) in covered_keys else ('outside', None)
    if any(_win_key(w) in covered_keys for w in candidates):
        return ('ambiguous', None)
    return ('outside', None)


def _match_window(pid: int | None, app_name: str, frame_name: str,
                  covered_keys: set, all_windows: list[dict]) -> tuple[str, dict | None]:
    if pid is not None:
        pid_wins = [w for w in all_windows if w.get('pid') == pid]
        if pid_wins:
            if len(pid_wins) > 1 and frame_name:
                titled = [w for w in pid_wins if (w.get('title') or '').strip() == frame_name]
                if titled:
                    return _pick(titled, covered_keys)
            return _pick(pid_wins, covered_keys)
    if frame_name:
        titled = [w for w in all_windows if (w.get('title') or '').strip() == frame_name]
        if len(titled) > 1 and app_name:
            narrowed = [w for w in titled if _app_matches_class(app_name, str(w.get('class') or ''))]
            if narrowed:
                titled = narrowed
        if titled:
            return _pick(titled, covered_keys)
    if app_name:
        classed = [w for w in all_windows if _app_matches_class(app_name, str(w.get('class') or ''))]
        if classed:
            return _pick(classed, covered_keys)
    return ('unmatched', None)


def _int(value) -> bool:
    return type(value) is int


def _clip(box, rect: tuple[int, int, int, int]):
    x, y, w, h = box
    rx, ry, rw, rh = rect
    x0, y0 = max(rx, x), max(ry, y)
    x1, y1 = min(rx + rw, x + w), min(ry + rh, y + h)
    return (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None


def _window_rect(win: dict):
    try:
        (x, y), (w, h) = win['at'], win['size']
    except (KeyError, TypeError, ValueError):
        return None
    return (x, y, w, h) if all(map(_int, (x, y, w, h))) and w > 0 and h > 0 else None


def _extents(acc, win: dict, Atspi):
    """The reported box relative to the window, or None when it does not start inside the window."""
    area = _window_rect(win)
    comp = a11y._call(acc.get_component_iface) if area else None
    ext = a11y._call(lambda: comp.get_extents(Atspi.CoordType.WINDOW)) if comp is not None else None
    if ext is None:
        return None
    x, y, w, h = ext.x, ext.y, ext.width, ext.height
    if not all(map(_int, (x, y, w, h))) or w <= 0 or h <= 0 or x < 0 or y < 0 or x >= area[2] or y >= area[3]:
        return None
    return x, y, w, h


def _place_box(acc, win: dict, rect: tuple[int, int, int, int], Atspi):
    ext = _extents(acc, win, Atspi)
    if ext is None:
        return None, False
    area = _window_rect(win)
    return _clip(_clip((area[0] + ext[0], area[1] + ext[1], ext[2], ext[3]), area), rect), True


def _inside(acc, win: dict, Atspi) -> bool:
    ext = _extents(acc, win, Atspi)
    if ext is None:
        return False
    _, _, width, height = _window_rect(win)
    return ext[0] + ext[2] <= width and ext[1] + ext[3] <= height


def password_boxes(rect: tuple[int, int, int, int], *,
                   windows: list[dict] | None = None,
                   visible: set[str] | None = None,
                   window: str | None = None, deadline=None,
                   require_window: bool = False) -> tuple[list[tuple[int, int, int, int]], str]:
    """Return (boxes, status) for showing password fields inside `rect`.

    `status` is one of 'hidden', 'none', or 'not_checked'. Never enables AT-SPI.
    """
    try:
        def budget():
            return {'timeout': capture_budget(deadline)} if deadline is not None else {}

        all_windows = host.windows(**budget()) if windows is None else windows
        if window is not None:
            target = next((w for w in all_windows if w.get('address') == window), None)
            if target is None:
                return [], 'not_checked'
            covered = [target]
        else:
            vis = host.visible_workspaces(**budget()) if visible is None else visible
            covered = privacy.covering(rect, all_windows, vis)
    except Exception:
        return [], 'not_checked'
    if not covered:
        return [], 'none'
    if not _a11y_enabled(deadline):
        return [], 'not_checked'

    covered_keys = {_win_key(w) for w in covered}
    boxes: list[tuple[int, int, int, int]] = []
    unplaceable = False
    incomplete = False
    try:
        a11y._atspi()   # loading the library takes half of MAX_SECONDS, once per process: not part of the check
    except MirrorError:
        return [], 'not_checked'
    deadline = time.monotonic() + capture_budget(deadline, MAX_SECONDS)
    visited = 0
    app_name = ''
    app_pid: int | None = None
    frame_state: tuple[str, dict | None] = ('none', None)

    skip_children = set()
    missed = a11y.Missed(depth=True)
    pids: dict[str, set[int | None]] = {}       # of each application and of its windows (#179)
    toolkits = a11y.Toolkits()
    out_of_time = []
    matched = []

    def stop():
        if time.monotonic() >= deadline:
            out_of_time.append(True)
            return True
        return False

    def elsewhere(app) -> bool:
        """Whether this application surely has no window under the capture, so that its failed read does not matter."""
        known = pids.get(app, {None}) | {a11y._pid(acc) for owner, acc in missed.dropped if owner == app}
        rows = [w for w in all_windows if w.get('pid') in known]
        return None not in known and known == {w['pid'] for w in rows} \
            and not any(_win_key(w) in covered_keys for w in rows)

    try:
        for node_id, acc, level, Atspi, withheld, _origin, role in a11y._walk(
                None, MAX_DEPTH, enable=False, skip_children=skip_children, stop=stop, deadline=deadline, missed=missed):
            visited += 1
            if visited > MAX_NODES or time.monotonic() >= deadline:
                incomplete = True
                break
            if level == 0:
                toolkits.roots[node_id] = acc
                app_name = (a11y._call(acc.get_name, '') or '').strip()
                app_pid = a11y._pid(acc)
                pids[node_id] = {app_pid}
                frame_state = ('none', None)
                continue
            if level == 1:
                pid = a11y._pid(acc)
                pids[node_id.partition('.')[0]].add(pid)
                if withheld:
                    frame_state = ('outside', None)
                    continue
                frame_name = (a11y._call(acc.get_name, '') or '').strip()
                pid = pid or app_pid
                frame_state = _match_window(pid, app_name, frame_name, covered_keys, all_windows)
                if frame_state[0] == 'outside' and not any(pid and w.get('pid') == pid for w in all_windows):
                    incomplete = True       # placed by title or class alone, which another window can share
                if frame_state[0] == 'outside':
                    skip_children.add(node_id)
                elif frame_state[0] == 'match':
                    matched.append(node_id)
                continue
            if not a11y._is_password(role):     # (an unreadable role is in `missed`)
                continue
            if frame_state[0] != 'match':
                unplaceable = True
                continue
            # The whole window first: asking for the toolkit can use up the time and end the walk (#176).
            area = _window_rect(frame_state[1])
            whole = _clip(area, rect) if area else None
            added = whole is not None and whole not in boxes
            if added:
                boxes.append(whole)
            if toolkits.doubtful(node_id):
                if whole is None or not _inside(acc, frame_state[1], Atspi):
                    unplaceable = True      # perhaps in a popover, which can reach past the window
                continue
            if added:
                boxes.pop()
            box, ok = _place_box(acc, frame_state[1], rect, Atspi)
            if not ok:
                unplaceable = True
            elif box is not None:
                boxes.append(box)
    except (a11y._WalkStopped, MirrorError, OSError):
        return boxes, 'not_checked'

    if incomplete or unplaceable or out_of_time or missed.cut or not all(elsewhere(app) for app in missed.apps):
        return boxes, 'not_checked'
    # An app without an accessibility tree yields no frame to inspect: that is not "no password".
    if require_window and not matched:
        return boxes, 'not_checked'
    return boxes, ('hidden' if boxes else 'none')


def after_capture(rect, boxes, status, *, window=None, deadline=None):
    after, second = password_boxes(rect, window=window, deadline=deadline)
    combined = boxes + after
    before_boxes = {_clip(box, rect) for box in boxes} - {None}
    after_boxes = {_clip(box, rect) for box in after} - {None}
    if 'not_checked' in (status, second) or before_boxes != after_boxes:
        return combined, 'not_checked'
    return combined, 'hidden' if combined else 'none'


def parse_ppm(data: bytes) -> tuple[int, int, int, int]:
    """Parse a binary P6 8-bit PPM header; return (width, height, maxval, pixel_offset)."""
    if not data.startswith(b'P6'):
        raise ValueError('expected P6 PPM data')
    pos, length = 2, len(data)
    tokens: list[int] = []
    while len(tokens) < 3:
        while pos < length and data[pos] in b' \t\r\n':
            pos += 1
        if pos < length and data[pos] == ord('#'):
            end = data.find(b'\n', pos)
            if end < 0:
                raise ValueError('unterminated PPM comment')
            pos = end + 1
            continue
        start = pos
        while pos < length and data[pos] not in b' \t\r\n#':
            pos += 1
        if pos == start:
            raise ValueError('truncated PPM header')
        tokens.append(int(data[start:pos]))
    if pos >= length or data[pos] not in b' \t\r\n':
        raise ValueError('missing separator after PPM maxval')
    offset = pos + 1
    width, height, maxval = tokens
    if width <= 0 or height <= 0 or maxval != 255:
        raise ValueError('unsupported PPM dimensions or maxval')
    if len(data) - offset != width * height * 3:
        raise ValueError('PPM pixel length does not match dimensions')
    return width, height, maxval, offset


def preview_footprints(state, monitors=None, *, deadline=None):
    # overlay.json and the owner say what was asked, not what is painted: the overlay repaints
    # some 200 ms later. So mask whenever an agent holds control, hidden or not, and for 2 s
    # after the owner last changed (stamp() has one-second resolution).
    if state.get('owner') != 'agent' and not _recently_changed(state.get('since')):
        return []
    if monitors is None:
        monitors = (host.pointer_layout()[1] if deadline is None
                    else host.monitors(timeout=capture_budget(deadline)))
    # Both monitor bounds and paint_ppm use logical layout coordinates.
    return [(m['x'], m['y'] + max(0, m['h'] - 336), min(336, m['w']), min(336, m['h']))
            for m in monitors]


def _recently_changed(since) -> bool:
    try:
        changed = datetime.datetime.strptime(since, '%Y-%m-%dT%H:%M:%S%z').timestamp()
    except (TypeError, ValueError):
        return False
    return -1 < time.time() - changed < 2


def paint_ppm(data: bytes, boxes: list[tuple[int, int, int, int]],
              rect: tuple[int, int, int, int], block: int = 1) -> bytes:
    """Paint global-layout `boxes` black in a P6 PPM image covering `rect`."""
    if type(block) is not int or block < 1:
        raise ValueError('block must be a positive integer')
    width, height, _maxval, offset = parse_ppm(data)
    if not boxes:
        return data
    rx, ry, rw, rh = rect
    if rw <= 0 or rh <= 0:
        raise ValueError('capture rect dimensions must be positive')
    out = bytearray(data)
    stride = width * 3
    for bx, by, bw, bh in boxes:
        if bw <= 0 or bh <= 0:
            continue
        px0 = max(0, min(width, math.floor((bx - rx) * width / rw)))
        py0 = max(0, min(height, math.floor((by - ry) * height / rh)))
        px1 = max(0, min(width, math.ceil((bx + bw - rx) * width / rw)))
        py1 = max(0, min(height, math.ceil((by + bh - ry) * height / rh)))
        if px1 <= px0 or py1 <= py0:
            continue
        if block > 1:
            px0 = (px0 // block) * block
            py0 = (py0 // block) * block
            px1 = min(width, ((px1 + block - 1) // block) * block)
            py1 = min(height, ((py1 + block - 1) // block) * block)
        span = (px1 - px0) * 3
        black = b'\x00' * span
        for y in range(py0, py1):
            start = offset + y * stride + px0 * 3
            out[start:start + span] = black
    return bytes(out)


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload) & 0xffffffff)


def ppm_to_png(data: bytes) -> bytes:
    """Encode a P6 8-bit RGB PPM frame as a PNG using stdlib zlib and struct only."""
    width, height, _maxval, offset = parse_ppm(data)
    stride = width * 3
    raw = bytearray(height * (stride + 1))
    mv_in = memoryview(data)[offset:offset + height * stride]
    mv_out = memoryview(raw)
    for y in range(height):
        dst = y * (stride + 1)
        src = y * stride
        mv_out[dst + 1:dst + 1 + stride] = mv_in[src:src + stride]
    ihdr = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n'
            + _png_chunk(b'IHDR', ihdr)
            + _png_chunk(b'IDAT', zlib.compress(raw, level=1))
            + _png_chunk(b'IEND', b''))
