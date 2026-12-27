"""Translate readable input actions to ai-mirror-input helper lines (M/B/S/K/P/T)."""
import re

# Linux evdev codes 0..127, in order (input-event-codes.h); '_' marks gaps.
_CLASSIC = '''RESERVED ESC 1 2 3 4 5 6 7 8 9 0 MINUS EQUAL BACKSPACE TAB Q W E R T Y U I O P
LEFTBRACE RIGHTBRACE ENTER LEFTCTRL A S D F G H J K L SEMICOLON APOSTROPHE GRAVE LEFTSHIFT
BACKSLASH Z X C V B N M COMMA DOT SLASH RIGHTSHIFT KPASTERISK LEFTALT SPACE CAPSLOCK F1 F2 F3
F4 F5 F6 F7 F8 F9 F10 NUMLOCK SCROLLLOCK KP7 KP8 KP9 KPMINUS KP4 KP5 KP6 KPPLUS KP1 KP2 KP3
KP0 KPDOT _ ZENKAKUHANKAKU 102ND F11 F12 RO KATAKANA HIRAGANA HENKAN KATAKANAHIRAGANA
MUHENKAN KPJPCOMMA KPENTER RIGHTCTRL KPSLASH SYSRQ RIGHTALT LINEFEED HOME UP PAGEUP LEFT
RIGHT END DOWN PAGEDOWN INSERT DELETE MACRO MUTE VOLUMEDOWN VOLUMEUP POWER KPEQUAL
KPPLUSMINUS PAUSE SCALE KPCOMMA HANGEUL HANJA YEN LEFTMETA RIGHTMETA COMPOSE'''.split()
KEYS = {name: code for code, name in enumerate(_CLASSIC) if name != '_'}
KEYS.update({f'F{n}': 170 + n for n in range(13, 25)})  # F13=183 .. F24=194
KEYS.update(STOP=128, AGAIN=129, UNDO=131, COPY=133, OPEN=134, PASTE=135, FIND=136, CUT=137,
            HELP=138, CALC=140, SLEEP=142, WWW=150, MAIL=155, BACK=158, FORWARD=159,
            NEXTSONG=163, PLAYPAUSE=164, PREVIOUSSONG=165, STOPCD=166, REFRESH=173,
            BRIGHTNESSDOWN=224, BRIGHTNESSUP=225, MICMUTE=248)
ALIASES = {'CTRL': 'LEFTCTRL', 'CONTROL': 'LEFTCTRL', 'SHIFT': 'LEFTSHIFT', 'ALT': 'LEFTALT',
           'SUPER': 'LEFTMETA', 'META': 'LEFTMETA', 'WIN': 'LEFTMETA', 'CMD': 'LEFTMETA',
           'ALTGR': 'RIGHTALT', 'ESCAPE': 'ESC', 'RETURN': 'ENTER', 'DEL': 'DELETE', 'INS': 'INSERT',
           'PRINT': 'SYSRQ', 'PRINTSCREEN': 'SYSRQ', 'MENU': 'COMPOSE', 'PGUP': 'PAGEUP',
           'PGDN': 'PAGEDOWN', 'PERIOD': 'DOT', 'QUOTE': 'APOSTROPHE', 'BACKTICK': 'GRAVE',
           '-': 'MINUS', '=': 'EQUAL', '[': 'LEFTBRACE', ']': 'RIGHTBRACE', ';': 'SEMICOLON',
           "'": 'APOSTROPHE', '`': 'GRAVE', '\\': 'BACKSLASH', ',': 'COMMA', '.': 'DOT', '/': 'SLASH'}
