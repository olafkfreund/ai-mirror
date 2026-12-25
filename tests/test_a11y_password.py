"""Password fields never expose text or value in a11y reads or read-back (#144)."""
from types import SimpleNamespace
from unittest.mock import patch

from test_invariants import Base
from ai_mirror import a11y
from ai_mirror.control import MirrorError


class _StateType:
    SHOWING = 'showing'
    ENABLED = 'enabled'
    FOCUSED = 'focused'
    FOCUSABLE = 'focusable'
    EDITABLE = 'editable'
    CHECKED = 'checked'
    SELECTED = 'selected'
    EXPANDED = 'expanded'
    COLLAPSED = 'collapsed'
    PRESSED = 'pressed'
    SENSITIVE = 'sensitive'
    MULTI_LINE = 'multi-line'


class _CoordType:
    SCREEN = 0
    WINDOW = 1


class FakeStateSet:
    def __init__(self, states):
        self._states = set(states)

    def contains(self, state):
        return state in self._states


class FakeText:
    def __init__(self, content):
        self.content = content
        self.reads = 0

    def get_character_count(self):
        self.reads += 1
        return len(self.content)

    def get_text(self, start, end):
        self.reads += 1
        return self.content[start:end]


class FakeValue:
    def __init__(self, current, lo=0.0, hi=100.0, step=1.0):
        self.current = current
        self.lo = lo
        self.hi = hi
        self.step = step
        self.reads = 0

    def get_current_value(self):
        self.reads += 1
        return self.current

    def get_minimum_value(self):
        return self.lo

    def get_maximum_value(self):
        return self.hi

    def get_minimum_increment(self):
        return self.step


class FakeEditable:
    def __init__(self, on_set=None):
        self.written = []
        self._on_set = on_set

    def set_text_contents(self, text):
        self.written.append(text)
        if self._on_set:
            self._on_set(text)
        return True


class FakeComponent:
    def __init__(self, bounds=None, on_focus=None):
        self._bounds = bounds
        self._on_focus = on_focus

    def get_extents(self, _coord_type):
        if self._bounds is None:
            return None
        x, y, w, h = self._bounds
        return SimpleNamespace(x=x, y=y, width=w, height=h)

    def grab_focus(self):
        if self._on_focus:
            self._on_focus()
        return True


class FakeAction:
    def __init__(self, names):
        self._names = list(names)

    def get_n_actions(self):
        return len(self._names)

    def get_action_name(self, i):
        return self._names[i]


class FakeAccessible:
    def get_process_id(self):
        return 0

    def __init__(self, role, name='', *, children=(), states=('showing', 'enabled'),
                 text=None, value=None, editable=None, bounds=None, actions=()):
        self._role = role
        self._name = name
        self._children = list(children)
        self.states = set(states)
        self.text_iface = text
        self.value_iface = value
        self.editable_iface = editable
        self.text_iface_calls = 0
        self.value_iface_calls = 0
        self._component = FakeComponent(bounds, on_focus=lambda: self.states.add('focused'))
        self._action = FakeAction(actions) if actions else None

    # libatspi answers for an application's root only; FakeAtspi gives its applications this.
    toolkit = None

    def get_toolkit_name(self):
        return self.toolkit[0]

    def get_toolkit_version(self):
        return self.toolkit[1]

    def get_role_name(self):
        return self._role

    def get_name(self):
        return self._name

    def get_state_set(self):
        return FakeStateSet(self.states)

    def get_component_iface(self):
        return self._component

    def get_action_iface(self):
        return self._action

    def get_text_iface(self):
        self.text_iface_calls += 1
        return self.text_iface

    def get_value_iface(self):
        self.value_iface_calls += 1
        return self.value_iface

    def get_editable_text_iface(self):
        return self.editable_iface

    def get_child_count(self):
        return len(self._children)

    def get_child_at_index(self, index):
        return self._children[index] if 0 <= index < len(self._children) else None


class FakeAtspi:
    def set_timeout(self, timeout, startup_timeout):
        self.timeout = (timeout, startup_timeout)

    StateType = _StateType
    CoordType = _CoordType

    def __init__(self, apps):
        for app in apps:
            app.toolkit = getattr(app, 'toolkit', None) or ('gtk', '3.24.52')
        self._desktop = FakeAccessible('desktop frame', children=apps)

    def get_desktop(self, _index):
        return self._desktop


