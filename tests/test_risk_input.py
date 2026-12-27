from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import risk
from ai_mirror.control import MirrorError

MOVED = 'Focus may have changed. Send typing in a separate batch to check the field.'


def field(role='entry', name='Search', multi_line=False, dialog_text=''):
    return dict(role=role, names=[name], multi_line=multi_line, dialog_text=dialog_text)


def key(*keys, kind='key', **kwargs):
    return dict(type=kind, keys=list(keys), **kwargs)


def typed(text):
    return dict(type='type', text=text)


class RiskInput(unittest.TestCase):
    def test_tap_releases_modifiers_in_reverse_order(self):
        for keys in [('SHIFT',), ('ALT', 'SHIFT')]:
            reasons, _ = risk.input_reasons([key(*keys)], field(), {'LEFTALT', 'LEFTSHIFT', 'S'}, [])
            self.assertIn('This shortcut can send a message.', reasons)

    def test_decimal_bind_covers_both_keypad_keys(self):
        for name in ('KPDOT', 'KPCOMMA'):
            self.assertIn(risk.CLOSE_BIND, self.fires((frozenset(), 'KP_Decimal', False), name))

    def test_bare_modifier_bind_matches_before_the_press(self):
        bind = (frozenset(), 'Super_L', False)
        self.assertEqual(self.fires(bind, 'SUPER'), [risk.CLOSE_BIND])
        self.assertEqual(self.fires(bind, 'SUPER', held={'LEFTSHIFT'}), [])

    def test_terminal_shortcuts(self):
        for focus in (field('terminal'), field(multi_line=True)):
            for keys in [('CTRL', 'M'), ('CTRL', 'J'), ('CTRL', 'SHIFT', 'ENTER'), ('ALT', 'ENTER')]:
                with self.subTest(role=focus['role'], keys=keys):
                    self.assertTrue(risk.input_reasons([key(*keys)], focus, set(), [])[0])
        self.assertEqual(risk.input_reasons([key('CTRL', 'D')], field('terminal'), set(), [])[0],
                         ['This shortcut can end the shell and close the window.'])

    def test_ctrl_o_runs_the_line_in_a_terminal_only(self):
        for keys in [('CTRL', 'O'), ('RIGHTCTRL', 'O')]:
            self.assertEqual(risk.input_reasons([key(*keys)], field('terminal'), set(), [])[0],
                             ['Enter may submit or execute input here.'])
            for focus in (field(), field('document web')):
                self.assertEqual(risk.input_reasons([key(*keys)], focus, set(), [])[0], [])
            # Many terminals report no focus, and an earlier key makes it unknown: both may be a shell (#182).
            enter = 'Enter may submit or execute input here.'
            for actions, focus, reason in [
                ([key(*keys)], None, enter), ([key(*keys)], field('unknown'), enter),
                ([key(*keys)], dict(field(''), unread=True), risk.UNREAD),
                ([key('END'), key(*keys)], field('terminal'), enter),
                ([key('O', kind='key_down'), key(keys[0], kind='key_down')], field('terminal'), enter),
            ]:
                with self.subTest(actions=actions, focus=focus):
                    self.assertIn(reason, risk.input_reasons(actions, focus, set(), [])[0])
        self.assertEqual(risk.input_reasons([key('O')], field('terminal'), set(), [])[0], [])

    def test_a_held_key_is_judged_again_when_a_modifier_changes(self):
        # It repeats with the modifiers as they are now: W, then Ctrl, is Ctrl+W (#182).
        pause = dict(type='pause', ms=500)
        for name, mod, focus, reason in [
            ('W', 'CTRL', field(), risk.CLOSE_BIND), ('Q', 'RIGHTCTRL', field(), risk.CLOSE_BIND),
            ('F4', 'ALT', field(), risk.CLOSE_BIND), ('S', 'ALT', field(), 'This shortcut can send a message.'),
            ('DELETE', 'SHIFT', field(), risk.DELETES), ('X', 'SUPER', field(), risk.CLOSE_BIND),
            ('A', 'CTRL', field(), None), ('W', 'SHIFT', field(), None), ('S', 'CTRL', field(), None),
        ]:
            down, held = key(mod, kind='key_down'), {'KPDOT' if name == 'DELETE' else name}
            for actions, before in [([down], held), ([dict(pause, modifiers=[mod])], held),
                                    ([key(name, kind='key_down'), down, pause, key(mod, name, kind='key_up')], set())]:
                with self.subTest(name=name, mod=mod, actions=actions):
                    reasons = risk.input_reasons(actions, focus, before, ['SUPER + X'])[0]
                    self.assertIn(reason, reasons) if reason else self.assertEqual(reasons, [])
        # Letting go of one changes the shortcut too.
        for held, up, focus, asks in [({'S', 'LEFTALT', 'LEFTSHIFT'}, 'SHIFT', field(), True),
                                      ({'DELETE', 'LEFTCTRL'}, 'CTRL', field('list'), True),
                                      ({'DELETE', 'LEFTCTRL'}, 'CTRL', field(), False),
                                      ({'C', 'LEFTCTRL'}, 'CTRL', field(), False)]:
            with self.subTest(held=held, up=up):
                self.assertEqual(bool(risk.input_reasons([key(up, kind='key_up')], focus, held, [])[0]), asks)

    def test_a_held_enter_is_judged_again_when_a_modifier_is_released(self):
        down, up = key('CTRL', 'SHIFT', 'ENTER', kind='key_down'), key('SHIFT', kind='key_up')
        self.assertEqual(risk.input_reasons([down], field(), set(), [])[0], [])
        self.assertEqual(risk.input_reasons([up], field(), {'LEFTCTRL', 'LEFTSHIFT', 'ENTER'}, [])[0],
                         ['This shortcut can send a message.'])
        self.assertTrue(risk.input_reasons([down, up, dict(type='pause', ms=2000)], field(), set(), [])[0])

    def test_delete_held_down_asks_when_the_focus_can_move(self):
        click, pause = dict(type='click', x=0, y=0), dict(type='pause', ms=500)
        for name in ('DELETE', 'KPDOT'):
            down, up = key(name, kind='key_down'), key(name, kind='key_up')
            for moves in (key('TAB'), key('DOWN', kind='key_down'), click, typed('b')):
                for actions, held in [([moves], {name}), ([down, moves, pause, up], set())]:
                    with self.subTest(actions=actions, held=held):
                        self.assertIn(risk.DELETES, risk.input_reasons(actions, field(), held, [])[0])
            for actions, held in [([down, pause, up], set()), ([pause], {name}), ([up], {name}),
                                  ([up, key('TAB')], {name}), ([dict(type='move', x=0, y=0)], {name})]:
                with self.subTest(actions=actions, held=held):
                    self.assertEqual(risk.input_reasons(actions, field(), held, [])[0], [])

    def test_modified_typing(self):
        reason = 'Typing while a modifier key is held can trigger a shortcut.'
        for held, mods, text, expected in [({'LEFTCTRL'}, [], 'w', [reason]), (set(), ['SUPER'], 'q', [reason]),
                                          ({'LEFTSHIFT'}, [], 'W', [])]:
            with self.subTest(held=held, mods=mods):
                action = dict(typed(text), modifiers=mods)
                self.assertEqual(risk.input_reasons([action], field(), held, ['SUPER + Q'])[0], expected)

    def test_close_shortcut_subsets(self):
        for keys in [('CTRL', 'SHIFT', 'W'), ('CTRL', 'SHIFT', 'Q'), ('CTRL', 'F4'),
                     ('ALT', 'SHIFT', 'F4'), ('SUPER', 'ALT', 'X')]:
            with self.subTest(keys=keys):
                self.assertTrue(risk.input_reasons([key(*keys)], field(), set(), ['SUPER + X'])[0])

    def fires(self, bind, *keys, held=()):
        return risk.input_reasons([key(*keys)], field(), set(held), [bind])[0]

    def test_a_row_from_hyprland_asks_on_its_exact_modifiers_only(self):
        # Hyprland fires SUPER + W on exactly Super; with Shift too it is another shortcut.
        for keys, asks in [(('SUPER', 'W'), True), (('WIN', 'W'), True), (('SUPER', 'SHIFT', 'W'), False),
                           (('SUPER', 'ALT', 'W'), False), (('W',), False), (('SUPER', 'E'), False)]:
            with self.subTest(keys=keys):
                self.assertEqual(self.fires((frozenset({'META'}), 'W', False), *keys),
                                 [risk.CLOSE_BIND] if asks else [])
        self.assertTrue(self.fires((frozenset({'META'}), 'W', False), 'W', held={'RIGHTMETA'}))
        self.assertTrue(self.fires((frozenset({'META'}), 'Super_L', False), 'SUPER'), 'a bind on a modifier alone')

    def test_a_row_that_ignores_modifiers_asks_with_any(self):
        for mods in (frozenset(), frozenset({'META'})):
            for keys in [('F9',), ('SHIFT', 'F9'), ('SUPER', 'CTRL', 'F9')]:
                with self.subTest(mods=mods, keys=keys):
                    self.assertTrue(self.fires((mods, 'F9', True), *keys))
            self.assertEqual(self.fires((mods, 'F8', True), 'F9'), [])

    def test_a_bind_is_found_under_every_name_hyprland_takes_for_its_key(self):
        for name, pressed in [('Page_Up', 'PAGEUP'), ('Prior', 'PAGEUP'), ('NEXT', 'PAGEDOWN'), ('bracketleft', '['),
                              ('KP_Delete', 'KPDOT'), ('KP_Enter', 'KPENTER'), ('Caps_Lock', 'CAPSLOCK'),
                              ('quoteright', 'APOSTROPHE'), ('less', '102ND'), ('code:24', 'Q'), ('ESCAPE', 'ESC'),
                              ('Return', 'ENTER'), ('w', 'W'), ('XF86AudioRaiseVolume', 'VOLUMEUP'),
                              ('XF86AudioLowerVolume', 'VOLUMEDOWN'), ('F24', 'F24'), ('F24', 'ZENKAKUHANKAKU'),
                              ('XF86AudioMicMute', 'MICMUTE'), ('XF86AudioMicMute', 'F20'), ('XF86Sleep', 'SLEEP')]:
            with self.subTest(name=name, pressed=pressed):
                self.assertTrue(self.fires((frozenset(), name, False), pressed))
                self.assertTrue(self.fires(f'SUPER + {name}', 'SUPER', pressed))
                self.assertEqual(self.fires((frozenset(), name, False), 'B'), [])

    def test_every_name_in_the_keysym_table_is_a_key(self):
        from ai_mirror.input import KEYS, KEYSYMS
        for name, keys in KEYSYMS.items():
            self.assertEqual((name, set(keys.split('/')) - KEYS.keys()), (name.lower(), set()))

    def test_a_key_that_cannot_be_placed_asks_on_every_key_with_its_modifiers(self):
        for bind in ((frozenset({'META'}), 'XF86Eject', False), (frozenset({'META'}), 'XF86Eject', True),
                     'SUPER + XF86Eject'):
            with self.subTest(bind=bind):
                self.assertTrue(self.fires(bind, 'SUPER', 'E'))
                for keys in [('E',), ('CTRL', 'E'), ('SUPER',)]:
                    self.assertEqual(self.fires(bind, *keys), [], keys)
        for bind in ((frozenset(), 'XF86Eject', False), (frozenset({'SHIFT'}), 'XF86Eject', False), 'XF86Eject'):
            for keys in [('E',), ('SHIFT', 'E'), ('SUPER', 'E')]:
                with self.subTest(bind=bind, keys=keys):
                    self.assertEqual(self.fires(bind, *keys), [])
        click = dict(type='click', x=0, y=0, modifiers=['SUPER'])
        self.assertEqual(risk.input_reasons([click], None, set(), ['SUPER + XF86Eject'])[0], [], 'a button is no key')

    def test_a_bind_in_the_files_takes_every_modifier_name_hyprland_takes(self):
        for name, mod in [('LOGO', 'SUPER'), ('MOD4', 'SUPER'), ('WIN', 'SUPER'), ('META', 'SUPER'), ('super_l', 'SUPER'),
                          ('SUPER_R', 'SUPER'), ('MOD1', 'ALT'), ('ALT_L', 'ALT'), ('ALT_R', 'ALT'), ('CTRL_L', 'CTRL'),
                          ('CONTROL', 'CTRL'), ('CONTROL_L', 'CTRL'), ('Control_R', 'CTRL'), ('SHIFT_L', 'SHIFT')]:
            with self.subTest(name=name):
                self.assertTrue(self.fires(f'{name} + X', mod, 'X'))
                self.assertEqual(self.fires(f'{name} + X', 'X'), [], 'never the bare key')

    def test_a_modifier_nobody_knows_asks_on_its_key_with_any_chord(self):
        for bind in ('$mod + X', 'MOD5 + X', 'SHIFT + HYPER + X'):
            for keys, asks in [(('SUPER', 'SHIFT', 'X'), True), (('CTRL', 'SHIFT', 'X'), True),
                               (('ALT', 'SHIFT', 'X'), True), (('X',), False), (('SHIFT', 'X'), False),
                               (('SUPER', 'SHIFT', 'E'), False)]:
                with self.subTest(bind=bind, keys=keys):
                    self.assertEqual(bool(self.fires(bind, *keys)), asks)

    def test_a_bind_on_a_mouse_button_or_a_scroll_step_asks(self):
        click = dict(type='click', x=0, y=0)
        for action, name in [
            (dict(click, button='back'), 'mouse:275'), (dict(type='mouse_down', button='middle'), 'mouse:274'),
            (dict(type='drag', x=0, y=0, to_x=9, to_y=9), 'mouse:272'), (dict(type='scroll', dy=1), 'mouse_down'),
            (dict(type='scroll', dy=-3), 'mouse_up'), (dict(type='scroll', dx=-1), 'mouse_left'),
            (dict(type='scroll', dx=2), 'mouse_right'), (dict(type='scroll', dx=2, dy=1), 'mouse_right'),
            (dict(type='scroll', dx=2, dy=1), 'mouse_down'),
        ]:
            for mods, pressed, asks in [((), [], True), (('META',), ['SUPER'], True), (('META',), [], False),
                                        ((), ['SUPER'], False)]:
                with self.subTest(action=action, name=name, mods=mods, pressed=pressed):
                    reasons = risk.input_reasons([dict(action, modifiers=pressed)], None, set(),
                                                 [(frozenset(mods), name, False)])[0]
                    self.assertEqual(reasons, [risk.CLOSE_BIND] if asks else [])
        self.assertTrue(risk.input_reasons([click], None, {'LEFTMETA'}, [(frozenset({'META'}), 'mouse:272', False)])[0])
        for action in (dict(type='scroll', dy=-1), dict(type='mouse_up', button='left'), dict(type='move', x=0, y=0)):
            self.assertEqual(risk.input_reasons([action], None, set(), [(frozenset(), 'mouse_down', False),
                                                                        (frozenset(), 'mouse:272', False)])[0], [])

    def test_unknown_shortcuts_ask_on_every_chord_and_function_key(self):
        unknown = [risk.UNREAD_BINDS, 'SUPER + J']
        scroll = dict(type='scroll', dy=1)
        for action, reason in [
            (key('SUPER', 'T'), risk.UNKNOWN_BINDS), (key('ALT', 'TAB'), risk.UNKNOWN_BINDS),
            (key('CTRL', 'A'), risk.UNKNOWN_BINDS), (key('F12'), risk.UNKNOWN_BINDS),
            (key('SHIFT', 'F4'), risk.UNKNOWN_BINDS), (key('F13'), risk.UNKNOWN_BINDS),
            (dict(scroll, modifiers=['CTRL']), risk.UNKNOWN_BINDS),
            (dict(type='click', x=0, y=0, modifiers=['ALT']), risk.UNKNOWN_BINDS),
            (key('SUPER', 'J'), risk.CLOSE_BIND), (key('CTRL', 'W'), risk.CLOSE_BIND),
            (key('A'), None), (key('SHIFT', 'A'), None), (key('TAB'), None), (key('SUPER'), None), (scroll, None),
            (dict(type='click', x=0, y=0, modifiers=['SHIFT']), None),
        ]:
            with self.subTest(action=action):
                self.assertEqual(risk.input_reasons([action], field(), set(), unknown)[0], [reason] if reason else [])

    def test_the_power_key_always_asks(self):
        for keys in [('POWER',), ('SHIFT', 'POWER'), ('SUPER', 'POWER')]:
            with self.subTest(keys=keys):
                self.assertTrue(risk.input_reasons([key(*keys)], field(), set(), [])[0])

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
        # #182 (amends #144): `modifiers` holds modifiers only, so no ordinary key is followed through it.
        with self.assertRaisesRegex(ValueError, "'W'"):
            risk.input_reasons([key('A', modifiers=['CTRL', 'W'])], field(), set(), [])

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

    # -- #182 ----------------------------------------------------------------------------------------

    def test_modifiers_are_the_eight_modifier_keys_on_every_action(self):
        from ai_mirror.input import encode, needs_window
        shapes = [dict(type='move', x=1, y=1), dict(type='click', x=1, y=1), dict(type='scroll', dy=1),
                  dict(type='drag', x=1, y=1, to_x=2, to_y=2), dict(type='mouse_down'), dict(type='mouse_up'),
                  dict(type='pause', ms=1), key('A'), key('A', kind='key_down'), key('A', kind='key_up'),
                  typed('a')]
        for shape in shapes:
            for bad in ('SPACE', 'TAB', 'W', 'ENTER', 'CAPSLOCK', 'NUMLOCK', 'MENU', 'COMPOSE', 'DELETE'):
                with self.subTest(kind=shape['type'], bad=bad):
                    with self.assertRaisesRegex(ValueError, f'only CTRL, SHIFT, ALT and SUPER, not {bad!r}'):
                        encode([dict(shape, modifiers=['CTRL', bad])])
        from ai_mirror.input import MODIFIERS
        names = ['CTRL', 'CONTROL', 'KEY_CONTROL', 'LEFTCTRL', 'RIGHTCTRL', 'SHIFT', 'RIGHTSHIFT', 'ALT',
                 'ALTGR', 'RIGHTALT', 'SUPER', 'META', 'WIN', 'CMD', 'RIGHTMETA', 'ctrl', 'key_leftshift']
        for name in names:
            with self.subTest(name=name):
                lines = encode([dict(type='click', x=1, y=1, modifiers=[name])])
                self.assertIn(int(lines[0].split()[1]), MODIFIERS)
        self.assertEqual(len(MODIFIERS), 8)
        self.assertEqual(set(risk._MODS.values()), {'CTRL', 'SHIFT', 'ALT', 'META'})
        self.assertFalse(needs_window([dict(type='click', x=1, y=1, modifiers=['CTRL', 'SHIFT'])]))

    def test_line_feed_is_enter_and_the_keypad_dot_is_delete(self):
        send, delete = 'This shortcut can send a message.', 'This key can delete an item.'
        for keys, focus, expected in [
            (('LINEFEED',), None, ['Enter may submit or execute input here.']),
            (('LINEFEED',), field('terminal'), ['Enter may submit or execute input here.']),
            (('LINEFEED',), field('push button', 'Send'), ["The control's name or description mentions a risky action."]),
            (('CTRL', 'LINEFEED'), field(), [send]), (('RIGHTCTRL', 'KPENTER'), field(), [send]),
            (('LINEFEED',), field(), []),                       # a query and Enter in a one-line field
            (('KPDOT',), field('list'), [delete]), (('KPDOT',), field('text'), []),
            (('SHIFT', 'KPDOT'), field('text'), [delete]),      # Shift+KP_Delete is Shift+Delete
            (('RIGHTSHIFT', 'KPDOT'), field('list'), [delete]),
            (('LINEFEED',), dict(field(''), unread=True), [risk.UNREAD]),
            (('KPDOT',), dict(field(''), unread=True), [risk.UNREAD]),
        ]:
            with self.subTest(keys=keys, focus=focus):
                self.assertEqual(risk.input_reasons([key(*keys)], focus, set(), [])[0], expected)

    def test_space_asks_on_a_control_with_a_risky_name_whatever_is_held(self):
        named = "The control's name or description mentions a risky action."
        for action, focus, expected in [
            (key('CTRL', 'SPACE'), field('push button', 'Delete'), [named]),
            (key('ALT', 'SPACE'), field('push button', 'Delete'), [named]),
            (key('SPACE', modifiers=['CTRL', 'ALT']), field('toggle button', 'Send'), [named]),
            (key('SUPER', 'SPACE'), field('push button', 'OK', dialog_text='Delete files?'),
             ['The dialog mentions a risky action.']),
            (key('SPACE'), field('menu item', 'Delete'), [named]),
            (key('SPACE'), field('check menu item', 'Send read receipts'), [named]),
            (key('SPACE'), field('check box', 'Delete after sending'), [named]),
            (key('SPACE'), field('switch', 'Delete history'), [named]),
            (key('SPACE'), field('radio button', 'Erase disk'), [named]),
            (key('SPACE'), field('radio menu item', 'Remove all'), [named]),
            (key('SPACE', kind='key_down'), field('menu item', 'Delete'), [named]),
            (typed(' '), field('push button', 'Send'), [named]),        # a typed space is Space
            (typed(' '), field('menu item', 'Delete'), [named]), (typed(' '), field('menu item', 'Copy'), []),
            # ...and nowhere else: the name is not risky, or Space is a character or a scroll there.
            (key('SPACE'), field('check box', 'Remember me'), []),
            (key('SPACE'), field('check box', 'Remember me', dialog_text='Delete files?'), []),
            (key('CTRL', 'SPACE'), field('menu item', 'Copy'), []),
            (key('SPACE'), field('entry', 'Send to'), []), (key('SPACE'), field('text', 'Reply'), []),
            (key('SPACE'), field('terminal', 'rm -rf'), []),
            # Browsers scroll on Space there, and the name is a mail or a file.
            (key('SPACE'), field('link', 'Pay now'), []), (key('SPACE'), field('list item', 'Empty trash'), []),
            (typed('a b'), field('list item', 'Sent'), []),
            (key('SPACE'), dict(field('check box', 'Delete'), editable=True), []),
            (typed('a b'), dict(field('menu item', 'Delete'), editable=True), []),
            (key('SPACE'), field('document web', 'Sign in'), []),
            (key('SPACE'), dict(field('list item', 'Send the invoice'), editable=True), []),    # a web editor's bullet
            (typed('a b'), dict(field('list item', 'Send the invoice'), editable=True), []),
            (key('SPACE'), dict(field('combo box', 'Send to'), editable=True), []),     # Chromium's text inputs
            (typed('a b'), dict(field('combo box', 'Send to'), editable=True), []),
            (key('SPACE'), dict(field('combo box', 'Send to'), editable=False), []),
            # Rows, tabs and containers carry content, and Space selects or scrolls there.
            (key('SPACE'), field('table cell', 'delete-me.txt'), []), (key('SPACE'), field('tree item', 'Trash'), []),
            (key('SPACE'), field('table row', 'Re: invoice sent, please confirm payment'), []),
            (key('SPACE'), field('page tab', 'Send feedback'), []), (key('SPACE'), field('heading', 'Delete'), []),
            (key('SPACE'), field('frame', 'Sign in'), []), (key('SPACE'), field('application', 'Send'), []),
            (key('SPACE'), field('canvas', 'Delete'), []), (key('SPACE'), field('section', 'Remove'), []),
            (key('SPACE'), field('unknown', 'Remove'), []), (typed('hi there'), field('panel', 'Send message'), []),
            (key('SUPER', 'SPACE'), field(), []), (key('SPACE'), None, []),
            (typed('a b'), field('entry', 'Send to'), []), (typed('ab'), field('push button', 'Send'), []),
            (typed('a b'), None, []),
        ]:
            with self.subTest(action=action, focus=focus):
                self.assertEqual(risk.input_reasons([action], focus, set(), [])[0], expected)

    def test_a_typed_space_after_another_character_asks_on_a_control_that_takes_space(self):
        # A letter moves the selection of a menu, so the name read before it may not be the one pressed.
        for role in ('button', 'push button', 'toggle button', 'push button menu', 'menu item', 'check menu item',
                     'radio menu item', 'check box', 'radio button', 'switch'):
            for actions, asks in [([typed('d ')], True), ([typed('d'), typed(' ')], True), ([typed('  ')], True),
                                  ([typed('x' * 240 + ' ')], True), ([typed('d')], False), ([typed(' d')], False),
                                  ([typed('d'), dict(type='pause', ms=5), typed(' ')], True)]:
                with self.subTest(role=role, actions=actions):
                    self.assertEqual(risk.input_reasons(actions, field(role, 'Copy'), set(), [])[0],
                                     [MOVED] if asks else [])
        self.assertEqual(risk.input_reasons([typed('a b')], field(), set(), [])[0], [])

    def refused(self, actions, held, text, focus=None):
        with self.assertRaises(MirrorError) as refused:
            risk.input_reasons(actions, focus, held, [])
        self.assertEqual(refused.exception.code, 'invalid')
        self.assertIn(text, str(refused.exception))

    def test_space_after_the_focus_may_have_moved_is_refused_with_advice(self):
        click = dict(type='click', x=0, y=0)
        for first, held in [
            ([key('TAB')], set()), ([key('SHIFT', 'TAB')], set()), ([click], set()), ([typed('name\t')], set()),
            ([key('DOWN')], set()), ([dict(type='mouse_down')], set()), ([dict(type='mouse_up')], set()),
            ([key('A', kind='key_down')], set()), ([dict(type='drag', x=0, y=0, to_x=1, to_y=1)], set()),
            ([key('SPACE')], set()), *(([key(mod)], set()) for mod in ('CTRL', 'SHIFT', 'ALT', 'SUPER')),
            ([key('ALT', kind='key_down')], set()), ([key('SHIFT', kind='key_down')], set()),
            ([dict(type='pause', ms=0, modifiers=['ALT'])], set()),
            ([dict(type='move', x=0, y=0, modifiers=['SUPER'])], set()),
            ([dict(type='scroll', dy=1, modifiers=['CTRL'])], set()),
            ([typed('d')], set()), ([typed('d'), dict(type='pause', ms=5)], set()),
            ([key('ALT', kind='key_up')], {'LEFTALT'}), ([key('A', kind='key_up')], {'A'}),
            # Held from an earlier batch: it repeats.
            ([], {'TAB'}), ([], {'A'}), ([], {'LEFTCTRL', 'TAB'}), ([dict(type='pause', ms=5)], {'DOWN'}),
        ]:
            for last in (key('SPACE'), key('CTRL', 'SPACE'), key('SPACE', modifiers=['CTRL']),
                         key('SPACE', kind='key_down')):
                for focus in (field(), field('push button', 'Delete'), None):
                    with self.subTest(first=first, held=held, last=last, focus=focus):
                        self.refused(first + [last], held, 'send it in its own batch', focus)
        self.refused([key('TAB', 'SPACE')], set(), 'send it in its own batch')
        for actions, held in [([key('SPACE')], set()), ([key('CTRL', 'SPACE')], set()),
                              ([key('SPACE', modifiers=['SHIFT'])], set()), ([key('SPACE')], {'LEFTCTRL'}),
                              ([dict(type='move', x=0, y=0), dict(type='scroll', dy=1), key('SPACE')], set()),
                              ([dict(type='pause', ms=5), key('SPACE')], set())]:
            with self.subTest(actions=actions, held=held):
                self.assertEqual(risk.input_reasons(actions, field(), held, [])[0], [])

    def test_a_typed_space_after_a_move_asks_and_is_not_refused(self):
        for first in ([key('TAB')], [dict(type='click', x=0, y=0)], [typed('name\t')],
                      [dict(type='pause', ms=0, modifiers=['ALT'])]):
            with self.subTest(first=first):
                self.assertEqual(risk.input_reasons(first + [typed(' ')], field(), set(), [])[0], [MOVED])
        # A key held from an earlier batch repeats, and letting go of one can move the focus too.
        for first, held in [([], {'TAB'}), ([], {'DOWN'}), ([], {'LEFTSHIFT', 'TAB'}),
                            ([dict(type='pause', ms=5)], {'TAB'}),
                            ([key('ALT', kind='key_up')], {'LEFTALT'}), ([key('TAB', kind='key_up')], {'TAB'})]:
            for focus in (field('menu item', 'Copy'), field('check box', 'Copy'), field('push button', 'OK'), field(), None):
                for text in (' ', 'a b'):
                    with self.subTest(first=first, held=held, focus=focus, text=text):
                        self.assertEqual(risk.input_reasons(first + [typed(text)], focus, held, [])[0], [MOVED])
        self.assertEqual(risk.input_reasons([typed('a b')], field(), {'LEFTSHIFT'}, [])[0], [])

    def test_while_space_or_enter_is_held_only_the_mouse_pauses_and_releases_are_accepted(self):
        click, pause = dict(type='click', x=0, y=0), dict(type='pause', ms=5)
        drag = dict(type='drag', x=0, y=0, to_x=9, to_y=9)
        for name in ('SPACE', 'ENTER', 'KPENTER', 'LINEFEED'):
            down, up = key(name, kind='key_down'), key(name, kind='key_up')
            for action in (key('TAB'), key('CTRL'), key('ALT', kind='key_down'), key('SHIFT', 'TAB'), key('ENTER'),
                           key('SPACE'), key('DOWN', kind='key_down'), typed('d'), typed(' '), typed('\n'),
                           dict(click, modifiers=['CTRL']), dict(pause, modifiers=['ALT']),
                           key(name, kind='key_up', modifiers=['SHIFT'])):
                for actions, held in (([down, action], set()), ([action], {name}), ([pause, action, up], {name})):
                    with self.subTest(actions=actions, held=held):
                        self.refused(actions, held, 'Until key_up releases it', field())
            for actions, held in [([down, drag, up], set()), ([drag], {name}), ([click], {name}), ([up], {name}),
                                  ([pause], {name}), ([dict(type='scroll', dy=1)], {name}), ([up, key('TAB')], {name}),
                                  ([key('CTRL', kind='key_up')], {name, 'LEFTCTRL'})]:
                with self.subTest(actions=actions, held=held):
                    self.assertEqual(risk.input_reasons(actions, field(), held, [])[0], [])
        self.refused([key('SPACE', 'CTRL')], set(), 'Until key_up releases it')
        self.refused([key('ENTER', 'CTRL')], set(), 'Until key_up releases it')     # Ctrl+Enter by repeat
        for name in ('M', 'J', 'O'):                           # Ctrl+M, J and O are Enter to a terminal
            for ctrl in ('LEFTCTRL', 'RIGHTCTRL'):
                with self.subTest(name=name, ctrl=ctrl):
                    self.refused([key('TAB')], {ctrl, name}, 'Until key_up releases it', field())
                    self.refused([key(name, kind='key_down'), typed('d')], {ctrl}, 'Until key_up releases it', field())
                    self.assertEqual(risk.input_reasons([key(name, ctrl, kind='key_up'), key('TAB')], field(),
                                                        {ctrl, name}, [])[0], [])
            self.assertFalse(risk.pressing({name}))
            self.assertFalse(risk.pressing({name, 'LEFTSHIFT'}))

    def test_typing_after_an_action_with_modifiers_asks(self):
        for actions, expected in [([dict(type='pause', ms=0, modifiers=['ALT']), typed('fd')], [MOVED]),
                                  ([key('ALT'), typed('fd')], [MOVED]),
                                  ([dict(type='pause', ms=0), typed('fd')], [])]:
            with self.subTest(actions=actions):
                self.assertEqual(risk.input_reasons(actions, field(), set(), [])[0], expected)

    def test_enter_is_not_judged_by_a_focus_read_that_is_out_of_date(self):
        enters = [key('ENTER'), key('KPENTER'), key('LINEFEED'), key('CTRL', 'M'), key('CTRL', 'J'),
                  key('M', modifiers=['CTRL']), key('ENTER', kind='key_down'), typed('\n')]
        menu, pause = field('menu item', 'Copy'), dict(type='pause', ms=5)
        for before, focus, held in [
            # A key held from an earlier batch, or a release.
            ([], field(), {'A'}), ([], field(), {'DOWN'}), ([], menu, {'TAB'}), ([pause], field('terminal'), {'A'}),
            ([typed('query')], field(), {'A'}), ([], None, {'DOWN'}), ([], field(), {'LEFTSHIFT', 'TAB'}),
            ([key('ALT', kind='key_up')], field(), {'LEFTALT'}), ([key('DOWN', kind='key_up')], field(), {'DOWN'}),
            ([key('SHIFT', kind='key_up'), typed('query')], field(), {'LEFTSHIFT'}),
            # A letter moves the selection of a menu.
            *(([typed('d')], field(role, 'Copy'), set()) for role in (
                'button', 'push button', 'toggle button', 'push button menu', 'menu item', 'check menu item',
                'radio menu item', 'check box', 'radio button', 'switch')),
            ([typed(' ')], menu, set()), ([typed('d'), pause], menu, set()), ([typed('d')], menu, {'LEFTSHIFT'}),
        ]:
            for enter in enters:
                with self.subTest(before=before, focus=focus, held=held, enter=enter):
                    self.assertIn(MOVED, risk.input_reasons([*before, enter], focus, held, [])[0])
        self.assertIn(MOVED, risk.input_reasons([typed('d\n')], menu, set(), [])[0])

    def test_ctrl_pressed_while_m_or_j_is_held_is_enter(self):
        for letter in 'MJ':
            for ctrl in ('LEFTCTRL', 'RIGHTCTRL'):
                press = key(ctrl, kind='key_down')
                for actions, held in (([press], {letter}), ([key(letter, kind='key_down'), press], set()),
                                      ([key(letter, ctrl, kind='key_down')], set())):
                    with self.subTest(actions=actions, held=held):
                        self.assertIn(MOVED, risk.input_reasons(actions, field('terminal'), held, [])[0])
        for actions in ([key('M', kind='key_down'), key('SHIFT', kind='key_down')],
                        [key('M'), key('CTRL', kind='key_down')],
                        [key('A', kind='key_down'), key('CTRL', kind='key_down')]):
            with self.subTest(actions=actions):
                self.assertEqual(risk.input_reasons(actions, field('terminal'), set(), [])[0], [])

    def test_enter_with_a_current_focus_read_gets_no_new_question(self):
        submit = ['Enter may submit or execute input here.']
        for before, focus, held, expected in [
            ([typed('query')], field(), set(), []), ([typed('query')], field('combo box', 'Address'), set(), []),
            ([typed('d')], dict(field('menu item', 'Copy'), editable=True), set(), []),
            ([], field('menu item', 'Copy'), set(), []), ([], field('push button', 'OK'), set(), []),
            ([], field(), {'LEFTSHIFT'}, []),               # a modifier alone does not type
            # These two asked before #182, for another reason.
            ([typed('ls')], field('terminal'), set(), submit), ([typed('ls')], None, set(), submit),
        ]:
            with self.subTest(before=before, focus=focus, held=held):
                self.assertEqual(risk.input_reasons([*before, key('ENTER')], focus, held, [])[0], expected)
        for actions, focus, held in [([typed('d')], field('menu item', 'Copy'), set()), ([typed('d')], field(), {'A'}),
                                     ([key('ALT', kind='key_up'), typed('d')], field(), {'LEFTALT'})]:
            with self.subTest(actions=actions, held=held):
                self.assertEqual(risk.input_reasons(actions, focus, held, [])[0], [])

    def test_everyday_batches_still_do_not_ask(self):
        click = dict(type='click', x=0, y=0)
        everyday = [
            ([typed('hello world')], field()), ([typed('query'), key('ENTER')], field()),
            ([key('CTRL', 'A')], field()), ([key('CTRL', 'C')], field()), ([key('CTRL', 'V')], field()),
            ([key('CTRL', 'Z')], field()), ([key('CTRL', 'S')], field()), ([key('CTRL', 'T')], field()),
            ([key('SUPER', 'SPACE')], field()), ([key('SUPER', 'SPACE')], None), ([key('CTRL', 'SPACE')], field()),
            ([key('SPACE')], field()), ([key('SPACE')], None), ([key('SPACE')], field('document web', 'News')),
            ([key('SPACE')], field('push button', 'Play')), ([key('SPACE')], field('check box', 'Wrap lines')),
            ([key('TAB')], field()), ([key('TAB'), key('TAB')], field()), ([key('ESC')], field()),
            ([key('DOWN'), key('DOWN'), key('UP')], field('list')), ([key('PAGEDOWN')], None),
            ([key('BACKSPACE')], field()), ([key('DELETE')], field('text')), ([key('KPDOT')], field('entry')),
            ([key('SHIFT', 'ENTER')], field()), ([key('LINEFEED')], field()), ([key('KPENTER')], field()),
            ([key('F5')], None), ([key('ALT', 'TAB')], None), ([key('SUPER', '1')], None),
            ([click], None), ([dict(click, modifiers=['CTRL'])], None), ([dict(click, modifiers=['SHIFT'])], None),
            ([dict(type='scroll', dy=3, modifiers=['CTRL'])], None),
            ([dict(type='drag', x=0, y=0, to_x=9, to_y=9, modifiers=['ALT', 'SUPER'])], None),
            ([click, key('TAB')], field()), ([click, key('CTRL', 'A')], field()),
        ]
        self.assertEqual(len(everyday), 37)
        for actions, focus in everyday:
            with self.subTest(actions=actions, focus=focus):
                self.assertEqual(risk.input_reasons(actions, focus, set(), []), ([], set()))


