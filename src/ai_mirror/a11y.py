"""AT-SPI accessibility tree: find controls by role/name and act on them without pixels.

Needs PyGObject + the at-spi2-core typelib (the flake package provides both).
Node ids are child-index paths from the desktop ("app.child.child…"); act()
re-resolves the path and refuses if role or name changed since it was read.
"""
from __future__ import annotations

import math
import os
import subprocess
import threading
import time
from contextvars import ContextVar

from . import guard, host
from . import privacy
from .control import MirrorError, locked

STATES = ('enabled', 'focused', 'focusable', 'editable', 'checked', 'selected',
          'expanded', 'collapsed', 'pressed', 'sensitive', 'multi-line')
# Item -> list -> (maybe) its wrapper. Measured (#70): every list, tab bar and menu was the direct parent; 2 leaves room for a row of cells.
SELECTION_DEPTH = 2
QUIET_ROLES = ('filler', 'panel', 'section', 'redundant object', 'unknown')
PASSWORD_ROLE = 'password text'
VISIT_CAP = 20000
LABELLED_BY_LIMIT = 3
A11Y_STATUS = ('org.a11y.Bus', '/org/a11y/bus', 'org.a11y.Status')
A11Y_PROPS = ('IsEnabled', 'ScreenReaderEnabled')
_enabled = False  # enable_bus is worth doing once, not once per walk
_restore: dict[str, bool] = {}  # what a bare read switched on, for teardown


def _atspi():
    try:
        import gi
        gi.require_version('Atspi', '2.0')
        from gi.repository import Atspi
    except (ImportError, ValueError) as exc:
        raise MirrorError('unavailable', f'AT-SPI bindings missing ({exc}); use the flake package') from None
    # get_desktop() aborts in native code if initialization cannot reach the
    # bus; a Python exception handler cannot catch that. init() returns an
    # error instead (0 is success, 1 means already initialized).
    if Atspi.init() not in (0, 1):
        # A failed init still marks libatspi initialized. Reset it so the next
        # MCP call retries instead of accepting 1 and reaching the same abort.
        Atspi.exit()
        raise MirrorError('unavailable', 'accessibility bus unavailable; is at-spi-bus-launcher running?')
    return Atspi


