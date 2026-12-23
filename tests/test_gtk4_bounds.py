"""GTK4 reports positions that lose the padding of every parent (#176)."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from test_a11y_password import FakeAccessible, FakeAtspi
from test_invariants import Base
from test_window_capture import win

from ai_mirror import a11y, host


def root(name, version='1.0'):
    def answer(value):
        def read():
            if isinstance(value, Exception):
                raise value
            return value
        return read
    return SimpleNamespace(get_toolkit_name=answer(name), get_toolkit_version=answer(version))


class Toolkit(Base):
    def test_only_a_clear_answer_is_other(self):
        failed = RuntimeError('no answer')
        for name, version, expected in (
            ('GTK', '4.24.1', 'gtk4'), ('gtk', '5.0', 'gtk4'), ('gtk', '3.24.52', 'other'),
            ('Qt', '6.10', 'other'), ('Gecko', '146.0', 'other'), ('Chromium', '', 'other'),
            ('', '4.24.1', 'unknown'), (None, None, 'unknown'), (failed, '4.24.1', 'unknown'),
            ('GTK', '', 'unknown'), ('GTK', None, 'unknown'), ('GTK', failed, 'unknown'), ('GTK', 'x.1', 'unknown'),
            ('GTK', '4' * 5000, 'unknown'),
        ):
            with self.subTest(name=name, version=version):
                self.assertEqual(a11y.toolkit(root(name, version)), expected)


class ApproximateBounds(Base):
    def setUp(self):
        super().setUp()
        self.reads = 0
        self.button = FakeAccessible('push button', 'Save', bounds=(10, 20, 80, 30))
        self.label = FakeAccessible('label', 'No component')
        self.label._component = None
        frame = FakeAccessible('frame', 'Notes', children=[self.button, self.label])
        self.app = FakeAccessible('application', 'editor', children=[frame])
        self.app.get_process_id = lambda: 7
        atspi = FakeAtspi([self.app])
        row = win('0xa', at=(100, 50), size=(200, 120), pid=7, title='Notes')
        for obj, name, value in ((a11y, '_atspi', lambda: atspi), (host, 'windows', lambda **kw: [row]),
                                 (host, 'visible_workspaces', lambda **kw: {'1'})):
            self.enterContext(patch.object(obj, name, value))

    def rows(self):
        """The button as each reader returns it, and every other row of the tree."""
        tree = a11y.tree(enable=False)['nodes']
        rest = [n for n in tree if n['name'] == 'No component']
        self.assertEqual(len(rest), 1)
        return ([n for n in tree if n['name'] == 'Save'] + a11y.find('Save', enable=False)['nodes'] +
                a11y.find(role='push button', enable=False)['nodes'] +
                a11y.interactive_in([0, 0, 640, 480], a11y.time.monotonic() + 5)), rest

    def test_a_position_that_may_be_wrong_says_so(self):
        for toolkit, flagged in ((('GTK', '4.24.1'), True), (('', ''), True), (('gtk', '3.24.52'), False),
                                 (('Qt', '6.10'), False)):
            with self.subTest(toolkit=toolkit):
                self.app.toolkit = toolkit
                rows, rest = self.rows()
                self.assertEqual(len(rows), 4)
                for row in rows:
                    self.assertIs(row.get('bounds_approximate', False), flagged, row)
                    self.assertEqual('bounds_approximate' in row, flagged)
                self.assertNotIn('bounds_approximate', rest[0])     # it has no bounds

    def test_an_application_is_asked_once_in_a_walk(self):
        reads = []
        self.app.get_toolkit_name = lambda: reads.append(1) or 'Qt'
        a11y.tree(enable=False)
        self.assertEqual(len(reads), 1)

    def test_a_match_is_kept_when_the_toolkit_uses_up_the_time(self):
        clock = [a11y.time.monotonic()]

        def slow():
            clock[0] += 60
            return 'Qt'
        self.app.get_toolkit_name = slow
        with patch.object(a11y.time, 'monotonic', lambda: clock[0]):
            nodes = a11y.find('Save', enable=False)['nodes']
        self.assertEqual([(n['name'], n['bounds_approximate']) for n in nodes], [('Save', True)])


if __name__ == '__main__':
    unittest.main()
