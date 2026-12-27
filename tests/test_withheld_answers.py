"""#182 O8 and O9: a withheld title answers no predicate, and "gone" is never confirmed on withheld evidence."""
import json
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

from test_invariants import Base, grant
from test_a11y_collection import FakeAtspi, FakeNode

from ai_mirror import a11y, a11y_probe, api, control, host, mcp, privacy, wait

BANK = {'class': 'chrome-paypal.com__-Default', 'title': 'Summary 4417', 'address': '0xb', 'pid': 42, 'mapped': True,
        'at': [0, 0], 'size': [800, 600], 'workspace': {'name': '1'}}
MAIL = {'class': 'foot', 'title': 'Inbox (3)', 'address': '0xa', 'pid': 7, 'mapped': True,
        'at': [800, 0], 'size': [800, 600], 'workspace': {'name': '1'}}
WITHHELD_ROW = '<withheld: a banking or payment page>'


def same(result):
    """What an agent can compare between two guesses: everything but the clock."""
    return {k: v for k, v in result.items() if k not in ('waited_ms', 'polls')}


class Rows(Base):
    """host.rows is the one place a title is withheld, and wait reads it through its own seam."""

    def test_windows_is_rows_of_the_reply_and_says_nothing_more(self):
        clients = [BANK, MAIL | {'title': 'My password'}, MAIL | {'mapped': False, 'title': 'ghost'}]
        with patch.object(host, 'ctl', return_value=json.dumps(clients)):
            shown = host.windows()
        self.assertEqual(shown, host.rows(clients))
        self.assertEqual([r['title'] for r in shown], [WITHHELD_ROW, '<withheld: a credential or one-time code>'])
        for row in shown:
            self.assertFalse({'by_title', 'mapped'} & row.keys())
        with self.assertRaises(ValueError):
            host.rows({'not': 'a list'})

    def test_the_verdict_by_title_is_taken_on_the_raw_title(self):
        def by_title(**row):
            row, = host.rows([BANK | row], unmapped=True)
            return row['private'] is not None, row['by_title']
        self.assertEqual(by_title(), (True, False))
        self.assertEqual(by_title(title='My bank'), (True, True))
        self.assertEqual(by_title(**{'class': 'foot', 'title': 'My bank'}), (True, True))
        self.assertEqual(by_title(**{'class': 'org.keepassxc.KeePassXC', 'title': 'Database'}), (True, False))
        self.assertEqual(by_title(**{'class': None, 'title': 'My bank'}), (True, False))
        self.assertEqual(by_title(**{'class': 'foot'}), (False, False))

    def test_wait_reads_rows_through_ask(self):
        clients = [BANK, MAIL, MAIL | {'mapped': False, 'title': 'ghost'}]
        with patch.object(wait, '_ask', return_value=clients) as asked:
            self.assertEqual(wait._clients(1), host.rows(clients, unmapped=True))
        asked.assert_called_once_with('clients', 1)


