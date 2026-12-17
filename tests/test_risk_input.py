from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import risk


def field(role='entry', name='Search', multi_line=False, dialog_text=''):
    return dict(role=role, names=[name], multi_line=multi_line, dialog_text=dialog_text)


def key(*keys, kind='key', **kwargs):
    return dict(type=kind, keys=list(keys), **kwargs)


def typed(text):
    return dict(type='type', text=text)


class RiskInput(unittest.TestCase):
    def test_focus_rules(self):
        for action, focus, asks in [
            (typed('a\nb'), field(), True), (typed('secret'), field('password text'), True),
            (key('RETURN'), None, True), (key('SHIFT', 'KPENTER'), field('terminal'), True),
            (key('ENTER'), field('text', multi_line=True), True),
            (key('ENTER'), field('entry', 'Send'), True), (key('ENTER'), field('password text'), True),
            (key('ENTER'), field('push button', 'Send'), True),
            (key('SPACE'), field('push button', 'OK', dialog_text='Delete files?'), True),
            (key('SPACE'), field('push button', 'Cancel', dialog_text='Delete files?'), False),
            (key('DEL'), field('list'), True), (key('DEL'), field('text'), False),
            (key('RIGHTSHIFT', 'DEL'), field(), True), (key('SHIFT', 'ENTER'), field(), False),
            (key('ENTER', modifiers=['SHIFT']), field(), False),
        ]:
            with self.subTest(action=action, focus=focus):
                reasons, _ = risk.input_reasons([action], focus, set(), [])
                self.assertEqual(bool(reasons), asks)

    def test_shortcuts(self):
        for mod, name in [('KEY_CONTROL', 'W'), ('CTRL', 'Q'), ('ALT', 'F4'),
                          ('RIGHTCTRL', 'RETURN'), ('ALT', 'S'), ('WIN', 'X')]:
            with self.subTest(mod=mod, name=name):
                reasons, held = risk.input_reasons([key(name, modifiers=[mod])], field(), set(), ['SUPER + X'])
                self.assertTrue(reasons)
                self.assertFalse(held)

    def test_held_keys(self):
        down = key('RIGHTCTRL', kind='key_down')
        reasons, held = risk.input_reasons([down, key('W')], field(), set(), [])
        self.assertTrue(reasons)
        self.assertEqual(held, {'RIGHTCTRL'})
        self.assertTrue(risk.input_reasons([key('Q')], field(), held, [])[0])
        self.assertEqual(risk.input_reasons([key('RIGHTCTRL', kind='key_up'), key('W')],
                                            field(), held, []), ([], set()))
        self.assertEqual(held, {'RIGHTCTRL'})
        self.assertEqual(risk.input_reasons([key('CTRL')], field(), {'W'}, []), ([], {'W'}))
        self.assertEqual(risk.input_reasons([key('A', modifiers=['CTRL']), key('W')],
                                            field(), {'LEFTCTRL'}, []), ([], set()))
        reasons, _ = risk.input_reasons([key('A', modifiers=['CTRL', 'W'])], field(), set(), [])
        self.assertTrue(reasons)

    def test_focus_changes(self):
        click = dict(type='click', x=0, y=0)
        for first in ([key('TAB')], [click], [dict(type='mouse_down'), dict(type='mouse_up')],
                      [dict(type='drag', x=0, y=0, to_x=1, to_y=1)], [typed('name\t')],
                      [key('A', kind='key_down')]):
            for last in (key('ENTER'), key('DELETE'), typed('secret')):
                with self.subTest(first=first, last=last):
                    self.assertTrue(risk.input_reasons(first + [last], field(), set(), [])[0])
        for actions, asks in [([typed('name\tsecret')], True), ([typed('name\t')], False),
                              ([click], False), ([typed('query'), key('ENTER')], False),
                              ([dict(type='move', x=0, y=0), dict(type='scroll', dy=1), key('ENTER')], False)]:
            with self.subTest(actions=actions):
                self.assertEqual(bool(risk.input_reasons(actions, field(), set(), [])[0]), asks)

    def test_reason_limit_does_not_stop_key_tracking(self):
        actions = [typed('private\nmessage'), key('CTRL', 'Q'), key('ALT', 'S'),
                   key('SHIFT', 'DEL'), key('A', kind='key_down')]
        reasons, held = risk.input_reasons(actions, field('password text'), set(), [])
        self.assertEqual(len(set(reasons)), 3)
        self.assertEqual(len(reasons), 3)
        self.assertNotIn('private', ' '.join(reasons))
        self.assertEqual(held, {'A'})