# -- The gate in front of an input batch (step 7): api level ---------------------------------------

import tempfile                                             # noqa: E402
from unittest.mock import patch                             # noqa: E402

from ai_mirror import a11y, api, ask, control, host, index  # noqa: E402
from ai_mirror.input import encode                          # noqa: E402
from test_invariants import REAL_BINDS, Base, FakeHelper, grant  # noqa: E402
from test_risk_ask import Acc, OTHER, WINDOW, desk          # noqa: E402

CTRL_DOWN, ENTER, CTRL_W, A_DOWN, A_UP = 'K 29 1', 'P 28', 'P 29 17', 'K 30 1', 'K 30 0'


class InputGate(Base):
    """`input`: a risky batch waits for the owner before one line is sent, and a no sends nothing."""

    def setUp(self):
        super().setUp()
        self.generation = grant()['generation']
        self.helper, self.batches, self.asked, self.error = FakeHelper(), [], [], None
        self.addCleanup(control.clear_held)     # the record of held keys outlives a test that ends with one down
        self.focus, self.binds = WINDOW, []
        real = control.run_batch

        def run_batch(lines, generation, **settings):
            self.batches.append(list(lines))
            return real(lines, generation, self.helper, **settings)

        for target, name, replacement in (
                (control, 'run_batch', run_batch),
                (host, 'focused_address', lambda: self.focus),
                (host, 'layers', lambda: []),
                (host, 'windows', lambda *a, **k: [{'address': WINDOW, 'pid': 100, 'class': 'mail', 'title': 'Mail'}])):
            self.enterContext(patch.object(target, name, replacement))
        # create=True: on the parent of this step neither exists, and the cases must fail on behaviour.
        self.enterContext(patch.object(api, '_close_binds', lambda: self.binds, create=True))
        self.enterContext(patch.object(api, 'FOCUS_WAIT', 0.1, create=True))
        self.search = Acc('entry', 'Search', states=('focused',))
        self.body = Acc('entry', 'Body', states=('multi-line',))
        self.to, self.to_twin = Acc('entry', 'To'), Acc('entry', 'To')
        self.secret = Acc('password text', 'Account')
        self.fields = (self.search, self.body, self.to, self.to_twin, self.secret)
        desk(self, *self.fields)

    def focus_on(self, field):
        for other in self.fields:
            other.states.discard('focused')
        if field is not None:
            field.states.add('focused')

    def sent(self):
        return [line for line in self.helper.sent if line != 'C']

    def send(self, actions, reply=None, window=WINDOW, **settings):
        """Send one batch. reply None: it must not ask. Otherwise 'confirm', 'deny' or a function."""
        def answer(_):
            request = ask._load()
            self.asked.append({'sent': self.sent(), 'batches': len(self.batches), 'role': request['role'],
                               'rule': request['rule'], 'reason': request['reason']})
            if reply is None:
                ask.ui('deny', request['id'], via='dialog-click')
            elif callable(reply):
                reply()
                ask.ui('confirm', request['id'], via='dialog-click')
            else:
                ask.ui(reply, request['id'], via='dialog-click')

        args = {'actions': actions, 'generation': self.generation, **({'window': window} if window else {})}
        self.error = None
        with patch.object(ask, '_wait', answer):
            try:
                result = api.run('input', args, by='agent', **settings)
            except MirrorError as exc:
                self.error, result = exc, None
        if reply is None:
            self.assertEqual(self.asked, [], 'this batch must not ask')
        return result

    def code(self):
        return getattr(self.error, 'code', None)

    def test_a_line_break_never_reaches_run_batch_before_the_answer_and_never_on_a_no(self):
        self.send([{'type': 'type', 'text': 'a\nb'}], 'deny')
        self.assertEqual(self.batches, [], '`run_batch` was not called')
        self.assertEqual((self.code(), self.sent()), ('declined', []))
        self.send([{'type': 'type', 'text': 'a\nb'}], 'confirm')
        self.assertEqual([a['batches'] for a in self.asked], [0, 0])
        self.assertEqual(self.sent(), ['T a', ENTER, 'T b'])
        self.assertEqual(control.read_state()['generation'], self.generation)

    def test_handoff_invalidates_pending_risk_answer(self):
        self.enterContext(patch.object(control, 'signal_helpers'))
        control.register_server()
        self.addCleanup(control.unregister_server)
        for resume in (False, True):
            with self.subTest(resume=resume):
                self.generation = grant()['generation']

                def handoff():
                    state = control.set_owner('handoff', 'agent')
                    if resume:
                        control.resume_handoff(state['handoff']['id'])

                self.send([typed('a\nb')], handoff)
                self.assertEqual(self.code(), 'not_owner')
                self.assertEqual((self.batches, self.sent()), ([], []))
                control.set_owner('off', 'human')

    def test_a_query_and_enter_in_a_single_line_field_runs_at_once(self):
        self.send([{'type': 'type', 'text': 'query'}, key('ENTER')])
        self.assertEqual(self.sent(), ['T query', ENTER])
        self.assertFalse(ask._path().exists())

    def test_enter_asks_in_a_multi_line_field_and_with_unknown_focus(self):
        self.focus_on(self.body)
        self.send([key('ENTER')], 'deny')
        self.focus_on(None)
        self.send([key('ENTER')], 'deny')
        self.assertEqual([(a['role'], a['sent']) for a in self.asked], [('entry', []), ('unknown', [])])
        self.assertEqual(self.sent(), [])

    def test_typing_into_a_password_field_asks(self):
        self.focus_on(self.secret)
        self.send([{'type': 'type', 'text': 'hunter2'}], 'deny')
        self.assertEqual((len(self.asked), self.code(), self.sent()), (1, 'declined', []))
        self.assertNotIn('hunter2', ask.__name__ + (control.root() / 'audit.jsonl').read_text())

    def test_a_tab_inside_one_type_action_asks_before_any_line(self):
        self.send([{'type': 'type', 'text': 'name\tsecret'}], 'confirm')
        self.assertEqual([a['sent'] for a in self.asked], [[]])
        self.assertEqual(self.sent(), ['T name', 'P 15', 'T secret'])

    def test_after_a_yes_the_target_must_hold_focus_again_within_the_wait(self):
        def lose_focus():
            self.focus = OTHER

        self.send([{'type': 'type', 'text': 'a\nb'}], lose_focus)
        self.assertEqual((self.code(), self.sent()), ('wrong_target', []))

    def test_after_a_yes_a_changed_focused_element_is_stale(self):
        self.send([{'type': 'type', 'text': 'a\nb'}], lambda: self.focus_on(self.body))
        self.assertEqual((self.code(), self.sent()), ('stale_node', []))

    def test_two_fields_that_look_the_same_are_still_two_fields(self):
        self.focus_on(self.to)
        self.send([{'type': 'type', 'text': 'a\nb'}], lambda: self.focus_on(self.to_twin))
        self.assertEqual((self.code(), self.sent()), ('stale_node', []))

    def test_ctrl_held_from_one_batch_makes_the_next_enter_a_send(self):
        self.send([key('CTRL', kind='key_down')])
        self.assertEqual(control.held_keys(self.generation), {'LEFTCTRL'})
        self.send([key('ENTER')], 'confirm')
        self.assertIn('send', self.asked[0]['reason'])
        self.assertEqual(self.asked[0]['sent'], [CTRL_DOWN])
        # The question released Ctrl; after the yes it goes down again first, so the combo is the approved one.
        self.assertEqual(self.sent(), [CTRL_DOWN, CTRL_DOWN, ENTER])
        self.assertEqual(control.held_keys(self.generation), {'LEFTCTRL'})

    def test_a_no_to_that_enter_sends_nothing_and_forgets_ctrl(self):
        self.send([key('CTRL', kind='key_down')])
        self.send([key('ENTER')], 'deny')
        self.assertEqual((self.code(), self.sent()), ('declined', [CTRL_DOWN]))
        self.assertEqual(control.held_keys(self.generation), set())
        self.asked.clear()
        self.send([key('ENTER')])                           # Ctrl is up: a plain Enter in the search field
        self.assertEqual(self.sent(), [CTRL_DOWN, ENTER])

    def test_a_carried_ordinary_key_is_never_pressed_again(self):
        self.send([key('A', kind='key_down')])
        self.send([key('CTRL', 'W'), key('A', kind='key_up')], 'confirm')
        self.assertEqual(self.sent(), [A_DOWN, CTRL_W, A_UP])
        self.assertEqual(control.held_keys(self.generation), set())

    def test_a_batch_that_fails_or_is_cancelled_leaves_no_held_key(self):
        cancelled = MirrorError('cancelled', 'request cancelled')
        for failure in ('ERR bad', cancelled):
            with self.subTest(failure=failure):
                self.helper.sent.clear()
                self.helper.acks = ['OK', failure]
                self.send([key('CTRL', kind='key_down'), key('SHIFT', kind='key_down')])
                self.assertIsNotNone(self.error)
                self.assertEqual(control.held_keys(self.generation), set())
                self.send([key('ENTER')])                   # judged without Ctrl: it does not ask
                self.assertEqual(self.sent()[-1], ENTER)

    def test_a_pointer_only_batch_reads_no_focus_and_does_not_ask(self):
        self.stub_pointer_scene()
        with patch.object(a11y, 'focused', side_effect=AssertionError('focus was read'), create=True):
            self.send([{'type': 'move', 'x': 5, 'y': 5}, {'type': 'scroll', 'dy': 1}], window=None)
        self.assertIsNone(self.error)
        self.assertEqual(len(self.batches), 1)

    def test_a_close_bind_from_the_index_asks(self):
        self.binds = ['SUPER + W']
        self.send([key('SUPER', 'W')], 'deny')
        self.assertEqual((len(self.asked), self.code(), self.sent()), (1, 'declined', []))

    def test_unknown_shortcuts_ask_before_a_chord_and_an_unattended_server_refuses_it(self):
        self.binds = [getattr(risk, 'UNREAD_BINDS', '?')]
        self.send([key('SUPER', 'T')], 'deny')
        self.assertEqual((len(self.asked), self.code(), self.sent()), (1, 'declined', []))
        self.send([key('SUPER', 'T')], 'confirm')
        self.assertEqual((self.code(), self.sent()), (None, ['P 125 20']))
        self.helper.sent.clear()
        self.asked.clear()
        for keys in [('SUPER', 'T'), ('F12',), ('SHIFT', 'F4')]:
            self.send([key(*keys)], unattended=(Path('/policy'), 'signature'))
            self.assertEqual((self.code(), self.sent()), ('declined', []))
        self.assertFalse(ask._path().exists())
        self.send([key('TAB')])
        self.assertEqual((self.code(), self.sent()), (None, ['P 15']))

    def test_an_unattended_server_refuses_a_risky_batch_without_a_dialog(self):
        self.send([{'type': 'type', 'text': 'a\nb'}], unattended=(Path('/policy'), 'signature'))
        self.assertEqual((self.code(), self.sent(), self.batches), ('declined', [], []))
        self.assertFalse(ask._path().exists())

    def test_the_gate_sits_after_the_grant_check(self):
        control.set_owner('off', 'human')
        self.send([{'type': 'type', 'text': 'a\nb'}])
        self.assertEqual((self.code(), self.sent()), ('not_owner', []))

    # -- #182 ----------------------------------------------------------------------------------------

    def test_an_ordinary_key_in_modifiers_sends_nothing(self):
        self.stub_pointer_scene()
        for action in ({'type': 'click', 'x': 5, 'y': 5, 'modifiers': ['SPACE']},
                       {'type': 'pause', 'ms': 5, 'modifiers': ['CTRL', 'W']},
                       {'type': 'move', 'x': 5, 'y': 5, 'modifiers': ['TAB']}):
            with self.subTest(action=action):
                with self.assertRaisesRegex(ValueError, 'only CTRL, SHIFT, ALT and SUPER'):
                    self.send([action], window=None)
                self.assertEqual((self.batches, self.sent()), ([], []))

    def test_while_an_ordinary_key_is_held_every_batch_names_its_window(self):
        self.send([key('W', kind='key_down')])
        self.assertEqual(control.held_keys(self.generation), {'W'})
        for batch in ([{'type': 'pause', 'ms': 5, 'modifiers': ['CTRL']}], [{'type': 'click', 'x': 5, 'y': 5}],
                      [{'type': 'scroll', 'dy': 1}], [{'type': 'pause', 'ms': 5}]):
            with self.subTest(batch=batch):
                self.send(batch, window=None)
                self.assertEqual(self.code(), 'invalid')
                self.assertIn('W is still held', str(self.error))
                self.assertEqual((len(self.batches), self.sent()), (1, ['K 17 1']))
        self.assertEqual(control.held_keys(self.generation), {'W'})    # a refusal changes nothing
        # The window it names must be the one that has the keyboard, for a pause and a click as well.
        for window in ('0xdeadbeef', 'not an address', OTHER):
            for batch in ([{'type': 'pause', 'ms': 5}], [{'type': 'click', 'x': 5, 'y': 5}]):
                with self.subTest(window=window, batch=batch):
                    self.helper.sent.clear()
                    self.batches.clear()
                    self.send([key('W', kind='key_down')])
                    self.send(batch, window=window)
                    self.assertEqual(self.code(), 'wrong_target')
                    self.assertEqual((len(self.batches), self.sent()), (1, ['K 17 1']))
        self.send([key('W', kind='key_down')])
        self.send([{'type': 'pause', 'ms': 5}])                        # with its window it runs
        self.assertIsNone(self.error)
        self.send([key('W', kind='key_up')])
        self.stub_pointer_scene()
        self.send([{'type': 'move', 'x': 5, 'y': 5}], window=None)     # released: pointer batches are free again
        self.assertIsNone(self.error)

    def test_a_held_key_is_released_when_its_window_lost_the_keyboard(self):
        # As when run_batch refuses: the key must not go on typing into the window that has the focus now.
        self.enterContext(patch.object(control, 'HELPER', self.helper))
        for batch in ([key('W', kind='key_up')], [typed('a')], [{'type': 'pause', 'ms': 5}]):
            with self.subTest(batch=batch):
                self.focus = WINDOW
                self.helper.sent.clear()
                self.send([key('W', kind='key_down')])
                self.focus = OTHER
                self.send(batch)
                self.assertEqual((self.code(), self.helper.sent), ('wrong_target', ['K 17 1', 'C']))
                self.assertEqual(control.held_keys(self.generation), set())

    def test_a_typed_space_asks_while_a_key_is_held_and_after_a_release(self):
        self.focus_on(None)
        desk(self, *self.fields, Acc('menu item', 'Copy', states=('focused',)))
        for down, batch in (('DOWN', [typed(' ')]), ('ALT', [key('ALT', kind='key_up'), typed(' ')])):
            with self.subTest(down=down):
                self.asked.clear()
                self.send([key(down, kind='key_down')])
                sent = self.sent()
                self.send(batch, 'deny')
                self.assertEqual((self.code(), self.sent()), ('declined', sent))
                self.assertEqual(self.asked[0]['reason'], MOVED)

    def test_enter_asks_while_a_key_is_held_and_after_a_release(self):
        for down, batch in (('DOWN', [key('ENTER')]), ('ALT', [key('ALT', kind='key_up'), key('ENTER')])):
            with self.subTest(down=down):
                self.asked.clear()
                self.send([key(down, kind='key_down')])
                sent = self.sent()
                self.send(batch, 'deny')
                self.assertEqual((self.code(), self.sent()), ('declined', sent))
                self.assertEqual(self.asked[0]['reason'], MOVED)

    def test_a_held_modifier_alone_still_needs_no_window(self):
        self.stub_pointer_scene()
        self.send([key('CTRL', kind='key_down'), key('SHIFT', kind='key_down')])
        self.send([{'type': 'move', 'x': 5, 'y': 5}, {'type': 'scroll', 'dy': 1}], window=None)
        self.assertIsNone(self.error)

    def test_space_after_tab_in_one_batch_sends_nothing_and_asks_nobody(self):
        self.send([key('TAB'), key('SPACE')])
        self.assertEqual((self.code(), self.batches, self.sent()), ('invalid', [], []))
        self.assertIn('send it in its own batch', str(self.error))
        self.send([key('TAB')])
        self.send([key('SPACE')])                                       # alone, judged against the focus read now
        self.assertEqual(self.sent(), ['P 15', 'P 57'])

    def test_an_editable_check_box_takes_space_as_text(self):
        for states, asks in ((('focused',), True), (('focused', 'editable'), False)):
            with self.subTest(states=states):
                self.asked.clear()
                self.focus_on(None)
                desk(self, *self.fields, Acc('check box', 'Delete after sending', states=states))
                self.send([key('SPACE')], 'deny')
                self.assertEqual(self.code(), 'declined' if asks else None)

    def test_while_space_or_enter_is_held_nothing_else_is_pressed_in_a_later_batch(self):
        for name in ('SPACE', 'ENTER'):
            with self.subTest(name=name):
                self.send([key(name, kind='key_down')])
                sent = self.sent()
                for batch in ([key('TAB')], [key('CTRL', kind='key_down')], [{'type': 'type', 'text': 'd'}],
                              [{'type': 'pause', 'ms': 5, 'modifiers': ['ALT']}]):
                    self.send(batch)
                    self.assertEqual((self.code(), self.sent()), ('invalid', sent))
                self.send([key(name, kind='key_up')])
                self.assertIsNone(self.error)

    def test_a11y_act_is_refused_while_space_or_enter_is_held(self):
        args = {'node': 'x', 'action': 'focus', 'generation': self.generation}
        with patch.object(a11y, 'act', return_value={'ok': True}) as act:
            for name in ('SPACE', 'KPENTER'):
                with self.subTest(name=name):
                    self.send([key(name, kind='key_down')], None if name == 'SPACE' else 'confirm')
                    self.assertIsNone(self.error)
                    with self.assertRaises(MirrorError) as refused:
                        api.run('a11y_act', args, by='agent')
                    self.assertEqual(refused.exception.code, 'invalid')
                    act.assert_not_called()
                    self.send([key(name, kind='key_up')])
            self.send([key('CTRL', kind='key_down'), key('M', kind='key_down')], 'confirm')     # Enter by another name
            self.asked.clear()
            with self.assertRaises(MirrorError) as refused:
                api.run('a11y_act', args, by='agent')
            self.assertEqual(refused.exception.code, 'invalid')
            self.send([key('CTRL', 'M', kind='key_up')])
            self.send([key('DELETE', kind='key_down')])
            with self.assertRaisesRegex(MirrorError, 'Delete is held down'):
                api.run('a11y_act', args, by='agent')
            act.assert_not_called()
            self.send([key('DELETE', kind='key_up')])
            self.send([key('A', kind='key_down')])          # only Space, Enter and Delete act on what gets the focus
            api.run('a11y_act', args, by='agent')
            act.assert_called_once()

    def test_nothing_moves_the_focus_while_space_enter_or_delete_is_held(self):
        window = {'address': OTHER, 'action': 'focus', 'generation': self.generation}
        launch = {'argv': ['true'], 'generation': self.generation}
        with patch.object(api, '_window', return_value={'ok': True}) as moved, \
                patch.object(api, '_launch', return_value={'ok': True}) as launched:
            for name in ('SPACE', 'KPENTER', 'DELETE'):
                self.send([key(name, kind='key_down')], 'confirm' if name == 'KPENTER' else None)
                for op, args in (('window', window), ('launch', launch)):
                    with self.subTest(name=name, op=op):
                        with self.assertRaisesRegex(MirrorError, 'held down') as refused:
                            api.run(op, args, by='agent')
                        self.assertEqual(refused.exception.code, 'invalid')
                self.send([key(name, kind='key_up')])
                self.asked.clear()
            moved.assert_not_called()
            launched.assert_not_called()
            self.send([key('A', kind='key_down')])
            api.run('window', window, by='agent')
            api.run('launch', launch, by='agent')
            moved.assert_called_once()
            launched.assert_called_once()

    def test_space_on_a_risky_menu_item_asks_with_ctrl_too(self):
        item = Acc('menu item', 'Delete', states=('focused',))
        self.focus_on(None)
        desk(self, *self.fields, item)
        for keys in (('SPACE',), ('CTRL', 'SPACE'), ('ALT', 'SPACE')):
            with self.subTest(keys=keys):
                self.asked.clear()
                self.send([key(*keys)], 'deny')
                self.assertEqual((self.code(), self.sent(), self.asked[0]['role']), ('declined', [], 'menu item'))

    def test_line_feed_and_shift_keypad_dot_ask_like_enter_and_delete(self):
        self.focus_on(self.body)
        self.send([key('LINEFEED')], 'deny')
        self.assertEqual((self.code(), self.sent()), ('declined', []))
        self.asked.clear()
        self.send([key('SHIFT', 'KPDOT')], 'deny')
        self.assertEqual((self.code(), self.sent()), ('declined', []))
        self.assertIn('delete', self.asked[0]['reason'])