class Title(Base):
    def setUp(self):
        super().setUp()
        self.clients = [BANK, MAIL]
        self.enterContext(patch.object(wait, '_ask', side_effect=lambda request, budget: {'clients': self.clients}[request]))
        self.enterContext(patch.object(wait, 'INTERVAL', 0.002))

    def wait(self, **args):
        return wait.until({'timeout': 0.03, **args})

    def test_a_guess_at_a_private_title_gets_the_same_answer_as_a_wrong_one(self):
        right, wrong = self.wait(window_title='4417'), self.wait(window_title='0000')
        self.assertEqual(right['result'], 'not_confirmed')
        self.assertEqual(same(right), same(wrong))
        self.assertIs(right['withheld'], True)

    def test_mcp_wait_without_a_grant_is_no_oracle(self):
        def call(guess):
            response = mcp.call_tool('wait', {'window_title': guess, 'timeout': 0.1})
            self.assertFalse(response['isError'], response)
            return json.loads(response['content'][0]['text'])
        self.assertEqual(same(call('4417')), same(call('0000')))
        self.assertEqual(call('4417')['result'], 'not_confirmed')

    def test_the_marker_and_the_category_match_nothing(self):
        for guess in ('withheld', 'banking', '<'):
            with self.subTest(guess=guess):
                self.assertEqual(self.wait(window_title=guess)['result'], 'not_confirmed')

    def test_unidentified_and_unmapped_private_windows_do_not_answer(self):
        for private in ({'class': None, 'title': 'ledger 4417'}, BANK | {'mapped': False}):
            self.clients = [private, MAIL]
            for absent in (False, True):
                with self.subTest(private=private, absent=absent):
                    right, wrong = (self.wait(window_title=guess, absent=absent) for guess in ('4417', '0000'))
                    self.assertEqual((right['result'], right['withheld']), ('not_confirmed', True))
                    self.assertEqual(same(right), same(wrong))

    def test_a_public_title_is_compared_in_full(self):
        self.clients = [MAIL | {'title': 'x' * 300 + ' the end'}]
        self.assertEqual(self.wait(window_title='the end')['result'], 'confirmed')

    def test_a_public_title_still_confirms_beside_a_private_window(self):
        result = self.wait(window_title='Inbox')
        self.assertEqual(result['result'], 'confirmed')
        self.assertNotIn('withheld', result)

    def test_input_confirm_is_no_oracle(self):
        def confirm(guess, **extra):
            _, _, before, finish = wait.confirmation({'window_title': guess, 'timeout': 0.03, **extra})
            return finish(before(1.0))
        self.assertEqual(same(confirm('4417')), same(confirm('0000')))
        self.assertEqual(confirm('4417')['result'], 'not_confirmed')
        self.assertNotIn('held_before', confirm('4417'))
        self.assertIs(confirm('4417')['withheld'], True)
        # O9: "gone" neither held before nor holds after, right guess or wrong.
        self.assertEqual(same(confirm('4417', absent=True)), same(confirm('0000', absent=True)))
        self.assertEqual(confirm('0000', absent=True)['result'], 'not_confirmed')
        self.assertNotIn('held_before', confirm('0000', absent=True))

    # -- O9 --

    def test_gone_is_not_confirmed_while_a_private_window_is_open(self):
        right, wrong = self.wait(window_title='4417', absent=True), self.wait(window_title='0000', absent=True)
        self.assertEqual(right['result'], 'not_confirmed')
        self.assertEqual(same(right), same(wrong))
        self.assertIs(right['withheld'], True)

    def test_gone_is_confirmed_when_nothing_is_withheld(self):
        self.clients = [MAIL]
        self.assertEqual(self.wait(window_title='4417', absent=True)['result'], 'confirmed')
        still_there = self.wait(window_title='Inbox', absent=True)
        self.assertEqual(still_there['result'], 'not_confirmed')
        self.assertNotIn('withheld', still_there)

    def test_a_class_is_public_so_its_absence_still_confirms(self):
        self.assertEqual(self.wait(window_class='thunar', absent=True)['result'], 'confirmed')
        self.assertEqual(self.wait(window_class=BANK['class'])['result'], 'confirmed')

    # -- title_changed keeps its raw read --

    def test_title_changed_still_works_on_a_private_window(self):
        _, _, before, finish = wait.confirmation({'title_changed': '0xb', 'timeout': 0.5})
        b0 = before(1.0)
        self.clients = [BANK | {'title': 'Summary 4418'}, MAIL]
        result = finish(b0)
        self.assertEqual(result['result'], 'confirmed')
        self.assertNotIn('44', json.dumps(result))


class Paused(Base):
    """A wait in flight ends when observation is paused, at the same moment for a hit and a miss."""

    def setUp(self):
        super().setUp()
        self.clients = [MAIL]
        self.enterContext(patch.object(wait, '_ask', side_effect=lambda request, budget: {
            'clients': self.clients, 'layers': {'DP-1': {'levels': {'0': [{'namespace': 'bar'}]}}}}[request]))

    def flips(self, after):
        calls = []

        def can_observe():
            calls.append(1)
            return len(calls) <= after
        return can_observe

    def refused(self, spec, after):
        with self.assertRaises(control.MirrorError) as caught:
            wait.until(spec, can_observe=self.flips(after))
        self.assertEqual(caught.exception.code, 'observation_denied')

    def test_a_hit_read_before_the_pause_is_not_published(self):
        for kind, value in (('window_title', 'Inbox'), ('window_class', 'foot'), ('layer', 'bar')):
            with self.subTest(kind=kind):
                self.refused({kind: value, 'timeout': 20}, 1)

    def test_a_miss_ends_at_once_instead_of_at_the_deadline(self):
        started = time.monotonic()
        self.refused({'window_title': 'nothing', 'timeout': 20}, 2)
        self.assertLess(time.monotonic() - started, 5)

    def test_the_owner_can_still_be_waited_for(self):
        owner = control.read_state().get('owner', 'off')
        self.assertEqual(wait.until({'owner': owner, 'timeout': 1}, can_observe=lambda: False)['result'], 'confirmed')

    def test_input_confirm_on_the_owner_goes_on(self):
        owner = control.read_state().get('owner', 'off')
        _, _, before, finish = wait.confirmation({'owner': owner, 'absent': True, 'timeout': 0.03},
                                                 can_observe=lambda: False)
        self.assertEqual(finish(before(1.0))['result'], 'not_confirmed')

    def test_input_confirm_says_when_the_state_before_was_unknown(self):
        for before_send, spec, flag in (([BANK, MAIL], {'window_title': 'Never', 'absent': True}, True),
                                        ([MAIL, MAIL | {'title': 'Never'}], {'window_title': 'Never', 'absent': True}, None),
                                        ([BANK], {'window_title': 'Inbox'}, None)):
            with self.subTest(spec=spec, flag=flag):
                _, _, before, finish = wait.confirmation({**spec, 'timeout': 0.05})
                self.clients = before_send
                was = before(1.0)
                self.clients = [MAIL]       # the private window closed
                result = finish(was)
                self.assertEqual((result['result'], result.get('withheld')), ('confirmed', flag))

    def test_input_confirm_ends_too(self):
        _, _, before, finish = wait.confirmation({'window_title': 'nothing', 'timeout': 20}, can_observe=self.flips(2))
        started = time.monotonic()
        self.assertEqual(finish(before(1.0))['result'], 'unavailable')
        self.assertLess(time.monotonic() - started, 5)

    def test_mcp_wait_on_a_title_is_refused_when_paused_in_flight(self):
        def ask(request, budget):
            control.set_observation_policy('paused')
            return self.clients
        started = time.monotonic()
        with patch.object(wait, '_ask', side_effect=ask):
            hit = mcp.call_tool('wait', {'window_title': 'Inbox', 'timeout': 20})
            control.set_observation_policy('normal')
            miss = mcp.call_tool('wait', {'window_title': 'nothing', 'timeout': 20})
        self.assertLess(time.monotonic() - started, 5)
        for response in (hit, miss):
            self.assertTrue(response['isError'])
            self.assertEqual(json.loads(response['content'][0]['text'])['code'], 'observation_denied')

    def test_api_passes_the_policy_to_an_input_confirm(self):
        generation = grant()['generation']
        seen = {}

        def confirmation(spec, **kwargs):
            seen.update(kwargs)
            raise ValueError('stop here')
        allowed = lambda: True
        with patch.object(wait, 'confirmation', side_effect=confirmation), self.assertRaises(ValueError):
            api.run('input', {'generation': generation, 'actions': [{'type': 'click', 'x': 1, 'y': 1}],
                              'confirm': {'layer': 'x'}}, by='agent', can_observe=allowed)
        self.assertIs(seen['can_observe'], allowed)