def _busctl(verb: str, prop: str, *value: str, timeout=5) -> subprocess.CompletedProcess:
    if verb == 'set-property':
        # The guard belongs on the innermost real call -- the one a test stubs.
        # Above it, on set_bus_property, a correctly stubbed test is blocked
        # too. Reads are not guarded, per the spec.
        guard.check('a11y._busctl set-property', 'a11y._busctl')
    try:
        return subprocess.run(['busctl', '--user', verb, *A11Y_STATUS, prop, *value],
                              capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MirrorError('unavailable', f'accessibility bus unreachable ({exc})') from None


def bus_property(prop: str, *, timeout=None) -> bool | None:
    """What an org.a11y.Status property is set to now, or None if unreadable."""
    result = _busctl('get-property', prop, **({'timeout': timeout} if timeout is not None else {}))
    words = result.stdout.split()  # busctl prints `b true`
    return words[-1] == 'true' if result.returncode == 0 and words else None


def set_bus_property(prop: str, value: bool) -> None:
    result = _busctl('set-property', prop, 'b', 'true' if value else 'false')
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()[:120]
        raise MirrorError('unavailable', f'could not set {prop}: {detail}')


def enable_bus() -> dict[str, bool | None]:
    """Ask toolkits to expose accessibility; report what each property was before.

    Toolkits watch ScreenReaderEnabled, not IsEnabled. Setting only the latter
    leaves a tree of application and frame nodes with nothing underneath them,
    which is what #12 was. Apps started before this may still need a restart,
    and Chromium wants --force-renderer-accessibility whatever the bus says.
    """
    before = {}
    for prop in A11Y_PROPS:
        before[prop] = bus_property(prop)
        if before[prop] is None and prop == 'ScreenReaderEnabled':
            continue  # at-spi2-core 2.62.1 has none; IsEnabled alone exposes GTK4 and Chromium (#146, measured)
        set_bus_property(prop, True)
    return before


def ensure_enabled() -> None:
    """Enable the bus once per process, remembering what we switched on.

    Control puts back what control switched on. A bare read has no such
    lifecycle, so without the record an `a11y-find` would enable the bus for
    good and quietly defeat the gating. On failure the flag stays down, so the
    next walk retries.
    """
    global _enabled
    if _enabled:
        return
    with locked('a11y'):
        before = enable_bus()
        _enabled = True
        _restore.update({prop: was for prop, was in before.items() if was is False})


def release_bus() -> None:
    """Put back what a bare read switched on. Idempotent; never raises.

    Skipped while an agent holds control: the grant switched the bus on for its
    own tenure and `control off` is what ends that.
    """
    from .control import read_state
    if not _restore:
        return
    with locked('a11y'):
        if read_state().get('owner') == 'agent':
            return
        for prop in list(_restore):
            try:
                set_bus_property(prop, False)
            except MirrorError:
                pass
            _restore.pop(prop, None)


class _WalkStopped(Exception):
    pass


_walk_budget = ContextVar('a11y_walk_budget', default=None)


def _check_budget():
    budget = _walk_budget.get()
    if budget:
        deadline, cancel = budget
        if time.monotonic() >= deadline or (cancel and cancel.is_set()):
            raise _WalkStopped


def _call(fn, default=None):
    _check_budget()
    try:
        result = fn()
    except Exception:  # GLib.Error from dead or misbehaving apps
        result = default
    _check_budget()
    return result


# What a failed read looks like (#172). libatspi raises for a role only: a name that could not be read
# is '', a child count -1, a child None and a state set just DEFUNCT. None of them may mean "harmless".
UNREADABLE = 'unreadable'


class Missed:
    """The failed reads of one walk, each by its application's index (None: the desktop itself)."""

    def __init__(self, depth=False):
        self.apps, self.app = [], None
        self.cut = False if depth else None
        self.dropped = []       # (application, process id) of a node left out: its state cannot be read


_missed = ContextVar('a11y_missed', default=None)


def _miss():
    missed = _missed.get()
    if missed is not None:
        missed.apps.append(missed.app)


def _read(fn, ok, default=None):
    """fn(), or `default` and a recorded failure when it raises or its answer is not `ok`."""
    _check_budget()
    try:
        value = fn()
        good = ok(value)
    except Exception:  # as in _call
        good = False
    if not good:
        value = default
        _miss()     # before the budget check: a read that timed out may also have used up the walk
    _check_budget()
    return value


_bus = None     # our own connection to the accessibility bus


def _connect(left):
    from gi.repository import Gio, GLib
    stop = Gio.Cancellable()
    timer = threading.Timer(left() / 1000, stop.cancel)
    timer.daemon = True
    timer.start()
    try:
        address = os.environ.get('AT_SPI_BUS_ADDRESS')
        if not address:
            session = Gio.bus_get_sync(Gio.BusType.SESSION, stop)
            session.set_exit_on_close(False)
            address = session.call_sync('org.a11y.Bus', '/org/a11y/bus', 'org.a11y.Bus', 'GetAddress', None,
                                        GLib.VariantType('(s)'), Gio.DBusCallFlags.NO_AUTO_START,
                                        left(), stop).unpack()[0]
        bus = Gio.DBusConnection.new_for_address_sync(
            address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, stop)
    finally:
        timer.cancel()
    bus.set_exit_on_close(False)
    return bus


def _request(acc, interface: str, method: str, args: tuple, reply: str):
    """One call to `acc` straight over D-Bus. Raises when it gets no answer, which libatspi does not."""
    global _bus
    from gi.repository import Gio, GLib
    walk = _walk_budget.get()
    end = min(time.monotonic() + 0.8, walk[0] if walk else math.inf)

    def left():
        return max(1, int(1000 * (end - time.monotonic())))

    if _bus is None or _bus.is_closed():
        _bus = _connect(left)
    return _bus.call_sync(acc.app.bus_name, acc.path, interface, method, GLib.Variant(*args),
                          GLib.VariantType(reply), Gio.DBusCallFlags.NO_AUTO_START, left(), None).get_child_value(0)


def _direct(acc, prop: str) -> str:
    """A text property of `acc`. Raises when it cannot be read."""
    value = _request(acc, 'org.freedesktop.DBus.Properties', 'Get',
                     ('(ss)', ('org.a11y.atspi.Accessible', prop)), '(v)').get_variant()
    if value.get_type_string() != 's':      # (an object path would unpack to a str too)
        raise TypeError(f'{prop} is not text')
    return value.get_string()


def _no_child(acc, i: int) -> bool:
    """Whether the application answers that it has no child there, as Qt WebEngine can despite its count."""
    return _request(acc, 'org.a11y.atspi.Accessible', 'GetChildAtIndex', ('(i)', (i,)),
                    '((so))').unpack()[1] == '/org/a11y/atspi/null'


def _child(acc, i: int):
    """The child, or None. A None that the application did not confirm is recorded as a failed read."""
    # One read to `_read`: the time may run out between the two, and that must still be recorded.
    def get():
        child = acc.get_child_at_index(i)
        return child, child is not None or _no_child(acc, i)
    return _read(get, lambda answer: answer[1], (None, False))[0]


def _text(acc, prop: str) -> str | None:
    """`Name` or `Description`; '' only when the application says so, None when it cannot be read."""
    getter = 'get_name' if prop == 'Name' else 'get_description'
    return _read(lambda: getattr(acc, getter)() or _direct(acc, prop), lambda v: isinstance(v, str))


def _title(acc) -> str | None:
    return _text(acc, 'Name')


def _role(acc) -> str:
    """The role name, or '' when it cannot be read. A role that was read is never ''."""
    return _read(lambda: acc.get_role_name(), lambda r: isinstance(r, str) and r not in ('', 'invalid'), '')


def _state_set(acc, Atspi):
    defunct = getattr(getattr(Atspi, 'StateType', None), 'DEFUNCT', None)
    return _read(lambda: acc.get_state_set(),
                 lambda s: s is None or defunct is None or not s.contains(defunct))


def _pid(acc) -> int | None:
    pid = _call(lambda: acc.get_process_id())
    return pid if type(pid) is int and 0 < pid < 2 ** 31 else None     # (libatspi's failure is an unsigned -1)


def _children(acc, Atspi, stop=None):
    """(index, child) for each showing child."""
    for i in range(_read(lambda: acc.get_child_count(), lambda n: isinstance(n, int) and n >= 0, 0)):
        if stop and stop():
            return
        child = _child(acc, i)
        if child is not None and _showing(child, Atspi):
            yield i, child


# #65: measured default-click names; Chrome/Firefox check boxes offer `check`, not a click name.
DEFAULT_CLICKS = ('doDefault', 'check', 'uncheck')


def _write(seam: str, call):
    """The one place a11y changes an application. Tests stub this."""
    guard.check(f'a11y.act {seam}', 'a11y._write')
    return call()


def _finite(x):
    return type(x) in (int, float) and math.isfinite(x)


LATE = ('a private window appeared during the look, so nothing was returned. This does not show that the element is '
        'absent: try again.')
NO_LIST = ('the list of windows could not be read, so it is unknown which of them are private and nothing was '
           'returned. This does not show that anything is absent: try again.')
LATE_GRACE = 0.5    # seconds the second window list may take after the look's own time is over


def _cut_at(acc) -> None:
    """The depth limit ends the walk at `acc`: record it when there is something below, or that cannot be read.
    Without `Missed(depth=True)` that is not read, and there may be."""
    missed = _missed.get()
    if missed.cut is None:
        missed.cut = True
    elif missed.cut is False:
        missed.cut = _read(lambda: acc.get_child_count(), lambda n: isinstance(n, int) and n >= 0, 1) > 0


class HostVerdict:
    """What Hyprland's window list keeps out of one look (#182).

    Hyprland can know by its class that a window is private; the accessibility tree has no class. Which frame it
    is could only be told by comparing titles, and that would answer a guess at the private one. So the whole
    application is withheld, unless every private window of its process is private by its title alone and as
    many of its frames show that themselves. A process id that cannot be read counts as every process.
    """

    def __init__(self):
        self.windows, self.private, self.apps, self.deadline = None, [], {}, float('inf')
        self.private_frames = {}

    def read(self, timeout) -> None:
        rows = host.windows(timeout=timeout, unmapped=True)
        self.private += [w for w in rows if w.get('private')]
        self.windows = rows

    def of(self, index: str, root) -> str | None:
        """Why this application is withheld, or None. One that is not is judged again by `late`."""
        pid = _pid(root)
        frames = {}
        if self._rows(pid):
            # Every frame: one on another workspace is not showing, and Hyprland lists its window all the same.
            for i in range(_read(lambda: root.get_child_count(), lambda n: isinstance(n, int) and n >= 0, 0)):
                child = _child(root, i)
                if child is not None and (why := privacy.kind('', _title(child) or '')):
                    frames[child] = why
        self.private_frames.update(frames)
        why = self._why(pid, len(frames))
        if why is None:
            self.apps[index] = (pid, len(frames))
        return why

    def late(self) -> dict | None:
        """{application: why} for those let through that a second list withholds; None without both lists."""
        if self.windows is None:
            return None
        try:
            self.read(min(host.PROBE_TIMEOUT, max(LATE_GRACE, self.deadline - time.monotonic())))
        except Exception:
            return None
        return {index: why for index, seen in self.apps.items() if (why := self._why(*seen))}

    def _rows(self, pid) -> list[dict]:
        return [w for w in self.private
                if pid is None or type(w.get('pid')) is not int or w['pid'] <= 0 or w['pid'] == pid]

    def _why(self, pid, frames: int) -> str | None:
        by_title = {}       # one window can be in both lists
        for w in self._rows(pid):
            if not w.get('by_title'):
                return w['private']
            by_title[w.get('address') or id(w)] = w['private']
        return next(iter(by_title.values())) if len(by_title) > frames else None


_admitted_frames = ContextVar('a11y_admitted_frames', default=None)


def _labelled_by(acc, Atspi) -> list[str]:
    rel_type = getattr(getattr(Atspi, 'RelationType', None), 'LABELLED_BY', None)
    admitted = _admitted_frames.get()
    if rel_type is None or not admitted:
        return []
    rels = _call(lambda: acc.get_relation_set())
    if not isinstance(rels, (list, tuple)):
        return []
    labels = []
    for rel in rels:
        if _call(rel.get_relation_type) != rel_type:
            continue
        n = _call(rel.get_n_targets, 0)
        if not isinstance(n, int):
            continue
        for i in range(n):
            target = _call(lambda i=i: rel.get_target(i))
            ancestor = target
            for _ in range(65):
                if ancestor is None or ancestor in admitted:
                    break
                if _closed(_role(ancestor)):
                    ancestor = None
                    break
                ancestor = _call(lambda: ancestor.get_parent())
            if ancestor not in admitted:
                continue
            name = (_call(target.get_name, '') or '')[:120]
            if name:
                labels.append(name)
                if len(labels) >= LABELLED_BY_LIMIT:
                    return labels
    return labels


def _is_password(role: str | None) -> bool:
    return (role or '').lower() == PASSWORD_ROLE


def _closed(role: str) -> bool:
    """Whether neither the text of a control with this role nor anything below it may be read."""
    return not role or _is_password(role)


def _state_names(acc, Atspi) -> list | None:
    state_set = _state_set(acc, Atspi)
    if state_set is None:
        return None
    return [s for s in STATES
            if _call(lambda s=s: state_set.contains(getattr(Atspi.StateType, s.upper().replace('-', '_'))), False)]


def toolkit(app) -> str:
    """'gtk4', 'other' or 'unknown', from an application's root: libatspi answers for no other node.

    GTK4 loses the padding and border of every parent in the positions it reports (#176).
    """
    name = (_call(lambda: app.get_toolkit_name()) or '').strip().lower()
    if name != 'gtk':
        return 'other' if name else 'unknown'       # (libatspi hides a failed read as '')
    major = (_call(lambda: app.get_toolkit_version()) or '').split('.')[0]
    if not (major.isascii() and major.isdigit() and len(major) < 5):       # (int() refuses very long ones)
        return 'unknown'
    return 'gtk4' if int(major) >= 4 else 'other'


class Toolkits:
    """The toolkit of each application in one walk, asked once. Give `roots` the level 0 nodes, by id."""

    def __init__(self):
        self.roots, self._doubtful = {}, {}

    def doubtful(self, node_id: str) -> bool:
        """Whether the position reported for this node may be wrong. An unknown toolkit counts."""
        root = node_id.split('.')[0]
        if root not in self._doubtful:
            self._doubtful[root] = toolkit(self.roots.get(root)) != 'other'
        return self._doubtful[root]

    def flag(self, row: dict, node_id: str) -> None:
        """Say on a returned position that it may be wrong. Set first: asking can use up the time of the walk."""
        row['bounds_approximate'] = True
        if not self.doubtful(node_id):
            del row['bounds_approximate']


def _node(acc, node_id: str, Atspi, value: bool = True, origin=None, role=None) -> dict:
    """`role` is the walk's answer, which also decided whether it went below this node; None reads it here."""
    role = _role(acc) if role is None else role
    row = {'id': node_id, 'role': role, 'name': (_call(acc.get_name, '') or '')[:120]}
    states = _state_names(acc, Atspi)
    if states is not None:
        row['states'] = states
    comp = _call(acc.get_component_iface)
    if comp is not None:
        rect = _call(lambda: comp.get_extents(Atspi.CoordType.WINDOW if origin else Atspi.CoordType.SCREEN))
        if rect is not None and rect.width > 0 and rect.height > 0:
            x, y = origin['at'] if origin else (0, 0)
            row['bounds'] = [x + rect.x, y + rect.y, rect.width, rect.height]
            if origin:
                row['window'] = origin['address']
            else:
                row['bounds_space'] = 'toolkit'
    action = _call(acc.get_action_iface)
    if action is not None:
        row['actions'] = [_call(lambda i=i: action.get_action_name(i), '') for i in range(_call(action.get_n_actions, 0))]
    if _closed(role):
        row['withheld'] = 'password' if role else UNREADABLE
        return row
    text = _call(acc.get_text_iface)
    if text is not None:
        count = _call(text.get_character_count, 0)
        if count:
            row['text'] = _call(lambda: text.get_text(0, min(count, 120)), '')
        caret = _call(lambda: text.get_caret_offset())
        if type(caret) is int and caret >= 0:
            row['caret'] = caret
    labels = _labelled_by(acc, Atspi)
    if labels:
        row['labelled_by'] = labels
    if value and (v := _call(acc.get_value_iface)) is not None:
        current = _call(v.get_current_value)
        if _finite(current):
            lo, hi, step = (_call(f) for f in (v.get_minimum_value, v.get_maximum_value, v.get_minimum_increment))
            row['value'] = [current] + [x if _finite(x) else None for x in (lo, hi, step)]
    return row


def _showing(acc, Atspi) -> bool:
    state_set = _state_set(acc, Atspi)
    if state_set is None:
        missed = _missed.get()
        if missed is not None:
            missed.dropped.append((missed.app, _pid(acc)))
        return False
    return _call(lambda: state_set.contains(Atspi.StateType.SHOWING), True)


def _resolve_role(Atspi, role: str):
    role_enum = getattr(Atspi, 'Role', None)
    if role_enum is None:
        return None
    want = role.lower()
    get_name = getattr(Atspi, 'role_get_name', None)
    attr = want.upper().replace(' ', '_').replace('-', '_')
    direct = getattr(role_enum, attr, None)
    if direct is not None:
        if callable(get_name):
            rname = _call(lambda: get_name(direct))
            if isinstance(rname, str) and rname.lower() == want:
                return direct
            if not isinstance(rname, str):
                return None
        else:
            return direct
    if not callable(get_name):
        return None
    for name in dir(role_enum):
        if not name.isupper():
            continue
        val = getattr(role_enum, name, None)
        if val is None:
            continue
        rname = _call(lambda v=val: get_name(v))
        if isinstance(rname, str) and rname.lower() == want:
            return val
    return None


def _build_match_rule(Atspi, role: str | None):
    match_rule_cls = getattr(Atspi, 'MatchRule', None)
    state_set_cls = getattr(Atspi, 'StateSet', None)
    match_type = getattr(Atspi, 'CollectionMatchType', None)
    sort_order = getattr(Atspi, 'CollectionSortOrder', None)
    state_type = getattr(Atspi, 'StateType', None)
    if not all((match_rule_cls, state_set_cls, match_type, sort_order, state_type)):
        return None
    showing = getattr(state_type, 'SHOWING', None)
    match_all = getattr(match_type, 'ALL', None)
    match_any = getattr(match_type, 'ANY', None)
    if showing is None or match_all is None or match_any is None:
        return None
    if role is not None:
        role_val = _resolve_role(Atspi, role)
        if role_val is None:
            return None
        roles, role_match = [role_val], match_any
    else:
        roles, role_match = [], match_all
    states = _call(lambda: state_set_cls.new([showing]))
    if states is None:
        return None
    return _call(lambda: match_rule_cls.new(
        states, match_all,
        {}, match_all,
        roles, role_match,
        [], match_all,
        False,
    ))


def _query_collection(container, rule, Atspi, count: int):
    col = _call(container.get_collection_iface)
    if col is None:
        return None
    sort_order = getattr(getattr(Atspi, 'CollectionSortOrder', None), 'CANONICAL', None)
    if sort_order is None:
        return None
    found = _call(lambda: col.get_matches(rule, sort_order, count, True))
    if not isinstance(found, list):
        return None
    if len(found) >= count:
        _missed.get().cut = True    # there may be more
    return found


def _path_from(acc, stop, max_steps: int, Atspi):
    parts = []
    chain = []
    cur = acc
    while cur is not None and cur != stop:
        if len(parts) >= max_steps:
            _missed.get().cut = True
            return None
        idx = _read(lambda: cur.get_index_in_parent(), lambda n: isinstance(n, int) and n >= 0, -1)
        if idx < 0:
            return None
        parts.append(idx)
        chain.append(cur)
        cur = _read(lambda: cur.get_parent(), lambda p: p is not None)
    if any(_closed(_role(parent)) for parent in chain[1:]):
        return None
    if cur != stop:
        return None
    parts.reverse()
    chain.reverse()
    return parts, chain


def _app_matches(raw, remaining, root, depth, Atspi, vetted):
    for m in raw[:remaining]:
        _check_budget()
        path = _path_from(m, root, depth, Atspi)
        if path is None:
            continue
        parts, chain = path
        if len(parts) >= 2 and chain[0] == vetted.get(parts[0]) and all(
                _showing(n, Atspi) for n in chain[1:]):
            yield parts, m


def _first_showing_child(acc, Atspi):
    return next(_children(acc, Atspi), None)


def _shows_a_window(acc, Atspi) -> bool:
    """Whether a withheld application has a window to keep back. Yes when that cannot be read."""
    own = Missed()
    token = _missed.set(own)
    try:
        return _first_showing_child(acc, Atspi) is not None or bool(own.apps or own.dropped)
    finally:
        _missed.reset(token)


def _walk_subtree(node_id: str, acc, level: int, origin, depth: int, Atspi, budget: list[int]):
    if level >= depth:
        return
    stack = [(f'{node_id}.{i}', child, level + 1, origin) for i, child in _children(acc, Atspi)][::-1]
    while stack:
        _check_budget()
        cid, cur, cur_level, cur_origin = stack.pop()
        budget[0] += 1
        if budget[0] > VISIT_CAP:
            return
        role = _role(cur)
        yield cid, cur, cur_level, Atspi, None, cur_origin, role
        if cur_level < depth and not _closed(role):
            stack.extend([(f'{cid}.{i}', child, cur_level + 1, cur_origin)
                          for i, child in _children(cur, Atspi)][::-1])
        elif cur_level >= depth and not _closed(role):
            _cut_at(cur)


def _walk(app: str | None, depth: int, enable: bool = True, deadline=None, cancel=None, *,
          role: str | None = None, use_collection: bool = False, skip_children=None, stop=None, missed=None,
          verdict: HostVerdict | None = None):
    """Yield showing nodes depth-first with their privacy verdict, matched window and role ('': unreadable).

    `missed` collects the failed reads. Whoever returns what it reads passes `verdict`, and asks it for `late`
    when its loop has ended. The input gate and the capture's password check protect and return nothing: they
    must see into a window that only Hyprland knows is private.
    """
    deadline = time.monotonic() + 5 if deadline is None else deadline
    Atspi = _atspi()
    # enable_bus writes org.a11y.Status over busctl. A caller that promises
    # to only observe -- the index -- must be able to decline that.
    # Control already enables this when the agent takes over; this is the
    # fallback for a bare CLI read, and it is worth one subprocess per process
    # rather than one per walk.
    if enable:
        ensure_enabled()
    admitted = set()
    frame_token = _admitted_frames.set(admitted)
    token = _walk_budget.set((deadline, cancel))
    missed = Missed() if missed is None else missed
    missed_token = _missed.set(missed)
    try:
        _check_budget()
        Atspi.set_timeout(max(1, min(1000, int(1000 * (deadline - time.monotonic())))), -1)
        if verdict is None:
            windows = _call(lambda: host.windows(timeout=deadline - time.monotonic()), [])
        else:
            verdict.deadline = deadline
            _call(lambda: verdict.read(deadline - time.monotonic()))
            if verdict.windows is None:
                return
            windows = [w for w in verdict.windows if w.get('mapped', True)]
        desktop = Atspi.get_desktop(0)
        budget = [0]
        yield from _walk_desktop(desktop, Atspi, windows, app, depth, budget,
                                 role=role, use_collection=use_collection, admitted=admitted,
                                 skip_children=skip_children, stop=stop, missed=missed, verdict=verdict)
        if budget[0] > VISIT_CAP:
            missed.cut = True       # what is left was not looked at, as below the depth limit
    finally:
        _missed.reset(missed_token)
        _admitted_frames.reset(frame_token)
        _walk_budget.reset(token)
        # libatspi exposes only a setter. These are its documented defaults.
        Atspi.set_timeout(800, 15000)


def _walk_desktop(desktop, Atspi, windows, app, depth, budget, *, admitted,
                  role: str | None = None, use_collection: bool = False, skip_children=None, stop=None, missed,
                  verdict=None):
    rule = _build_match_rule(Atspi, role) if use_collection else None
    for index in range(_read(lambda: desktop.get_child_count(), lambda n: isinstance(n, int) and n >= 0, 0)):
        admitted.clear()
        missed.app = str(index)
        root = _child(desktop, index)
        if root is None:
            continue
        root_name = _title(root)
        if root_name is None:
            # It may be a password manager, or the application asked for: say so, and look no further.
            yield str(index), root, 0, Atspi, UNREADABLE, None, ''
            continue
        if app and app.lower() not in root_name.lower():
            continue
        # #20: an application node's name plays the part of a window class, so
        # 1Password or gcr-prompter is refused whole. A frame's name plays the
        # part of a title, and is checked per frame below -- one Google Chrome
        # node carries a frame per window, so refusing the application because
        # one window is a bank would remove every Chrome window from the tree.
        app_withheld = privacy.kind(root_name, '') or (verdict.of(str(index), root) if verdict else None)
        if rule is None:
            stack = [(str(index), root, 0, None)]
            while stack:
                if stop and stop():
                    return
                _check_budget()
                node_id, acc, level, origin = stack.pop()
                budget[0] += 1
                if budget[0] > VISIT_CAP:
                    return
                withheld = app_withheld if level == 0 else None
                if withheld is None and level == 1:
                    title = _title(acc)
                    withheld = UNREADABLE if title is None else privacy.kind(root_name, title)
                    if verdict:
                        withheld = withheld or verdict.private_frames.get(acc)
                    if not withheld:
                        pid = _call(root.get_process_id)
                        matches = [w for w in windows if pid and w.get('pid') == pid and
                                   not w.get('private') and w.get('title') == title]
                        origin = matches[0] if len(matches) == 1 else None
                role_name = '' if withheld == UNREADABLE else _role(acc)
                if level == 1 and not withheld and not _closed(role_name):
                    admitted.add(acc)
                yield node_id, acc, level, Atspi, withheld, origin, role_name
                if withheld or (skip_children and node_id in skip_children) or _closed(role_name):
                    continue  # yielded as a fact, never descended into
                if level < depth:
                    # (`stop` ends the children early; the check at the top of this loop then ends the walk)
                    stack.extend([(f'{node_id}.{i}', child, level + 1, origin)
                                  for i, child in _children(acc, Atspi, stop)][::-1])
                else:
                    _cut_at(acc)
            continue

        _check_budget()
        budget[0] += 1
        if budget[0] > VISIT_CAP:
            return
        role_name = _role(root)
        yield str(index), root, 0, Atspi, app_withheld, None, role_name
        if app_withheld or depth < 1 or _closed(role_name):
            continue

        frames = []
        pid = None
        pid_fetched = False
        for i, frame in _children(root, Atspi):
            title = _title(frame)
            withheld = UNREADABLE if title is None else privacy.kind(root_name, title)
            if verdict:
                withheld = withheld or verdict.private_frames.get(frame)
            origin = None
            role_name = '' if withheld == UNREADABLE else _role(frame)
            if not withheld:
                if not _closed(role_name):
                    admitted.add(frame)
                if not pid_fetched:
                    pid = _call(root.get_process_id)
                    pid_fetched = True
                matches = [w for w in windows if pid and w.get('pid') == pid and
                           not w.get('private') and w.get('title') == title]
                origin = matches[0] if len(matches) == 1 else None
            frames.append((i, frame, withheld, origin, role_name))

        app_matches = None
        if frames and depth >= 2 and not any(w for _, _, w, _, _ in frames):
            remaining = VISIT_CAP - budget[0]
            raw = _query_collection(root, rule, Atspi, remaining) if remaining > 0 else None
            if raw is not None:
                vetted = {fi: frame for fi, frame, _, _, _ in frames}
                app_matches = _app_matches(raw, remaining, root, depth, Atspi, vetted)
                candidate = None

        for fi, frame, withheld, origin, role_name in frames:
            _check_budget()
            budget[0] += 1
            if budget[0] > VISIT_CAP:
                return
            frame_id = f'{index}.{fi}'
            yield frame_id, frame, 1, Atspi, withheld, origin, role_name
            if withheld or depth < 2 or _closed(role_name):
                continue
            if app_matches is not None:
                yielded = False
                while True:
                    if candidate is None:
                        candidate = next(app_matches, None)
                    if candidate is None or candidate[0][0] > fi:
                        break
                    parts, m = candidate
                    candidate = None
                    if parts[0] != fi:
                        continue
                    budget[0] += 1
                    if budget[0] > VISIT_CAP:
                        return
                    yielded = True
                    nid = f'{index}.' + '.'.join(str(p) for p in parts)
                    yield nid, m, len(parts), Atspi, None, origin, _role(m)
                if not yielded:
                    first = _first_showing_child(frame, Atspi)
                    if first is not None:
                        budget[0] += 1
                        if budget[0] > VISIT_CAP:
                            return
                        yield f'{frame_id}.{first[0]}', first[1], 2, Atspi, None, origin, _role(first[1])
            else:
                remaining = VISIT_CAP - budget[0]
                raw = _query_collection(frame, rule, Atspi, remaining) if remaining > 0 else None
                if raw is not None:
                    yielded = False
                    for m in raw[:remaining]:
                        _check_budget()
                        res = _path_from(m, frame, depth - 1, Atspi)
                        if res is None:
                            continue
                        parts, chain = res
                        if not parts or not all(_showing(n, Atspi) for n in chain):
                            continue
                        budget[0] += 1
                        if budget[0] > VISIT_CAP:
                            return
                        yielded = True
                        nid = f'{frame_id}.' + '.'.join(str(p) for p in parts)
                        yield nid, m, 1 + len(parts), Atspi, None, origin, _role(m)
                    if not yielded:
                        first = _first_showing_child(frame, Atspi)
                        if first is not None:
                            budget[0] += 1
                            if budget[0] > VISIT_CAP:
                                return
                            yield f'{frame_id}.{first[0]}', first[1], 2, Atspi, None, origin, _role(first[1])
                else:
                    yield from _walk_subtree(frame_id, frame, 1, origin, depth, Atspi, budget)
                    if budget[0] > VISIT_CAP:
                        return


CONTENT_DEPTH = 2  # an app holds a frame holds content; depth 2 is the first real node


def _actionable(row: dict, level: int) -> bool:
    """Whether this node is something a caller could find or act on.

    Depth alone used to answer this (#33), which made a tree of anonymous
    `grouping` nodes -- what GTK4 exposes for gnome-text-editor: 24 nodes, not
    one of them named -- report `content: true`. A caller then trusts the tree
    and finds nothing to target. A node counts when it carries a name to match
    on, an action to invoke, or text to read.
    """
    return level >= CONTENT_DEPTH and bool(row.get('name') or row.get('actions') or row.get('text') or row.get('value'))


NOTHING_ACTIONABLE = ('this desktop exposed a tree with no named or actionable nodes under any '
                      'window: nothing here can be matched by name or acted on, so use screenshot. '
                      'GTK4 applications often expose only anonymous groupings this way.')
NO_CONTENT = ('this desktop exposed no accessibility content: every node was an '
              'application or a window frame, with no controls under them. An empty '
              'result here means the tree is unavailable, NOT that the screen is '
              'empty -- use screenshot instead. Chromium and Electron only expose '
              'content when launched with --force-renderer-accessibility.')


def _coverage(visited: int, deep: bool, truncated: bool, actionable: bool | None = None) -> dict:
    """What the walk saw, so an empty result is not read as an empty screen.

    The counts come from the traversal that already runs -- no second walk and
    no extra AT-SPI calls. `content` reports whether anything actionable was
    found, not merely whether the walk went deep (#33); `deep` still separates
    "only applications and frames" from "nodes underneath, but none usable",
    because those two want different advice.
    """
    if actionable is None:
        actionable = deep
    coverage = {'visited': visited, 'content': actionable}
    if not actionable and not truncated:
        coverage['note'] = NOTHING_ACTIONABLE if deep else NO_CONTENT
    return coverage


def tree(app: str | None = None, depth: int = 12, max_nodes: int = 400,
         enable: bool = True, *, deadline=None, cancel=None) -> dict:
    nodes, truncated, visited, deep, actionable = [], False, 0, False, False
    missed, toolkits, verdict = Missed(), Toolkits(), HostVerdict()
    try:
        for node_id, acc, level, Atspi, withheld, origin, role in _walk(
                app, depth, enable, deadline=deadline, cancel=cancel, missed=missed, verdict=verdict):
            visited += 1
            deep = deep or level >= CONTENT_DEPTH
            if withheld:
                # The fact, never the name: a frame's name is the sensitive part.
                # _node() is not called at all, so no text or bounds are read.
                nodes.append({'id': node_id, 'role': role, 'withheld': withheld, 'depth': level})
                continue
            if level == 0:
                toolkits.roots[node_id] = acc
            row = _node(acc, node_id, Atspi, origin=origin, role=role)
            actionable = actionable or _actionable(row, level)
            if level and not row['name'] and row['role'] in QUIET_ROLES and 'text' not in row and 'value' not in row:
                continue
            if len(nodes) >= max_nodes:
                truncated = True
                break
            row['depth'] = level
            nodes.append(row)
            if 'bounds' in row:
                toolkits.flag(row, node_id)
    except _WalkStopped:
        truncated = True
    late = verdict.late()
    if late is None:
        return {'nodes': [], 'truncated': truncated, 'visited': 0, 'content': False, UNREADABLE: 1, 'note': NO_LIST}
    if late:
        nodes = ([n for n in nodes if n['id'].split('.')[0] not in late]
                 + [{'id': index, 'role': 'application', 'withheld': why, 'depth': 0} for index, why in late.items()])
    return {'nodes': nodes, 'truncated': truncated,
            **_coverage(visited, deep, truncated, actionable),
            **({UNREADABLE: len(missed.apps)} if missed.apps else {})}


INTERACTIVE_ROLES = {'push button', 'button', 'toggle button', 'check box', 'radio button', 'link',
                     'entry', 'text', 'combo box', 'menu item', 'page tab', 'list item', 'slider', 'spin button'}


def interactive_in(rect, deadline, *, window=None):
    x, y, w, h = rect
    visible = host.visible_workspaces()
    marks, owners, toolkits, verdict = [], [], Toolkits(), HostVerdict()
    try:
        for node_id, acc, level, Atspi, withheld, win, role in _walk(None, 64, enable=False, deadline=deadline,
                                                                     verdict=verdict):
            if level == 0:
                toolkits.roots[node_id] = acc
            if withheld or not win or privacy.of(win) or str(win.get('workspace')) not in visible:
                continue
            if window is not None and win['address'] != window:
                continue
            if _closed(role) or role not in INTERACTIVE_ROLES:
                continue
            bounds = _call(lambda: acc.get_component_iface().get_extents(Atspi.CoordType.WINDOW))
            if not bounds or bounds.width <= 0 or bounds.height <= 0:
                continue
            left, top = win['at'][0] + bounds.x, win['at'][1] + bounds.y
            bw, bh = bounds.width, bounds.height
            inside = max(0, min(x+w, left+bw) - max(x, left)) * max(0, min(y+h, top+bh) - max(y, top))
            if 2 * inside >= bw * bh:
                marks.append(dict(box=[left, top, bw, bh], address=win['address'], role=role,
                                  name=(_call(acc.get_name, '') or '')[:80]))
                owners.append(node_id.split('.')[0])
                toolkits.flag(marks[-1], node_id)
    except _WalkStopped:
        pass
    late = verdict.late()
    if late is None:
        raise MirrorError('unavailable', NO_LIST)
    marks = [mark for mark, app in zip(marks, owners) if app not in late]
    return sorted(marks, key=lambda m: (m['box'][1], m['box'][0]))[:200]


def find(name: str | None = None, role: str | None = None, app: str | None = None, limit: int = 20,
         *, deadline=None, cancel=None, enable: bool = True, check_names: bool = False) -> dict:
    """`check_names`: a control whose name cannot be read counts as a failed read, not as a control without one."""
    if not name and not role:
        raise ValueError('give name and/or role')
    matches, visited, deep = [], 0, False
    kept_out: list[str] = []
    # Per application, so an empty result can say which ones had nothing to
    # match rather than implying the element is absent. Keyed by the walk's own
    # root index; one get_name per application, not per node.
    apps: dict[str, list] = {}
    truncated = False
    missed, toolkits, verdict = Missed(depth=check_names), Toolkits(), HostVerdict()
    try:
        for node_id, acc, level, Atspi, withheld, origin, node_role in _walk(
                app, 64, enable=enable, deadline=deadline, cancel=cancel, role=role, use_collection=True,
                missed=missed, verdict=verdict):
            visited += 1
            deep = deep or level >= CONTENT_DEPTH
            if withheld:
                # (UNREADABLE is in `missed`.) A polkit agent in the background keeps nothing back.
                if withheld != UNREADABLE and (level or _shows_a_window(acc, Atspi)):
                    kept_out.append(withheld)
                continue
            root = node_id.split('.')[0]
            if level == 0:
                apps[root] = [(_call(acc.get_name, '') or '?')[:40], False]
                toolkits.roots[root] = acc
            elif level >= CONTENT_DEPTH and root in apps:
                apps[root][1] = True
            if name and name.lower() not in ((_title(acc) if check_names else _call(acc.get_name)) or '').lower():
                continue
            if role and role.lower() != node_role.lower():
                continue
            matches.append(_node(acc, node_id, Atspi, origin=origin, role=node_role))
            if 'bounds' in matches[-1]:
                toolkits.flag(matches[-1], node_id)
            if len(matches) >= limit:
                break
    except _WalkStopped:
        truncated = True
    late = verdict.late()
    # Neither reply says how far the look came: a match ends it early, so that would tell a right guess from a wrong one.
    if late is None:
        return {'nodes': [], 'content': False, UNREADABLE: 1, 'note': NO_LIST}
    if late:
        # Not the public matches either: a match in the withheld application used up `limit` before it was dropped.
        return {'nodes': [], 'content': True, 'withheld': 1, 'note': LATE}
    cut = missed.cut and not matches
    # Only for the caller that wants proof of absence: a wait for something to appear goes on beside a very deep page.
    truncated = truncated or (cut and check_names)
    coverage = _coverage(visited, deep, truncated)
    if truncated:
        coverage['truncated'] = True
    if kept_out:
        coverage['withheld'] = len(kept_out)
    if missed.apps:
        coverage[UNREADABLE] = len(missed.apps)
    if matches:
        # A match proves the tree is usable, so the no-content note must not
        # fire. It could: this loop breaks at `limit`, so `deep` only reflects
        # what was walked before the break -- `--role frame --limit 2` stops at
        # depth 1 and looked like a desktop exposing nothing.
        coverage.pop('note', None)
    elif missed.apps:
        coverage['note'] = ('no match, but an application did not answer some of the questions, so parts of the '
                            'desktop were not looked at. This does not show that the element is absent: try again.')
    elif kept_out:
        # Different from "this desktop exposes nothing" (#18): here something
        # WAS there and was deliberately not looked at, which changes what an
        # agent should do next.
        kinds = ", ".join(sorted(set(kept_out)))
        coverage['note'] = (f'no match, and {len(kept_out)} window(s) were not looked at '
                            f'because of what they are ({kinds}). The element may well be '
                            'inside one of those. Ask the user to close it, or work from a '
                            'screenshot of a region that excludes it.')
    elif cut:
        coverage['note'] = ('no match, but the search stopped at its size or depth limit, so parts of the desktop were '
                            'not looked at. This does not show that the element is absent: name the app, or use '
                            'screenshot.')
    elif not truncated:
        coverage.setdefault('note', _why_empty(apps))
    return {'nodes': matches, **coverage}


def look(query: dict, *, absent: bool = False, **kwargs) -> dict:
    """`find` for a yes or no. After a failed read it looks once more: a control that vanished during the walk
    is one too, and is what a wait for its absence is about. A caller must not take `unreadable` as a no."""
    if absent:
        kwargs['check_names'] = True
    found = find(**query, limit=1, **kwargs)
    if not found['nodes'] and found.get(UNREADABLE) and not found.get('truncated'):
        found = find(**query, limit=1, **kwargs)
    return found


def _why_empty(apps: dict[str, list]) -> str:
    """Why a find came back empty, when the desktop as a whole has a tree.

    _coverage only speaks when NOTHING anywhere exposed content. The commoner
    case is a desktop where some applications do and the ones being asked about
    do not -- and there the bare empty list reads as "the element is not there",
    which is the wrong conclusion and the one #13 is about.
    """
    silent = [name for name, has in apps.values() if not has]
    if not silent:
        return ('no match, and every application walked did expose content, so '
                'the element is genuinely not there right now.')
    return (f'no match. Of {len(apps)} applications walked, {len(silent)} exposed no '
            f'content at all and so could not match anything: '
            f'{", ".join(sorted(silent))}. That is not the same as the element '
            f'being absent -- use screenshot for those. Chromium and Electron '
            f'expose content only when launched with '
            f'--force-renderer-accessibility (#13).')


def resolve(node_id: str):
    Atspi = _atspi()
    parts = node_id.split('.') if isinstance(node_id, str) else []
    if not parts or not all(p.isdigit() for p in parts):
        raise ValueError('node must be an id from a11y_tree or a11y_find')
    verdict = HostVerdict()
    try:
        verdict.read(host.PROBE_TIMEOUT)
    except Exception:
        raise MirrorError('unavailable', NO_LIST) from None
    acc = Atspi.get_desktop(0)
    # #20: re-checked here, not only during the walk. Without this an id taken
    # a moment before a window became sensitive still resolves, and act() would
    # reach inside it. Part 0 is the application, part 1 its window.
    app_name = ''
    for depth, part in enumerate(parts):
        acc = _call(lambda: acc.get_child_at_index(int(part)))
        if acc is None:
            raise MirrorError('stale_node', 'the element is gone; read the tree again')
        name = _title(acc) if depth < 2 else ''
        inside = depth < len(parts) - 1
        role = _role(acc) if inside else None
        if name is None or role == '':
            raise MirrorError('unavailable', 'the application did not say what the element is inside, so it was '
                                             'not read and nothing was done; try again')
        refused = None
        if depth == 0:
            app_name = name
        if depth < 2:
            refused = privacy.kind(app_name, name)
        if depth == 0:
            refused = refused or verdict.of(part, acc)
        elif depth == 1:
            refused = refused or verdict.private_frames.get(acc)
        if inside and _is_password(role):
            refused = refused or 'a password field'
        if refused:
            raise _inside_private(refused)
    late = verdict.late()
    if late is None:
        raise MirrorError('unavailable', NO_LIST)
    if late:
        raise _inside_private(next(iter(late.values())))
    return acc, Atspi


def _inside_private(what: str) -> MirrorError:
    return MirrorError('sensitive', f'that element is inside {what}, so it was not read and cannot be acted on.')


def _has(acc, Atspi, state: str) -> bool:
    state_set = _state_set(acc, Atspi)
    flag = getattr(getattr(Atspi, 'StateType', None), state, None)
    return bool(state_set is not None and flag is not None and _call(lambda: state_set.contains(flag), False))


DIALOG_PARENTS = 12     # how far up a control looks for its dialog
DIALOG_NODES = 200      # how much of that dialog is read for its labels
DIALOG_TEXT = 500


def risk_facts(acc, Atspi) -> dict:
    """What the risk rules (#144) read about one control: role, names, its dialog's text.

    For the rules and for the owner's question only. Read even while observation
    is paused, and never returned to the agent. `unread`: one of the reads failed,
    so the facts say less than the screen does and the rules must ask.
    """
    missed = Missed()
    token = _missed.set(missed)
    try:
        role, name, description = _role(acc), _title(acc) or '', _text(acc, 'Description') or ''
        text, parent = '', acc
        for _ in range(DIALOG_PARENTS):
            parent = _read(lambda: parent.get_parent(), lambda p: p is not None)
            parent_role = _role(parent) if parent is not None else 'application'
            if parent_role in ('application', 'desktop frame'):
                break
            if parent_role in ('dialog', 'alert'):
                # Toolkits nest a dialog's labels under fillers, so its labels are read at any depth.
                parts, stack, seen = [_title(parent) or ''], [parent], 0
                while stack and seen < DIALOG_NODES:
                    node = stack.pop()
                    seen += 1
                    node_role = parent_role if node is parent else _role(node)
                    if _closed(node_role):
                        continue
                    if node_role == 'label':
                        parts.append(_title(node) or '')
                    count = _read(lambda: node.get_child_count(), lambda n: isinstance(n, int) and n >= 0, 0)
                    stack.extend(reversed([c for c in (_child(node, i) for i in range(min(count, 50)))
                                           if c is not None]))
                text = ' '.join(p for p in parts if p)[:DIALOG_TEXT]
                break
        multi_line = _has(acc, Atspi, 'MULTI_LINE')
        editable = _has(acc, Atspi, 'EDITABLE')
    finally:
        _missed.reset(token)
    return {'role': role, 'names': [name] + ([description] if description else []),
            'dialog_text': text, 'multi_line': multi_line, 'editable': editable, 'unread': bool(missed.apps)}


def focused(window: str) -> dict | None:
    """The focused element of the application that owns `window`, for the risk rules; None when unknown.

    None: no such window, accessibility off, a sensitive application, no focused
    element, or more than one. Many applications never report focus, so typing
    does not ask then (#144). A failed read in that application is not the same
    as "no focus": it gives a row with `unread` and no identity (#172). So does a
    search that stopped at its time, size or depth limit: the focus may be in the
    part nobody looked at. Time that runs out after this application's part does not count (#182).
    """
    from . import host
    missed, others = Missed(depth=True), set()
    unread = {'role': '', 'names': [''], 'dialog_text': '', 'multi_line': False, 'unread': True, 'identity': None}

    def failed():
        return any(app not in others for app in missed.apps)

    try:
        pid = next((w.get('pid') for w in host.windows() if w.get('address') == window), None)
        if type(pid) is not int:
            return None
        skip, frames, found, mine = set(), {}, [], None
        try:
            for node_id, acc, level, Atspi, withheld, _origin, _role_name in _walk(
                    None, 64, enable=False, skip_children=skip, missed=missed):
                if level == 0:
                    owner = _pid(acc)
                    if owner == pid:
                        mine = node_id
                    elif owner is not None:
                        others.add(node_id)
                    if withheld or owner != pid:
                        skip.add(node_id)
                    if owner is None:
                        _miss()     # it may be the one that has the focus
                elif withheld:
                    continue
                elif level == 1:
                    frames[node_id] = _has(acc, Atspi, 'ACTIVE')
                elif _has(acc, Atspi, 'FOCUSED'):
                    found.append((node_id, acc, Atspi))
        except _WalkStopped:
            if mine is None or missed.app == mine:
                raise       # before this application was searched to its end
            Atspi = _atspi()
            token = _walk_budget.set((time.monotonic() + LATE_GRACE, None))
            try:
                Atspi.set_timeout(int(1000 * LATE_GRACE), int(1000 * LATE_GRACE))
                desktop, first = Atspi.get_desktop(0), int(missed.app)
                count = _read(desktop.get_child_count, lambda n: type(n) is int and n > first)
                if count is None:
                    return unread
                for index in range(first, count):
                    if _pid(_child(desktop, index)) in (None, pid):
                        return unread       # one process can register twice
                    others.add(str(index))
            finally:
                _walk_budget.reset(token)
                Atspi.set_timeout(800, 15000)
        if failed() or missed.cut:
            return unread
        # A toolkit that marks its active frame narrows the choice; one that does not must have one focus.
        if any(frames.values()):
            found = [f for f in found if frames.get('.'.join(f[0].split('.')[:2]))]
        if len(found) != 1:
            return None
        node_id, acc, Atspi = found[0]
        # The identity is the application and the index path, so twins with one name are still two,
        # plus role and name, so an element swapped in at the same place is not taken for the old one, and
        # whether all of it could be read: a yes to an unknown risk is not a yes to a known one.
        facts = risk_facts(acc, Atspi)
        return {**facts, 'identity': (pid, node_id, facts['role'], facts['names'][0], facts['unread'])}
    except _WalkStopped:
        return unread
    except (MirrorError, RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None


def _full_text(acc):
    """The whole text, or None when it cannot be read (never '' by default)."""
    text = _call(acc.get_text_iface)
    # An explicit end offset: GTK4 returns nothing for get_text(0, -1) (#65, live).
    count = None if text is None else _call(text.get_character_count)
    return None if count is None else _call(lambda: text.get_text(0, count))


def _states(acc, node_id: str, Atspi) -> list:
    return _state_names(acc, Atspi) or []


def act(node_id: str, action: str, text: str | None = None, expect: dict | None = None,
        timeout: float | None = None, value=None, *, recheck=None, can_observe=None, confirm=None, on_target_pid=None) -> dict:
    """`confirm(what)` asks the owner before a risky write (#144); it returns on yes and raises on no."""
    from . import atspi_events, risk, wait

    def write(seam, call):
        if recheck is not None:
            recheck()
        return _write(seam, call)

    # Before any write: a bad timeout found afterwards reports an error for an
    # action that already landed, and the retry does it twice.
    timeout = wait._timeout(timeout, default=1.0)
    if action == 'set_value' and not _finite(value):
        raise ValueError('set_value needs a finite number value')
    acc, Atspi = resolve(node_id)
    if expect:
        changed = [key for key, getter in (('role', acc.get_role_name), ('name', acc.get_name))
                   if key in expect and (_call(getter, '') or '')[:120] != expect[key]]
        # The name was read after the second window list: a guess gets no answer if the window is private by now.
        if resolve(node_id)[0] != acc:
            raise MirrorError('stale_node', 'the element changed; read the tree again')
        if changed:
            raise MirrorError('stale_node', f'{changed[0]} changed; read the tree again')
    # The gate, before the first write. `focus` changes nothing, so it never asks.
    if confirm is not None and action != 'focus':
        facts = risk_facts(acc, Atspi)
        if action == 'set_text' and _is_password(facts['role']):
            rule, reason = 'password', 'This sets the text of a password field.'
        else:
            reason = risk.press_reason(facts['names'], facts['dialog_text'])
            rule = 'name' if any(risk.risky(n) for n in facts['names']) else 'dialog'
        if not reason and facts['unread']:
            rule, reason = 'unread', risk.UNREAD
        if reason:
            confirm({'rule': rule, 'role': facts['role'], 'name': facts['names'][0], 'reason': reason})
            # The answer took time: act on what is there now, and only if it is still the same control.
            if resolve(node_id)[0] != acc:
                raise MirrorError('stale_node', 'the element changed while the question was open; read the tree again')
            again = risk_facts(acc, Atspi)
            if any(again[k] != facts[k] for k in ('role', 'unread')) or again['names'][0] != facts['names'][0]:
                raise MirrorError('stale_node', 'the element changed while the question was open; '
                                                'read the tree again')

    def observe():
        return can_observe is None or can_observe()

    if on_target_pid is not None:
        on_target_pid(_call(lambda: acc.get_process_id()))
    tracing = observe()
    role = _role(acc) if tracing else ''
    states_before = _states(acc, node_id, Atspi) if tracing else []
    cursor = subscribed_pid = None
    try:
        try:
            if action == 'set_value':
                return _set_value(acc, node_id, role, states_before, value, Atspi, timeout, write, observe)
            if action == 'select':
                return _select(acc, node_id, Atspi, timeout, write, observe)
            if action == 'focus':
                comp = acc.get_component_iface()
                if comp is None or not write('grab_focus', comp.grab_focus):
                    raise MirrorError('unsupported', 'element cannot take focus')
            elif action == 'set_text':
                if not isinstance(text, str):
                    raise MirrorError('unsupported', 'set_text needs text')
                editable = acc.get_editable_text_iface()
                if editable is None:
                    # Chromium reports the `editable` state without implementing the
                    # interface, so the old message blamed the caller's arguments for
                    # something they could not fix by passing them again (#36).
                    raise MirrorError('unsupported',
                                      'this element does not expose AT-SPI EditableText, so its text '
                                      'cannot be set directly (Chromium reports the editable state '
                                      'without the interface). Use a11y_act focus on it, then send '
                                      'keystrokes with input.')
                if not write('set_text', lambda: editable.set_text_contents(text)):
                    raise MirrorError('unavailable', 'the application refused the text')
            else:
                iface = acc.get_action_iface()
                names = [iface.get_action_name(i) for i in range(iface.get_n_actions())] if iface else []
                wanted = ('click', 'press', 'activate', 'jump', *DEFAULT_CLICKS) if action == 'click' else (action,)
                index = next((names.index(w) for w in wanted if w in names), None)
                if index is None:
                    raise MirrorError('unsupported', f'element actions are {names}')
                if tracing and observe() and atspi_events.RECORDER.available:
                    pid = _call(acc.get_process_id)
                    if type(pid) is int and pid > 0:
                        cursor = atspi_events.RECORDER.subscribe(pid)
                        if cursor is not None:
                            subscribed_pid = pid
                def do_action():
                    nonlocal cursor
                    if cursor is not None:
                        # After write()'s recheck: an event that arrived before this is not the action's effect.
                        cursor = (*cursor[:2], atspi_events.RECORDER.seq)
                    return iface.do_action(index)

                if not write('do_action', do_action):
                    raise MirrorError('unavailable', f'the application refused {names[index]}')
        except (MirrorError, guard.Blocked):
            raise
        except Exception as exc:  # GLib.Error
            raise MirrorError('unavailable', str(exc)[:300]) from None
        return _read_back(acc, node_id, action, text, role, states_before, Atspi, timeout, observe, cursor=cursor)
    finally:
        if subscribed_pid is not None:
            atspi_events.RECORDER.release(subscribed_pid)


def _poll_readback(probe, timeout):
    from . import wait

    try:
        return wait.poll(probe, timeout)
    except MirrorError as exc:
        # The write already landed, so a refused readback is a delivery warning.
        return {'result': 'unavailable', 'reason': f'MirrorError: {exc}'[:200]}


def _still_open(acc, node_id, action, *, delivered=True):
    """A delivered named action can close its own target. Only then return False."""
    try:
        if resolve(node_id)[0] != acc:
            raise MirrorError('stale_node', 'the element changed')
    except MirrorError as exc:
        if not delivered:
            raise
        if exc.code == 'stale_node' and action not in ('set_text', 'focus', 'set_value', 'select'):
            return False
        code = 'not_confirmed' if exc.code == 'stale_node' else 'unavailable'
        raise MirrorError(code, f'the {action} was delivered, but its target could not be checked; '
                                'do not repeat it -- observe first', {'delivered': True}) from None
    return True


def _states_now(acc, node_id, role, Atspi):
    try:
        node, _ = resolve(node_id)
    except MirrorError:
        return None
    if node != acc or _role(node) != role:
        return None
    return _states(node, node_id, Atspi)


def _can_publish(acc, node_id, action, result, observe):
    if not observe():
        return False
    if result['result'] != 'unavailable' and not _still_open(acc, node_id, action):
        return False
    return observe()


def _read_back(acc, node_id, action, text, role, states_before, Atspi, timeout, observe, *, cursor=None) -> dict:
    """Look again after the write. Reads only: a probe must never call _write."""
    if not observe():
        return {'ok': True, 'node': node_id, 'action': action, 'delivered': True}
    if cursor is not None:
        from . import atspi_events
        started = time.monotonic()
        pid = cursor[0]
        parts = node_id.split('.')
        window = '.'.join(parts[:2]) if len(parts) >= 2 else None
        target = [pid, node_id, role]
        ranked = (
            ('element', lambda row: isinstance(row.get('kind'), str) and row['kind'].startswith('state:')
                                    and row.get('element') == target),
            # Focus counts only when it moves to another element: GTK focuses the clicked button itself.
            ('window', lambda row: window is not None and row.get('window') == window
                                   and (row.get('kind') in ('name', 'text')
                                        or (row.get('kind') == 'focus' and row.get('detail') == 1
                                            and row.get('element') != target))),
            ('new-window', lambda row: row.get('kind') in ('window:create', 'window:activate')
                                       and row.get('pid') == pid),
        )
        row = atspi_events.RECORDER.first_match(cursor, [m for _, m in ranked], started + timeout)
        ack = {'ok': True, 'node': node_id, 'action': action, 'delivered': True}
        if not observe():
            return ack
        if row is None and not atspi_events.RECORDER.available:
            # The listener died, which says nothing about the action: read back as without it.
            return _read_back(acc, node_id, action, text, role, states_before, Atspi,
                              max(0.0, started + timeout - time.monotonic()), observe)
        if not atspi_events.RECORDER.current(cursor):
            return ack  # revoked or policy changed while waiting: deliver nothing observed
        states_after = _states_now(acc, node_id, role, Atspi)
        still_open = _still_open(acc, node_id, action)
        if not observe() or not atspi_events.RECORDER.current(cursor):
            return ack
        if row is None:
            if not still_open:
                return ack
            raise MirrorError('not_confirmed',
                              f'the {action} was delivered, but no effect was observed; '
                              'do not repeat it -- observe first',
                              {'states_after': states_after, 'delivered': True})
        where = next(w for w, m in ranked if m(row))
        # Only the fixed event kind and its scope can outlive the control.
        if row['kind'] not in atspi_events.KINDS.values():
            return ack
        event = {'verified': True if where != 'window' else None,
                 'observed': {'kind': row['kind'], 'where': where}}
        if not still_open:
            return ack | event
        return {'ok': True, 'node': node_id, 'action': action, **event,
                'states_before': states_before, 'states_after': states_after,
                'waited_ms': int((time.monotonic() - started) * 1000)}
    after = got = states_after = None
    password = _closed(role)    # (an unreadable role may be one)
    compare_text = action == 'set_text' and not password

    def probe(budget):
        nonlocal after, got, states_after
        if not observe():
            return True
        try:
            node, _ = resolve(node_id)
        except MirrorError as exc:
            if exc.code != 'stale_node':
                raise
            node = None
        after = node if node == acc and _role(node) == role else None
        got = _full_text(after) if compare_text and after is not None else None
        # The states reported are the ones that decided the result, not a later read.
        states_after = None if after is None else _states(after, node_id, Atspi)
        if compare_text:
            return got is not None and got == text
        if action == 'focus':
            return states_after is not None and 'focused' in states_after
        return True

    result = _poll_readback(probe, timeout)
    if not _can_publish(acc, node_id, action, result, observe):
        return {'ok': True, 'node': node_id, 'action': action, 'delivered': True}
    if result['result'] == 'unavailable':
        # The write already landed; only the look afterwards failed.
        raise MirrorError('unavailable', f"the {action} was delivered, but reading it back failed "
                                         f"({result['reason']}); do not repeat it -- observe first",
                          {'delivered': True})
    if result['result'] == 'not_confirmed':
        if compare_text:
            details = ({'text': got[:120], 'length': len(got)} if isinstance(got, str) else
                       {'text': None, 'length': None, 'reason': 'node gone or text unreadable'})
        else:
            details = {'states_after': states_after}
        raise MirrorError('not_confirmed', f'{action} was written but could not be read back', details | {'delivered': True})
    out = {'ok': True, 'node': node_id, 'action': action,
           'verified': True if compare_text or action == 'focus' else None,
           'states_before': states_before, 'states_after': states_after,
           'waited_ms': result['waited_ms']}
    if out['verified'] is None:
        out['note'] = ('password text is not read back; states only'
                       if password and action == 'set_text'
                       else 'invoked; the effect is not visible to accessibility -- observe before reporting it')
    return out


def _num(x):
    """JSON-safe: nan and inf never leave this module."""
    return x if _finite(x) else None


def _set_value(acc, node_id, role, states_before, value, Atspi, timeout, write, observe) -> dict:
    """#70: write through the Value interface, then read the number back."""
    iface = acc.get_value_iface()
    if iface is None:
        raise MirrorError('unsupported', 'element does not expose AT-SPI Value')
    lo, hi, step = (_call(f) for f in (iface.get_minimum_value, iface.get_maximum_value,
                                       iface.get_minimum_increment))
    if _finite(lo) and _finite(hi) and lo < hi and not lo <= value <= hi:
        raise MirrorError('invalid', f'value {value} is outside the range {lo}..{hi}')
    before = _call(iface.get_current_value)
    eps = 1e-5 * max(1.0, abs(value))
    tol = max(step / 2, eps) if _finite(step) and step > 0 else eps
    out = {'ok': True, 'node': node_id, 'action': 'set_value', 'verified': True,
           'states_before': states_before, 'value_before': _num(before)}
    if _finite(before) and abs(before - value) <= eps:
        _still_open(acc, node_id, 'set_value', delivered=False)
        if not observe():
            return {'ok': True, 'node': node_id, 'action': 'set_value', 'changed': False}
        return {**out, 'changed': False, 'states_after': states_before,
                'value_after': _num(before), 'waited_ms': 0}
    if not write('set_current_value', lambda: iface.set_current_value(float(value))):
        raise MirrorError('unavailable', 'the application refused the value')
    if not observe():
        return {'ok': True, 'node': node_id, 'action': 'set_value', 'delivered': True}
    seen = states_after = None

    def probe(budget):
        nonlocal seen, states_after
        if not observe():
            return True
        try:
            node, _ = resolve(node_id)
        except MirrorError as exc:
            if exc.code != 'stale_node':
                raise
            node = None
        seen = states_after = None
        if node == acc and _role(node) == role:
            v = _call(node.get_value_iface)
            seen = None if v is None else _call(v.get_current_value)
            states_after = _states(node, node_id, Atspi)
        return _finite(seen) and abs(seen - value) <= tol

    result = _poll_readback(probe, timeout)
    if not _can_publish(acc, node_id, 'set_value', result, observe):
        return {'ok': True, 'node': node_id, 'action': 'set_value', 'delivered': True}
    if result['result'] == 'unavailable':
        raise MirrorError('unavailable', f"the set_value was delivered, but reading it back failed "
                                         f"({result['reason']}); do not repeat it -- observe first",
                          {'delivered': True})
    if result['result'] == 'not_confirmed':
        raise MirrorError('not_confirmed', 'set_value was written but could not be read back',
                          {'value': _num(seen), 'wanted': value, 'delivered': True})
    return {**out, 'changed': True, 'states_after': states_after, 'value_after': _num(seen),
            'waited_ms': result['waited_ms']}


def _select(acc, node_id, Atspi, timeout, write, observe) -> dict:
    """#70: select the item through its container's Selection interface."""
    parts = node_id.split('.')
    for k in range(1, min(SELECTION_DEPTH, len(parts) - 1) + 1):
        container, _ = resolve('.'.join(parts[:-k]))
        sel = _call(container.get_selection_iface)
        if sel is not None:
            break
    else:
        raise MirrorError('unsupported', 'no enclosing list, tab bar or menu exposes AT-SPI Selection')
    index, target_id = int(parts[-k]), '.'.join(parts[:len(parts) - k + 1])
    target, _ = resolve(target_id)
    if (target if target_id == node_id else resolve(node_id)[0]) != acc:
        raise MirrorError('stale_node', 'the element changed; read the tree again')
    role = _role(target)
    chosen = {'role': role, 'name': (_call(target.get_name, '') or '')[:120]} if observe() else {}
    states_before = _states(target, target_id, Atspi)
    out = {'ok': True, 'node': node_id, 'action': 'select', 'verified': True,
           'states_before': states_before, 'selected': chosen, 'selected_via': k}
    if 'selected' in states_before or _call(lambda: sel.is_child_selected(index)):
        _still_open(target, target_id, 'select', delivered=False)
        if not observe():
            return {'ok': True, 'node': node_id, 'action': 'select', 'changed': False}
        return {**out, 'changed': False, 'states_after': states_before, 'waited_ms': 0}
    if not write('select_child', lambda: sel.select_child(index)):
        raise MirrorError('unavailable', 'the application refused the selection')
    if not observe():
        return {'ok': True, 'node': node_id, 'action': 'select', 'delivered': True}
    states_after = None

    def probe(budget):
        nonlocal states_after
        if not observe():
            return True
        states_after = None
        try:
            node, _ = resolve(target_id)
            box, _ = resolve('.'.join(parts[:-k]))
        except MirrorError as exc:
            if exc.code != 'stale_node':
                raise
            return False
        if node != target or _role(node) != role:
            return False
        states_after = _states(node, target_id, Atspi)
        live = _call(box.get_selection_iface)
        return 'selected' in states_after or bool(live and _call(lambda: live.is_child_selected(index)))

    result = _poll_readback(probe, timeout)
    if not _can_publish(target, target_id, 'select', result, observe):
        return {'ok': True, 'node': node_id, 'action': 'select', 'delivered': True}
    if result['result'] == 'unavailable':
        raise MirrorError('unavailable', f"the select was delivered, but reading it back failed "
                                         f"({result['reason']}); do not repeat it -- observe first",
                          {'delivered': True})
    if result['result'] == 'not_confirmed':
        raise MirrorError('not_confirmed', 'select was written but could not be read back',
                          {'states_after': states_after, 'delivered': True})
    return {**out, 'changed': True, 'states_after': states_after, 'waited_ms': result['waited_ms']}