class CloseBinds(Base):
    LUA = '''
o.bind("SUPER + W", "Close window", function() close_it() end)
o.bind("SUPER + SHIFT + E", "Leave", "hyprctl dispatch exit")
o.bind("SUPER + F6", "Stop it", hl.dsp.window.signal({ signal = 15 }))
o.bind("SUPER + ALT + N", "nixarchy packages", "omarchy-shell shell toggle nixarchy.pkg '{}'")
o.bind("SUPER + " .. key, "Close group " .. group, function() end)
'''

    RECORDED = (Path(__file__).parent / 'fixtures/hyprland_binds.txt').read_text()     # Hyprland 0.57, a small part
    ROW = ('bind\n\tflags: {}\n\tmodmask: {}\n\tsubmap: {}\n\tkey: {}\n\tkeycode: 0\n\tcatchall: {}\n'
           '\tdescription: {}\n\tdispatcher: {}\n\targ: 7\n\n')

    def setUp(self):
        super().setUp()
        self.clock, self.reads, self.instance, self.reply = 100.0, [], 'granted_sig', self.RECORDED
        for target, name, replacement in (
                (api, '_CLOSE_BINDS', None), (host, 'binds', REAL_BINDS), (host, '_ipc', self.ipc),
                (control, 'monotonic', lambda: self.clock), (control, 'held_keys', lambda generation: set()),
                (control, 'read_state', lambda: {'instance': self.instance}),
                (index, 'HYPR_DIR', Path(self.enterContext(tempfile.TemporaryDirectory())))):
            self.enterContext(patch.object(target, name, replacement, create=True))

    def ipc(self, signature, request, *_):
        self.reads.append((signature, request))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def row(self, modmask, key, description='Close window', dispatcher='HL.Dispatcher(close)', flags='', submap='',
            catchall='false'):
        return self.ROW.format(flags, modmask, submap, key, catchall, description, dispatcher)

    def asks(self, *keys, action=None):
        """What the real gate asks about this chord, from the reply that Hyprland gives."""
        actions, asked = [action or key(*keys)], []
        with patch.object(ask, 'action', lambda request, *a, **k: asked.append(request['reason'])):
            api._input_gate(actions, *encode(actions, with_owners=True), None, 1, None, None)
        return asked

    def test_what_hyprland_reports_as_closing_asks_and_the_rest_does_not(self):
        for keys in [('SUPER', 'W'), ('SUPER', 'Q'), ('CTRL', 'ALT', 'DELETE'), ('SUPER', 'ESC'), ('SUPER', 'CTRL', 'P'),
                     ('POWER',)]:
            with self.subTest(keys=keys):
                self.assertEqual(self.asks(*keys), [risk.CLOSE_BIND])
        for keys in [('SUPER', 'SPACE'), ('SUPER', 'SHIFT', 'F23'), ('SUPER', 'SHIFT', 'W'), ('SUPER', 'CTRL', 'L'),
                     ('SUPER', '1'), ('SUPER', 'F'), ('SUPER', 'CTRL', 'T'), ('SUPER', 'CTRL', 'I'), ('SUPER', 'C'),
                     ('SUPER', 'T'), ('CTRL', 'DELETE'), ('MUTE',), ('A',), ('F5',)]:
            with self.subTest(keys=keys):
                self.assertEqual(self.asks(*keys), [])
        self.assertEqual(self.asks(action=dict(type='scroll', dy=1, modifiers=['SUPER'])), [])
        self.assertEqual(self.reads, [('granted_sig', 'binds')], 'read once, from the instance of the grant')

    def test_every_kind_of_closing_row_asks(self):
        for rows, keys in [
            (self.row(0, 'F5', '', 'HL.Dispatcher(exit)'), ('F5',)),
            (self.row(64, 'F6', 'Stop it', 'HL.Dispatcher(signal)'), ('SUPER', 'F6')),
            (self.row(64, 'F7', 'Stop it', 'HL.Dispatcher(kill)'), ('SUPER', 'F7')),
            (self.row(1, 'F8', 'Sign out', 'function: 0x55d0c0ffee00'), ('SHIFT', 'F8')),
            (self.row(64, 'F9', flags='locked, ignore_mods'), ('SUPER', 'SHIFT', 'F9')),
            (self.row(64, 'X', submap='resize', flags='submap_universal'), ('SUPER', 'X')),
            (self.row(64, 'XF86Eject'), ('SUPER', 'E')),
        ]:
            with self.subTest(keys=keys):
                self.reply, self.clock = self.RECORDED + rows, self.clock + 10
                self.assertEqual(self.asks(*keys), [risk.CLOSE_BIND])

    def test_a_row_that_no_press_can_fire_does_not_ask(self):
        for rows in (self.row(64, 'X', submap='resize'), self.row(64, '', flags='catch_all', catchall='true'),
                     self.row(64 | 128, 'X'), self.row(64 | 2, 'X'), self.row(0, 'XF86Eject'),
                     self.row(64, 'X', 'Leave', 'function: 0x55d0c0ffee00')):
            with self.subTest(rows=rows):
                self.reply, self.clock = self.RECORDED + rows, self.clock + 10
                self.assertEqual(self.asks('SUPER', 'X') + self.asks('X'), [])

    def test_a_bare_mouse_button_and_a_scroll_step_are_judged_by_the_gate(self):
        self.reply = self.RECORDED + self.row(0, 'mouse:275') + self.row(64, 'mouse_left')
        click, scroll = dict(type='click', x=1, y=1), dict(type='scroll', dx=-1)
        self.assertEqual(self.asks(action=dict(click, button='back')), [risk.CLOSE_BIND])
        self.assertEqual(self.asks(action=dict(scroll, modifiers=['SUPER'])), [risk.CLOSE_BIND])
        for action in (click, scroll, dict(scroll, dx=1, modifiers=['SUPER']), dict(type='move', x=1, y=1)):
            self.assertEqual(self.asks(action=action), [])
        self.reply, self.clock = self.RECORDED + self.row(0, 'mouse_up'), self.clock + 10
        self.assertEqual(self.asks(action=dict(type='scroll', dy=-1)), [risk.CLOSE_BIND])
        self.assertEqual(self.asks(action=dict(type='scroll', dy=1)), [])

    def test_the_spelling_of_a_label_does_not_matter(self):
        for label, asks in [
            ('System menu', True), ('system-menu', True), ('SystemMenu', True), ('Open the system_menu', True),
            ('Power menu…', True), ('Power-menu', True), ('Powermenu', True), ('power_menu', True), ('Power', True),
            ('Power panel', True), ('power-panel', True), (' power ', True), ('Sign out', True), ('Log-off', True),
            ('Signout', True), ('End session', True), ('Logout', True), ('close_window', True), ('Kill-active', True),
            ('Terminate window', True), ('Restart computer', True), ('Turn off the computer', True), ('Shut-down', True),
            ('Power  menu', True), ('Power - menu', True), ('Log  out', True), ('Power…', True), ('Closes window', True),
            ('End the current session', True), ('Halt', True), ('Restart', True), ('Restart system', True),
            ('Log me out', True), ('Logging out', True), ('Session menu', True), ('Power options', True),
            ('End Hyprland session', True), ('Shut the computer down', True), ('Restart Hyprland', True),
            ('Shut the lid', False), ('Send session link', False), ('Logging', False), ('Power option', False),
            ('Restart system audio', False), ('Restart the bar', False), ('Closed captions', False),
            ('Omarchy menu', False), ('Theme menu', False), ('Cycle power profile', False), ('Power profile menu', False),
            ('Lock system', False), ('Toggle system audio', False), ('Design a logo', False), ('Signal', False),
            ('Restart Waybar', False), ('Turn off touchpad', False), ('Suspend', False), ('Sessions menu', False),
        ]:
            with self.subTest(label=label):
                self.reply, self.clock = self.row(64, 'X', label, 'HL.Dispatcher(global)'), self.clock + 10
                self.assertEqual(bool(self.asks('SUPER', 'X')), asks)

    def test_a_command_behind_a_harmless_label_is_judged_too(self):
        for command, asks in [
            ('wlogout', True), ('hyprshutdown', True), ('pkill -x Hyprland', True), ('killall Hyprland', True),
            ('uwsm stop', True), ('omarchy-shell shell toggle nixarchy.powermenu', True), ('omarchy-menu system', True),
            ('omarchy-menu', False), ('omarchy-menu theme', False), ('pkill waybar; hyprctl reload', False),
            ('pkill -f hyprlandsettings', False), ('power-profile-next', False), ('uwsm app -- foot', False),
        ]:
            with self.subTest(command=command):
                self.assertEqual(api._asks('Leave', command), asks)

    def test_hyprland_0_56_prints_no_flags(self):
        # bindsRequest there writes `bind` and a letter for some flags; none of them is for ignore_mods.
        def old(kind, modmask, key, description, submap='', dispatcher='__lua'):
            return (f'{kind}\n\tmodmask: {modmask}\n\tsubmap: {submap}\n\tkey: {key}\n\tkeycode: 0\n\tcatchall: false\n'
                    f'\tdescription: {description}\n\tdispatcher: {dispatcher}\n\targ: 12\n\n')
        self.reply = good = (old('bindld', 64, 'W', 'Close window') + old('binde', 0, 'F9', 'Volume up')
                             + old('bind', 64, 'K', '', dispatcher='killactive') + old('bindd', 0, 'X', 'Close', 'resize'))
        for keys, asks in [(('SUPER', 'W'), True), (('SUPER', 'SHIFT', 'W'), True), (('SUPER', 'K'), True),
                           (('W',), False), (('X',), False), (('CTRL', 'C'), False), (('CTRL', 'V'), False),
                           (('F5',), False), (('F9',), False)]:
            with self.subTest(keys=keys):
                self.assertEqual(self.asks(*keys), [risk.CLOSE_BIND] if asks else [])
        self.instance = 'another'
        for reply in (good[:-1], good + self.row(64, 'X'), good.replace('modmask: 64', 'modmask: x', 1)):
            self.reply = reply
            self.assertEqual(self.asks('SUPER', 'T'), [risk.UNKNOWN_BINDS])

    def test_a_list_is_fresh_then_the_last_good_one_then_unknown(self):
        close_w, close_x, unknown = self.row(64, 'W'), self.row(64, 'X'), [risk.UNKNOWN_BINDS]
        self.reply = close_w
        self.assertEqual(self.asks('SUPER', 'W'), [risk.CLOSE_BIND])
        self.reply, self.clock = close_x, self.clock + 9.9
        self.assertEqual((self.asks('SUPER', 'X'), len(self.reads)), ([], 1), 'fresh: not read again')
        self.clock += 0.1
        self.assertEqual((self.asks('SUPER', 'X'), len(self.reads)), ([risk.CLOSE_BIND], 2))
        self.reply, good = FileNotFoundError('no socket'), self.clock
        self.clock = good + 600
        self.assertEqual((self.asks('SUPER', 'X'), self.asks('SUPER', 'T')), ([risk.CLOSE_BIND], []))
        self.instance = 'restarted_sig'
        self.assertEqual(self.asks('SUPER', 'T'), unknown, 'never the list of another instance')
        self.instance, self.clock = 'granted_sig', good + 600.1
        self.assertEqual(self.asks('SUPER', 'T'), unknown, 'the last good list has an age limit')
        self.reply = close_x
        self.assertEqual(self.asks('SUPER', 'T'), [], 'a good read ends it')

    def test_a_list_that_cannot_be_read_is_never_empty_and_the_files_still_count(self):
        (index.HYPR_DIR / 'bindings.lua').write_text('o.bind("SHIFT + PAUSE", "Close window", hl.dsp.window.close())\n')
        recorded = self.RECORDED
        for reply in (FileNotFoundError('no socket'), ConnectionRefusedError(), TimeoutError('slow'),
                      ConnectionResetError('no reply'), ValueError('too large'),
                      UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'x'), 'unknown request', '[]', '\n\n',
                      recorded[:-1], recorded[:-3], recorded[:len(recorded) // 2], recorded + 'bind\n',
                      recorded.replace('\tflags: \n', '', 1), recorded.replace('modmask: 64', 'modmask: x', 1),
                      recorded.replace('description: Terminal', 'description: Term\ninal', 1)):
            with self.subTest(reply=str(reply)[-40:]):
                self.reply = reply
                self.assertEqual(self.asks('SUPER', 'T'), [risk.UNKNOWN_BINDS])
                self.assertEqual(self.asks('F5'), [risk.UNKNOWN_BINDS])
                self.assertEqual(self.asks('SHIFT', 'PAUSE'), [risk.CLOSE_BIND])
                self.assertEqual(self.asks('CTRL', 'W'), [risk.CLOSE_BIND])
                self.assertEqual(self.asks('A'), [])

    def test_the_index_of_keys_holds_only_what_the_files_say(self):
        (index.HYPR_DIR / 'bindings.lua').write_text(self.LUA)
        with patch.object(index, 'sh', lambda *a, **k: '[{}, {}]'):
            api._close_binds()
            keys = index.keys()
        self.assertEqual([b['source'] for b in keys['binds']], ['bindings.lua'] * 5)

    def test_binds_that_close_a_window_or_end_the_session_are_found_by_label_or_command(self):
        self.reply = self.row(64, 'E', 'Files', 'HL.Dispatcher(global)')
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'bindings.lua').write_text(self.LUA)
            with patch.object(index, 'HYPR_DIR', Path(tmp)):
                self.assertEqual(sorted(api._close_binds()), ['SUPER + F6', 'SUPER + SHIFT + E', 'SUPER + W'])
            with patch.object(index, 'HYPR_DIR', Path(tmp) / 'missing'):
                self.assertEqual(api._close_binds(), [])