class PasswordFieldA11y(Base):
    def setUp(self):
        super().setUp()
        self.username_text = FakeText('alice')
        self.username_value = FakeValue(1.0)
        self.username = FakeAccessible(
            'entry', 'Username',
            states=('showing', 'enabled', 'editable', 'focusable'),
            text=self.username_text,
            value=self.username_value,
            editable=FakeEditable(on_set=lambda t: setattr(self.username_text, 'content', t)),
            bounds=(10, 20, 200, 30),
        )
        self.password_text = FakeText('hunter2')
        self.password_value = FakeValue(42.0)
        self.password = FakeAccessible(
            'password text', 'Password',
            states=('showing', 'enabled', 'editable', 'focusable'),
            text=self.password_text,
            value=self.password_value,
            editable=FakeEditable(on_set=lambda _t: setattr(self.password_text, 'content', '••••••')),
            bounds=(10, 60, 200, 30),
            actions=('activate',),
        )
        frame = FakeAccessible('frame', 'Sign in', children=[self.username, self.password])
        app = FakeAccessible('application', 'Firefox', children=[frame])
        self.atspi = FakeAtspi([app])
        p = patch.object(a11y, '_atspi', return_value=self.atspi)
        p.start()
        self.addCleanup(p.stop)
        self.enterContext(patch.object(a11y.host, 'windows', return_value=[]))

    def test_tree_withholds_password_text_and_value(self):
        nodes = a11y.tree()['nodes']
        pw = next(n for n in nodes if n['role'] == 'password text')
        self.assertNotIn('text', pw)
        self.assertNotIn('value', pw)
        self.assertEqual(pw.get('withheld'), 'password')
        self.assertEqual(pw['name'], 'Password')
        self.assertEqual(pw['bounds'], [10, 60, 200, 30])
        self.assertEqual(pw['actions'], ['activate'])
        self.assertIn('editable', pw['states'])
        self.assertEqual(self.password.text_iface_calls, 0)
        self.assertEqual(self.password.value_iface_calls, 0)

        entry = next(n for n in nodes if n['role'] == 'entry')
        self.assertEqual(entry['text'], 'alice')
        self.assertEqual(entry['value'], [1.0, 0.0, 100.0, 1.0])
        self.assertNotIn('withheld', entry)

    def test_find_withholds_password_text_and_value(self):
        for query in ({'role': 'password text'}, {'name': 'Password'}):
            found = a11y.find(**query)['nodes']
            self.assertEqual(len(found), 1)
            row = found[0]
            self.assertNotIn('text', row)
            self.assertNotIn('value', row)
            self.assertEqual(row.get('withheld'), 'password')
        self.assertEqual(self.password_text.reads, 0)
        self.assertEqual(self.password_value.reads, 0)

        entry = a11y.find(name='Username')['nodes'][0]
        self.assertEqual(entry['text'], 'alice')
        self.assertEqual(entry['value'], [1.0, 0.0, 100.0, 1.0])
        self.assertNotIn('withheld', entry)

    def test_node_value_false_path_is_preserved(self):
        entry_row = a11y._node(self.username, '0.0.0', self.atspi, value=False)
        self.assertEqual(entry_row['text'], 'alice')
        self.assertNotIn('value', entry_row)
        self.assertEqual(self.username.value_iface_calls, 0)

        pw_row = a11y._node(self.password, '0.0.1', self.atspi, value=False)
        self.assertNotIn('text', pw_row)
        self.assertNotIn('value', pw_row)
        self.assertEqual(pw_row.get('withheld'), 'password')
        self.assertEqual(self.password.text_iface_calls, 0)
        self.assertEqual(self.password.value_iface_calls, 0)
        self.assertIn('editable', a11y._states(self.password, '0.0.1', self.atspi))

    def test_read_back_skips_text_comparison_for_password_field(self):
        with patch.object(a11y, '_write', side_effect=lambda _seam, call: call()):
            out = a11y.act('0.0.1', 'set_text', 'new-secret', timeout=0.1)
        self.assertTrue(out['ok'])
        self.assertIsNone(out['verified'])
        self.assertIn('editable', out['states_before'])
        self.assertIn('editable', out['states_after'])
        self.assertEqual(self.password.text_iface_calls, 0)
        self.assertEqual(self.password_text.reads, 0)
        self.assertEqual(self.password.editable_iface.written, ['new-secret'])
        self.assertNotIn('new-secret', str(out))
        self.assertNotIn('••••••', str(out))

    def test_read_back_focus_on_password_field_still_verifies_states(self):
        with patch.object(a11y, '_write', side_effect=lambda _seam, call: call()):
            out = a11y.act('0.0.1', 'focus', timeout=0.1)
        self.assertTrue(out['ok'])
        self.assertIs(out['verified'], True)
        self.assertNotIn('focused', out['states_before'])
        self.assertIn('focused', out['states_after'])
        self.assertEqual(self.password.text_iface_calls, 0)
        self.assertEqual(self.password.value_iface_calls, 0)

    def test_read_back_still_compares_text_for_ordinary_entry(self):
        with patch.object(a11y, '_write', side_effect=lambda _seam, call: call()):
            out = a11y.act('0.0.0', 'set_text', 'bob', timeout=0.1)
        self.assertIs(out['verified'], True)

        self.username.editable_iface = FakeEditable(on_set=lambda _t: None)
        with patch.object(a11y, '_write', side_effect=lambda _seam, call: call()):
            with self.assertRaises(MirrorError) as err:
                a11y.act('0.0.0', 'set_text', 'charlie', timeout=0.1)
        self.assertEqual(err.exception.code, 'not_confirmed')