KEYS['PRINT'] = KEYS['SYSRQ']
# The only keys `modifiers` may hold (#182). Compared by code, so every alias of one is accepted.
MODIFIERS = frozenset(KEYS[side + mod] for side in ('LEFT', 'RIGHT') for mod in ('CTRL', 'SHIFT', 'ALT', 'META'))
# Hyprland names the key of a shortcut by xkb keysym, in any case, or by a modifier name of its own.
# These are the ones key_code does not know or takes for one key of two (#182).
# shortcut: a US layout is assumed, as for every name above; Hyprland places a keysym by the owner's
# input.kb_layout, so a layout that moves a key needs the helper (xkbcommon) to resolve it.
KEYSYMS = dict(pair.split('=') for pair in '''logo=LEFTMETA mod4=LEFTMETA super_l=LEFTMETA super_r=RIGHTMETA
mod1=LEFTALT alt_l=LEFTALT alt_r=RIGHTALT ctrl_l=LEFTCTRL ctrl_r=RIGHTCTRL control_l=LEFTCTRL
control_r=RIGHTCTRL shift_l=LEFTSHIFT shift_r=RIGHTSHIFT bracketleft=LEFTBRACE bracketright=RIGHTBRACE
quoteright=APOSTROPHE quoteleft=GRAVE less=102ND caps_lock=CAPSLOCK num_lock=NUMLOCK scroll_lock=SCROLLLOCK
page_up=PAGEUP prior=PAGEUP page_down=PAGEDOWN next=PAGEDOWN cancel=STOP redo=AGAIN f24=F24/ZENKAKUHANKAKU
kp_home=KP7 kp_up=KP8 kp_page_up=KP9 kp_prior=KP9 kp_left=KP4 kp_begin=KP5 kp_right=KP6 kp_end=KP1 kp_down=KP2
kp_page_down=KP3 kp_next=KP3 kp_insert=KP0 kp_delete=KPDOT kp_enter=KPENTER kp_multiply=KPASTERISK
kp_subtract=KPMINUS kp_add=KPPLUS kp_divide=KPSLASH kp_equal=KPEQUAL kp_decimal=KPDOT/KPCOMMA plusminus=KPPLUSMINUS
henkan_mode=HENKAN hiragana_katakana=KATAKANAHIRAGANA hangul=HANGEUL hangul_hanja=HANJA
xf86audiomute=MUTE xf86audiolowervolume=VOLUMEDOWN xf86audioraisevolume=VOLUMEUP
xf86audiomicmute=F20/MICMUTE xf86audionext=NEXTSONG xf86audioplay=PLAYPAUSE xf86audioprev=PREVIOUSSONG
xf86audiostop=STOPCD xf86poweroff=POWER xf86sleep=SLEEP xf86launcha=SCALE xf86tools=F13 xf86launch5=F14
xf86launch6=F15 xf86launch7=F16 xf86launch8=F17 xf86launch9=F18 xf86touchpadtoggle=F21 xf86touchpadon=F22
xf86touchpadoff=F23 xf86copy=COPY xf86open=OPEN xf86paste=PASTE xf86cut=CUT xf86calculator=CALC xf86www=WWW
xf86mail=MAIL xf86back=BACK xf86forward=FORWARD xf86reload=REFRESH xf86monbrightnessdown=BRIGHTNESSDOWN
xf86monbrightnessup=BRIGHTNESSUP'''.split())
BUTTONS = {'left': 272, 'right': 273, 'middle': 274, 'back': 275, 'forward': 276}
MAX_LINES = 64


def key_code(name) -> int:
    if not isinstance(name, str):
        raise ValueError('key names must be strings')
    upper = name.upper().removeprefix('KEY_')
    upper = ALIASES.get(upper, ALIASES.get(name, upper))
    if upper not in KEYS:
        raise ValueError(f'Unknown key name: {name!r}')
    return KEYS[upper]


def point(action, kx='x', ky='y'):
    """Validate signed global coordinates before layout-relative translation."""
    x, y = action.get(kx), action.get(ky)
    if type(x) is not int or type(y) is not int:
        raise ValueError(f'{kx} and {ky} must be integers')
    if not (-2**31 <= x < 2**31 and -2**31 <= y < 2**31):
        raise ValueError('Coordinates must fit in a signed 32-bit integer')
    return x, y


def _keys(action, field, low, high):
    names = action.get(field, [])
    if not isinstance(names, list) or not low <= len(names) <= high:
        raise ValueError(f'{field} must be an array of {low}–{high} key names, e.g. ["CTRL", "A"]')
    codes = [key_code(n) for n in names]
    if field == 'modifiers':
        # The window rule, the focus check and the question all take these for modifiers.
        for name, code in zip(names, codes):
            if code not in MODIFIERS:
                raise ValueError(f'modifiers accepts only CTRL, SHIFT, ALT and SUPER, not {name!r}: '
                                 'send that key with key, key_down or type, and name the window')
    return codes


def _button(action):
    button = BUTTONS.get(action.get('button', 'left'))
    if button is None:
        raise ValueError(f'button must be one of {", ".join(BUTTONS)}')
    return button


KEYBOARD_KINDS = frozenset({'type', 'key', 'key_down', 'key_up'})


def needs_window(actions) -> bool:
    """Whether this batch types, and so must name the window it types into.

    Read from the ACTIONS, never from the lines `encode` produces. A modifier
    on a pointer action emits `K <mod> 1` (see below), so a ctrl+click looks
    like keyboard input on the wire and is not. Sniffing prefixes would demand
    a window for every modified click.
    """
    if not isinstance(actions, list):
        return False
    return any(isinstance(a, dict) and a.get('type') in KEYBOARD_KINDS for a in actions)