WINDOWS = host.windows     # the real one: Element stubs it


def listed(clients):
    """What the walk is given for this reply."""
    with patch.object(host, 'ctl', return_value=json.dumps(clients)):
        return WINDOWS(unmapped=True)


def app(name, pid, *frames):
    return FakeNode(name, 'application', *frames, pid=pid)


def frame(title, button, **kwargs):
    return FakeNode(title, 'frame', FakeNode(button, 'button'), **kwargs)


DOCS = MAIL | {'class': 'chromium-browser', 'pid': 42, 'title': 'Docs', 'address': '0xd'}
TERM = MAIL | {'title': 'Terminal'}


class Element(Base):
    """A window that only Hyprland knows is private: its class says so, the accessibility tree has no class."""

    def setUp(self):
        super().setUp()
        self.lists = [listed([BANK | {'title': 'Summary'}, DOCS, TERM])]
        self.enterContext(patch.object(host, 'windows', side_effect=self.windows))
        self.enterContext(patch.object(a11y, 'ensure_enabled'))
        self.apps = [app('Chromium', 42, frame('Summary', 'Send 4417'), frame('Docs', 'Save')),
                     app('foot', 7, frame('Terminal', 'Run'))]

    def windows(self, *args, **kwargs):
        """The lists in turn; the last one stays."""
        rows = self.lists.pop(0) if len(self.lists) > 1 else self.lists[0]
        if isinstance(rows, Exception):
            raise rows
        return rows

    def atspi(self):
        return patch.object(a11y, '_atspi', return_value=FakeAtspi(FakeNode('', 'desktop', *self.apps)))

    def find(self, **query):
        with self.atspi():
            return a11y.find(**query)

    def names(self, **query):
        return [n['name'] for n in self.find(**query)['nodes']]

    def wait(self, absent=False, timeout=0.03, **element):
        with self.atspi(), patch.object(wait, 'READ_INTERVALS', {**wait.READ_INTERVALS, 'element': 0.002}):
            return wait.until({'element': element, 'absent': absent, 'timeout': timeout})

    def marks(self):
        with self.atspi(), patch.object(host, 'visible_workspaces', return_value={'1'}):
            return [m['name'] for m in a11y.interactive_in([0, 0, 2000, 2000], time.monotonic() + 5)]

    # -- T3: which applications are withheld whole --

    def test_counted_frame_stays_withheld_after_rename(self):
        self.lists = [listed([DOCS | {'title': 'My bank'}, TERM])]
        node = self.apps[0]._children[0]
        for operation in ('find', 'tree', 'resolve'):
            with self.subTest(operation=operation), self.atspi(), patch.object(
                    node, 'get_name', side_effect=['My bank'] + ['Summary'] * 20):
                if operation == 'resolve':
                    with self.assertRaises(control.MirrorError) as caught:
                        a11y.resolve('0.0.0')
                    self.assertEqual(caught.exception.code, 'sensitive')
                else:
                    result = a11y.find(role='button') if operation == 'find' else a11y.tree()
                    self.assertNotIn('Send 4417', json.dumps(result))

    def test_unknown_child_state_counts_as_a_window(self):
        node = frame('Authenticate', 'Continue')
        with self.atspi(), patch.object(node, 'get_state_set', return_value=None):
            self.assertTrue(a11y._shows_a_window(app('hyprpolkitagent', 900, node), a11y._atspi()))

    def test_find_does_not_look_into_its_process(self):
        self.assertIsNone(privacy.kind('Chromium', 'Summary'))      # only Hyprland knows
        for query in ({'name': 'Send'}, {'role': 'button', 'name': '4417'}, {'name': 'Summary'}, {'name': 'Save'}):
            with self.subTest(query=query):
                found = self.find(**query)
                self.assertEqual((found['nodes'], found['withheld']), ([], 1))
                self.assertNotIn('4417', json.dumps(found))
        self.assertEqual(self.names(name='Run'), ['Run'])       # another process is untouched

    def test_tree_shows_the_application_as_withheld_and_stops_there(self):
        with self.atspi():
            dumped = json.dumps(a11y.tree())
        self.assertIn('a banking or payment page', dumped)
        self.assertNotIn('4417', dumped)
        self.assertNotIn('Save', dumped)
        self.assertIn('Run', dumped)

    def test_marks_leave_it_out(self):
        self.assertEqual(self.marks(), ['Run'])

    def test_a_password_manager_with_a_neutral_title(self):
        self.lists = [listed([MAIL | {'class': 'org.keepassxc.KeePassXC', 'title': 'Database', 'pid': 9}, TERM])]
        self.apps[0] = app('kpxc', 9, frame('Database', 'Entry 4417'))      # a name that says nothing either
        self.assertEqual(self.names(role='button'), ['Run'])
        self.assertEqual(same(self.wait(name='Entry 4417')), same(self.wait(name='Entry 0000')))

    def test_a_title_that_is_private_by_itself_withholds_its_own_frame_only(self):
        self.lists = [listed([DOCS | {'title': 'My bank', 'address': '0xe'}, DOCS, TERM])]
        for showing in (True, False):       # False: on another workspace
            with self.subTest(showing=showing):
                self.apps[0] = app('Chromium', 42, frame('My bank', 'Send 4417', showing=showing), frame('Docs', 'Save'))
                self.assertEqual(self.names(role='button'), ['Save', 'Run'])

    def test_a_private_title_whose_frame_has_a_neutral_name_withholds_the_application(self):
        self.lists = [listed([DOCS | {'title': 'My bank', 'address': '0xe'}, DOCS, TERM])]
        self.apps[0] = app('Chromium', 42, frame('Window', 'Send 4417'), frame('Docs', 'Save'))
        self.assertEqual(self.names(role='button'), ['Run'])
        # One private frame does not answer for two private windows.
        self.lists = [listed([DOCS | {'title': 'My bank', 'address': a} for a in ('0xe', '0xf')] + [DOCS, TERM])]
        self.apps[0] = app('Chromium', 42, frame('Window', 'Send 4417'), frame('My bank', 'Pay'), frame('Docs', 'Save'))
        self.assertEqual(self.names(role='button'), ['Run'])

    def test_an_unmapped_private_window_counts_and_is_no_origin(self):
        self.lists = [host.rows([BANK | {'mapped': False}, DOCS, TERM], unmapped=True)]
        self.assertEqual(self.names(role='button'), ['Run'])
        self.lists = [host.rows([DOCS | {'mapped': False}, TERM], unmapped=True)]
        self.apps[0] = app('Chromium', 42, frame('Docs', 'Save'))
        self.assertNotIn('window', self.find(name='Save')['nodes'][0])

    def test_the_walk_asks_hyprland_for_the_unmapped_windows(self):
        # Through the real host.windows: every other test here hands the walk its rows.
        for private, names in ((BANK | {'title': 'Summary', 'mapped': False}, ['Run']),
                               (DOCS | {'title': 'My bank', 'address': '0xe'}, ['Save', 'Run'])):
            self.apps[0] = app('Chromium', 42, frame(private['title'], 'Send 4417'), frame('Docs', 'Save'))
            with self.subTest(private=private['title']), patch.object(host, 'windows', WINDOWS), \
                    patch.object(host, 'ctl', return_value=json.dumps([private, DOCS, TERM])):
                self.assertEqual(self.names(role='button'), names)

    def test_a_frame_whose_title_cannot_be_read_is_not_a_private_frame(self):
        self.lists = [listed([DOCS | {'title': 'My bank', 'address': '0xe'}, DOCS, TERM])]
        silent = frame('', 'Pay')
        self.apps[0] = app('Chromium', 42, silent, frame('Window', 'Send 4417'))
        real = a11y._title
        with patch.object(a11y, '_title', side_effect=lambda acc: None if acc is silent else real(acc)):
            self.assertEqual(self.names(role='button'), ['Run'])

    def test_without_a_private_window_the_process_is_read(self):
        self.lists = [listed([DOCS, TERM])]
        self.apps[0] = app('Chromium', 42, frame('Docs', 'Save'))
        self.assertEqual(self.names(name='Save'), ['Save'])

    def test_a_process_id_that_cannot_be_read_counts_as_every_process(self):
        for pid in (0, -1, None, True, '42', 42.0):
            with self.subTest(row=pid):
                self.lists = [listed([BANK | {'pid': pid}, TERM])]
                self.assertEqual(self.names(role='button'), [])
        self.lists = [listed([BANK | {'pid': 99}, DOCS, TERM])]
        self.apps[0] = app('Chromium', 42, frame('Docs', 'Save'))
        self.assertEqual(self.names(role='button'), ['Save', 'Run'])
        self.apps[1]._pid = 2 ** 32 - 1     # libatspi's failure
        self.assertEqual(self.names(role='button'), ['Save'])

    def test_the_agents_own_window_says_nothing_about_the_private_title(self):
        # A public window of the same process titled like the guess, with and without its frame.
        seen = []
        for guess in ('Summary', 'Wrong'):
            self.lists = [listed([BANK | {'title': 'Summary'}, DOCS | {'title': guess}, TERM])]
            for mine in ([frame(guess, 'Mine')], [], [frame(guess + ' - Chromium', 'Mine')],
                         [frame(guess, 'Mine', showing=False)]):
                self.apps[0] = app('Chromium', 42, frame('Summary', 'Send 4417'), *mine)
                found = self.find(role='button')
                seen.append((self.names(role='button'), found['withheld'], same(self.wait(name='Mine'))))
        self.assertEqual(seen[:4], seen[4:])
        self.assertEqual(seen[0][:2], (['Run'], 1))

    # -- T2: what a miss says --

    def test_an_element_wait_is_no_oracle(self):
        for app_name in ({}, {'app': 'Chromium'}):
            for absent in (False, True):
                with self.subTest(app=app_name, absent=absent):
                    right, wrong = (self.wait(absent, name=n, **app_name) for n in ('Send 4417', 'Send 0000'))
                    self.assertEqual((right['result'], right['withheld']), ('not_confirmed', True))
                    self.assertEqual(same(right), same(wrong))
        self.assertEqual(same(self.wait(role='frame', name='Summary')), same(self.wait(role='frame', name='Other')))

    def test_a_last_look_that_was_cut_short_does_not_hide_that_something_was_withheld(self):
        looks = []

        def look(value, *, deadline, **kwargs):
            looks.append(1)
            if len(looks) == 1:
                return {'nodes': [], 'content': True, 'withheld': 1}
            time.sleep(max(0, deadline - time.monotonic()))
            return {'nodes': [], 'content': False, 'truncated': True}
        with patch.object(a11y, 'look', side_effect=look):
            result = self.wait(name='nope', timeout=0.1)
        self.assertGreater(len(looks), 1)
        self.assertEqual((result['result'], result.get('withheld')), ('not_confirmed', True))

    def test_gone_is_confirmed_when_nothing_was_withheld(self):
        self.assertEqual(self.wait(True, name='Send 4417', app='foot', timeout=2)['result'], 'confirmed')
        self.lists = [listed([DOCS, TERM])]
        self.assertEqual(self.wait(True, name='Nope', timeout=2)['result'], 'confirmed')

    def test_gone_is_not_confirmed_when_the_search_was_cut_short(self):
        self.lists = [listed([DOCS, TERM])]
        for role in (None, 'button'):
            query = {'name': 'Deep', **({'role': role} if role else {})}
            for fillers, cap, sees in ((3, a11y.VISIT_CAP, True), (70, a11y.VISIT_CAP, False), (3, 4, False)):
                node = FakeNode('Deep', 'button')
                for _ in range(fillers):
                    node = FakeNode('', 'filler', node)
                self.apps[0] = app('Chromium', 42, FakeNode('Docs', 'frame', node))
                with self.subTest(role=role, fillers=fillers, cap=cap), patch.object(a11y, 'VISIT_CAP', cap):
                    self.assertEqual(self.names(**query), ['Deep'] if sees else [])
                    self.assertNotIn('genuinely', self.find(**query).get('note', ''))
                    self.assertEqual(self.wait(True, timeout=2 if not sees else 0.03, **query)['result'],
                                     'not_confirmed' if sees else 'unavailable')
                    if not sees:    # what it waits for may still appear where the search does look
                        self.assertEqual(self.wait(**query)['result'], 'not_confirmed')

    def test_a_polkit_agent_without_a_window_keeps_nothing_back(self):
        self.lists = [listed([TERM])]
        self.apps[0] = app('hyprpolkitagent', 900)
        self.assertIsNotNone(privacy.kind('hyprpolkitagent', ''))
        self.assertNotIn('withheld', self.find(name='Save dialog'))
        self.assertEqual(self.wait(True, name='Save dialog', timeout=2)['result'], 'confirmed')
        self.apps[0] = app('hyprpolkitagent', 900, frame('Authenticate', 'Save dialog'))
        self.assertIs(self.wait(True, name='Save dialog')['withheld'], True)
        # Whether it has one cannot be read: that is not "none", and not a failed search either.
        self.apps[0] = app('hyprpolkitagent', 900)
        self.apps[0].get_child_count = lambda: -1
        found = self.find(name='Save dialog')
        self.assertEqual((found['withheld'], found.get('unreadable')), (1, None))

    # -- T4: the list is read again when the loop has ended, for whatever reason --

    LATE = property(lambda self: [listed([DOCS, TERM]), listed([BANK | {'title': 'Summary'}, DOCS, TERM])])

    def test_find_at_its_limit_drops_what_the_second_list_withholds(self):
        replies = []
        for name in ('Send 4417', 'Send 0000'):
            self.lists = self.LATE
            replies.append(self.find(name=name, limit=1))
        self.assertEqual(replies[0]['nodes'], [])
        self.assertEqual(replies[0]['withheld'], 1)
        self.assertEqual(*replies)      # nor does the reply say how far the look came
        self.lists = self.LATE
        self.assertEqual(self.names(role='button'), [])

    def test_the_agents_own_match_does_not_show_what_the_second_list_withheld(self):
        # Its public window, later on the bus, has every candidate. A match in the private one uses up `limit`.
        own = [FakeNode(n, 'button') for n in ('Send 4417', 'Send 0000')]
        self.apps[1] = app('foot', 7, FakeNode('Terminal', 'frame', *own))
        for limit in (1, 2, 20):
            with self.subTest(limit=limit):
                replies = []
                for name in ('Send 4417', 'Send 0000'):
                    self.lists = self.LATE
                    replies.append(self.find(name=name, limit=limit))
                self.assertEqual((replies[0]['nodes'], replies[0]['withheld']), ([], 1))
                self.assertEqual(*replies)
        polls = []
        for name in ('Send 4417', 'Send 0000'):
            self.lists = self.LATE
            result = self.wait(name=name, timeout=2)
            polls.append((result['result'], result['polls']))
        self.assertEqual(polls, [('confirmed', 2)] * 2)

    def test_a_private_window_of_either_list_counts(self):
        # One private frame; one window closes and another opens during the look, so each list has one of two.
        closed, opened = (DOCS | {'title': 'My bank', 'address': a} for a in ('0xe', '0xf'))
        self.lists = [listed([closed, DOCS, TERM]), listed([opened, DOCS, TERM])]
        self.apps[0] = app('Chromium', 42, frame('My bank', 'Pay'), frame('Window', 'Send 4417'))
        found = self.find(role='button')
        self.assertEqual((found['nodes'], found['withheld']), ([], 1))

    def test_an_element_wait_where_only_the_second_list_has_the_window(self):
        for absent in (False, True):
            with self.subTest(absent=absent):
                results = []
                for name in ('Send 4417', 'Send 0000'):
                    self.lists = self.LATE
                    results.append(same(self.wait(absent, name=name)))
                self.assertEqual((results[0]['result'], results[0]['withheld']), ('not_confirmed', True))
                self.assertEqual(*results)

    def test_a_window_that_closed_during_the_look_still_counts(self):
        self.lists = self.LATE[::-1]
        self.assertEqual(self.names(role='button'), ['Run'])

    def test_a_page_that_became_private_during_the_look_is_dropped(self):
        self.lists = [listed([DOCS, TERM]), listed([DOCS | {'title': 'My bank'}, TERM])]
        self.apps[0] = app('Chromium', 42, frame('Docs', 'Save'))
        self.assertEqual(self.names(role='button'), [])

    def test_the_second_list_gets_what_is_left_of_the_time_and_a_short_grace(self):
        for left, most in ((0.05, a11y.LATE_GRACE), (1.0, 1.0), (60, host.PROBE_TIMEOUT)):
            with self.subTest(left=left), self.atspi():
                self.lists = self.LATE
                host.windows.reset_mock()
                a11y.find(name='Save', deadline=time.monotonic() + left)
                timeout = host.windows.call_args_list[1].kwargs['timeout']
                self.assertLessEqual(timeout, most)
                if left < a11y.LATE_GRACE:
                    self.assertEqual(timeout, a11y.LATE_GRACE)
                self.assertGreater(timeout, most - 0.5)

    def test_tree_and_marks_drop_it_too(self):
        for kwargs in ({}, {'max_nodes': 3}, {'depth': 2}):
            with self.subTest(kwargs=kwargs):
                self.lists = self.LATE
                with self.atspi():
                    dumped = json.dumps(a11y.tree(**kwargs))
                self.assertNotIn('4417', dumped)
                self.assertNotIn('Save', dumped)
                self.assertIn('a banking or payment page', dumped)
        self.lists = [listed([DOCS, TERM])]
        self.assertEqual(self.marks(), ['Save', 'Run'])
        self.lists = self.LATE
        self.assertEqual(self.marks(), ['Run'])

    def test_a_time_out_does_not_skip_the_second_list(self):
        self.lists = self.LATE
        nodes = []
        real = a11y._node

        def node(*args, **kwargs):
            nodes.append(real(*args, **kwargs))
            raise a11y._WalkStopped
        with patch.object(a11y, '_node', side_effect=node):
            found = self.find(name='Send')
        self.assertEqual((len(nodes), found['nodes'], found['withheld']), (1, [], 1))

    def test_a_list_that_cannot_be_read_gives_nothing(self):
        failure, public = RuntimeError('hyprctl failed'), listed([DOCS, TERM])
        self.apps[0] = app('Chromium', 42, frame('Docs', 'Save'))
        for lists in ([failure], [public, failure]):
            with self.subTest(lists=len(lists)):
                self.lists = list(lists)
                found = self.find(role='button')
                self.assertEqual((found['nodes'], found['unreadable']), ([], 1))
                self.lists = list(lists)
                with self.atspi():
                    tree = a11y.tree()
                self.assertEqual((tree['nodes'], tree['unreadable']), ([], 1))
                self.lists = list(lists)
                with self.assertRaises(control.MirrorError) as refused:      # not "a screen without controls"
                    self.marks()
                self.assertEqual((refused.exception.code, str(refused.exception)), ('unavailable', f'unavailable: {a11y.NO_LIST}'))
                for absent in (False, True):
                    self.lists = list(lists)
                    self.assertEqual(self.wait(absent, name='Save', timeout=2)['result'], 'unavailable')

    # -- T5 --

    def test_expect_checks_the_object_that_receives_the_write(self):
        first, second = self.apps[0]._children
        second.get_component_iface = lambda: SimpleNamespace(grab_focus=lambda: True)
        with self.atspi(), patch.object(a11y, 'resolve', side_effect=[(first, None), (second, None)]), \
                patch.object(a11y, '_write') as write, self.assertRaises(control.MirrorError) as caught:
            a11y.act('0.0', 'focus', expect={'name': first.get_name()}, can_observe=lambda: False)
        self.assertEqual(caught.exception.code, 'stale_node')
        write.assert_not_called()

    def test_failed_text_readback_requires_the_same_object(self):
        field, replacement = self.apps[0]._children
        field.get_text_iface = lambda: SimpleNamespace(get_character_count=lambda: 3, get_text=lambda *_: 'old')
        field.get_editable_text_iface = lambda: object()
        for last in (control.MirrorError('stale_node', 'gone'), (replacement, None)):
            with self.subTest(last=last), patch.object(a11y, '_write', return_value=True), \
                    patch.object(a11y, 'resolve', side_effect=[(field, None), (field, None), last]), \
                    self.assertRaises(control.MirrorError) as caught:
                a11y.act('0.0', 'set_text', text='new', timeout=0)
            self.assertEqual(caught.exception.details, {'delivered': True})

    def test_successful_and_unchanged_readbacks_recheck_privacy(self):
        public, private = self.LATE
        field = self.apps[0]._children[0]._children[0]
        field.get_text_iface = lambda: SimpleNamespace(get_character_count=lambda: 3, get_text=lambda *_: 'new')
        field.get_editable_text_iface = lambda: object()
        field.get_value_iface = lambda: SimpleNamespace(get_minimum_value=lambda: 0, get_maximum_value=lambda: 9,
                                                         get_minimum_increment=lambda: 1, get_current_value=lambda: 4)
        for args, lists, delivered in [({'action': 'set_text', 'text': 'new'}, 4, True),
                                       ({'action': 'set_value', 'value': 4}, 2, False)]:
            with self.subTest(args=args), self.atspi(), patch.object(a11y, '_write', return_value=True):
                self.lists = [public] * lists + [private]
                with self.assertRaises(control.MirrorError) as caught:
                    a11y.act('0.0.0', timeout=0, **args)
                self.assertEqual(caught.exception.details, {'delivered': True} if delivered else {})

    def test_selected_name_requires_a_final_privacy_check(self):
        public, private = self.LATE
        parent = self.apps[0]._children[0]
        for unchanged in (True, False):
            def selected(index):
                self.lists = [private]
                return True
            def select(index):
                parent.get_selection_iface = lambda: SimpleNamespace(is_child_selected=selected)
                return True
            check = selected if unchanged else lambda _: False
            parent.get_selection_iface = lambda: SimpleNamespace(is_child_selected=check, select_child=select)
            self.lists = [public]
            with self.subTest(unchanged=unchanged), self.atspi(), \
                    patch.object(a11y, '_write', side_effect=lambda seam, call: call()):
                with self.assertRaises(control.MirrorError) as caught:
                    a11y.act('0.0.0', 'select', timeout=0)
                self.assertEqual(caught.exception.details, {} if unchanged else {'delivered': True})

    def refusal(self, node, **expect):
        with self.atspi(), patch.object(a11y, '_write') as write, self.assertRaises(control.MirrorError) as caught:
            a11y.act(node, 'focus', expect=expect or None)
        write.assert_not_called()
        return caught.exception.code, str(caught.exception)

    def test_act_does_not_compare_a_guess_with_a_private_window(self):
        for lists in ([self.lists[0]], self.LATE):
            with self.subTest(lists=len(lists)):
                seen = []
                for guess in ('Summary', 'Wrong'):
                    self.lists = list(lists)
                    seen.append(self.refusal('0.0', name=guess))
                self.assertEqual(seen[0][0], 'sensitive')
                self.assertEqual(*seen)
        for lists in ([RuntimeError('hyprctl failed')], [listed([DOCS, TERM]), RuntimeError('hyprctl failed')]):
            self.lists = lists
            self.assertEqual(self.refusal('0.0'), ('unavailable', f'unavailable: {a11y.NO_LIST}'))

    def test_act_answers_no_guess_when_the_window_became_private_while_it_was_read(self):
        public, private = self.LATE
        seen = []
        for guess in ('Summary', 'Wrong'):
            self.lists = [public, public, private]
            seen.append(self.refusal('0.0', name=guess))
        self.assertEqual(seen[0][0], 'sensitive')
        self.assertEqual(*seen)
        self.lists = [public]       # a window that stays public gets the plain answer
        self.assertEqual(self.refusal('0.0', name='Wrong')[0], 'stale_node')

    def test_a_failed_read_back_does_not_carry_the_text_of_a_window_that_became_private(self):
        public, private = self.LATE
        text = SimpleNamespace(get_character_count=lambda: 11, get_text=lambda start, end: 'SECRET 4417')
        value = SimpleNamespace(get_minimum_value=lambda: 0, get_maximum_value=lambda: 9000,
                                get_minimum_increment=lambda: 1, get_current_value=lambda: 4417)
        field = self.apps[0]._children[0]._children[0]
        field.get_text_iface, field.get_editable_text_iface = lambda: text, lambda: object()
        field.get_value_iface = lambda: value
        for action in ({'action': 'set_text', 'text': 'x'}, {'action': 'set_value', 'value': 1}):
            for after, code in ((public, 'not_confirmed'), (private, 'unavailable')):
                with self.subTest(action=action, code=code), self.atspi(), \
                        patch.object(a11y, '_write', return_value=True), \
                        self.assertRaises(control.MirrorError) as caught:
                    self.lists = [public] * 4 + [after]
                    a11y.act('0.0.0', timeout=0, **action)
                self.assertEqual((caught.exception.code, caught.exception.details['delivered']), (code, True))
                self.assertEqual('4417' in f'{caught.exception} {caught.exception.details}', code == 'not_confirmed')

    def test_act_still_reaches_a_public_application(self):
        with self.atspi():
            self.assertEqual(a11y.resolve('1.0.0')[0].get_name(), 'Run')


class Probe(Base):
    """The watch's child process says `withheld` with a third boolean and nothing else."""

    def ask(self, code):
        child = lambda: subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        with patch.object(a11y_probe, '_spawn', side_effect=child):
            return a11y_probe.ask({'name': 'x'}, 5, lambda: False)

    def test_a_withheld_miss_is_neither_yes_nor_no(self):
        reply = lambda **flags: f'print({json.dumps(json.dumps(flags))})'
        self.assertIs(self.ask(reply(found=False, complete=True, withheld=True)), wait.WITHHELD)
        self.assertIs(self.ask(reply(found=False, complete=True, withheld=False)), False)
        self.assertIs(self.ask(reply(found=True, complete=True, withheld=True)), True)
        with self.assertRaises(control.MirrorError):    # the two-boolean reply of an older child is refused
            self.ask(reply(found=False, complete=True))

    def test_withheld_confirms_nothing_through_poll(self):
        for absent in (False, True):
            check, withheld = wait._held(lambda budget: wait.WITHHELD, absent)
            self.assertIs(check(1), False)
            self.assertIs(withheld(), True)