def encode(actions, with_owners: bool = False):
    """Encode actions as helper lines.

    `with_owners` also returns, per line, the index of the action that emitted
    it. A batch is delivered line by line, so a refusal partway through has to
    report how far it got in the caller's own terms rather than in ours (#30).
    """
    if not isinstance(actions, list) or not 1 <= len(actions) <= 16:
        raise ValueError('Provide 1–16 actions per input call')
    lines: list[str] = []
    owners: list[int] = []
    counted = 0
    pause_ms = 0
    for index, action in enumerate(actions):
        if not isinstance(action, dict):
            raise ValueError('Each action must be an object')
        if 'frame' in action or 'mark' in action:
            from .control import MirrorError
            raise MirrorError('invalid', 'a marked click requires a top-level frame')
        before = len(lines)
        kind = action.get('type')
        mods = _keys(action, 'modifiers', 0, 4)
        lines += [f'K {m} 1' for m in mods]
        if kind in ('move', 'click', 'drag'):
            sx, sy = point(action)
            lines.append('M %d %d' % (sx, sy))
            if kind == 'click':
                count = action.get('count', 1)
                if type(count) is not int or count not in (1, 2, 3):
                    raise ValueError('click count must be 1, 2 or 3')
                button = _button(action)
                lines += [f'B {button} 1', f'B {button} 0'] * count
            elif kind == 'drag':
                button = _button(action)
                path = action.get('path')
                if path is None:
                    tx, ty = point(action, 'to_x', 'to_y')
                    steps = 10
                    path = [[round(sx + (tx - sx) * i / steps), round(sy + (ty - sy) * i / steps)]
                            for i in range(1, steps + 1)]
                if not isinstance(path, list) or not 1 <= len(path) <= 32:
                    raise ValueError('drag needs to_x/to_y or a path of 1–32 [x, y] points')
                lines.append(f'B {button} 1')
                for p in path:
                    if not isinstance(p, list) or len(p) != 2:
                        raise ValueError('path points must be [x, y]')
                    lines.append('M %d %d' % point({'x': p[0], 'y': p[1]}))
                lines.append(f'B {button} 0')
        elif kind in ('mouse_down', 'mouse_up'):
            if 'x' in action or 'y' in action:
                lines.append('M %d %d' % point(action))
            lines.append(f'B {_button(action)} {1 if kind == "mouse_down" else 0}')
        elif kind == 'scroll':
            dx, dy = action.get('dx', 0), action.get('dy', 0)
            if type(dx) is not int or type(dy) is not int or not (dx or dy):
                raise ValueError('scroll needs integer dx and/or dy steps')
            if 'x' in action or 'y' in action:
                lines.append('M %d %d' % point(action))
            lines.append(f'S {dx} {dy}')
        elif kind == 'type':
            value = action.get('text')
            if not isinstance(value, str) or not value:
                raise ValueError('text must be a non-empty string')
            if len(value.encode('utf-8')) > 4096 or any((ord(c) < 32 and c not in '\n\t') or ord(c) == 127 for c in value):
                raise ValueError('Use up to 4096 UTF-8 bytes; only newline and tab control characters are supported')
            for piece in re.split(r'([\n\t])', value):
                if piece in ('\n', '\t'):
                    code = KEYS['ENTER'] if piece == '\n' else KEYS['TAB']
                    lines.append(f'P {code}')
                elif piece:
                    lines += ['T ' + piece[i:i + 240] for i in range(0, len(piece), 240)]
        elif kind == 'key':
            codes = _keys(action, 'keys', 1, 5)
            lines.append('P ' + ' '.join(map(str, codes)))
        elif kind in ('key_down', 'key_up'):
            lines += [f'K {c} {1 if kind == "key_down" else 0}' for c in _keys(action, 'keys', 1, 5)]
        elif kind == 'pause':
            ms = action.get('ms')
            if type(ms) is not int or not 0 <= ms <= 2000:
                raise ValueError('pause ms must be an integer 0–2000')
            pause_ms += ms
            if pause_ms > 5000:
                raise ValueError('total pause per batch must be at most 5000 ms')
            lines.append(f'W {ms}')
        else:
            raise ValueError(f'Unknown action type: {kind}')
        lines += [f'K {m} 0' for m in reversed(mods)]
        counted += (1 + 2 * len(mods)) if kind == 'type' else (len(lines) - before)
        owners += [index] * (len(lines) - len(owners))
    if counted > MAX_LINES:
        raise ValueError('Input batch too large; split into smaller calls')
    return (lines, owners) if with_owners else lines
