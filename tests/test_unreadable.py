"""A failed accessibility read must never mean "not private", "nothing to ask" or "absent" (#172).

The fakes fail the way libatspi 2.60 does: only a role read raises. A name gives '', a child count -1,
a child or parent None and a state set just DEFUNCT. tests/check_atspi_failures.py checks that against
the real library.
"""
from types import SimpleNamespace
from unittest.mock import patch

from test_invariants import Base, grant
from test_risk_ask import Acc, FakeAtspi
from ai_mirror import a11y, api, ask, control, host, mask, ocr, privacy, wait
from ai_mirror.input import encode

WINDOW = '0xa'
SECRET = 'hunter2'
ALWAYS = object()


class Text:
    def __init__(self, content):
        self.content, self.reads = content, 0

    def get_character_count(self):
        self.reads += 1
        return len(self.content)

    def get_text(self, start, end):
        self.reads += 1
        return self.content[start:end]

    def get_caret_offset(self):
        self.reads += 1
        return 0


class Node(Acc):
    """`fail` maps a read to ALWAYS, or to a list of whether each read of it in turn fails."""

    def __init__(self, role, name='', *, fail=None, text=None, relations=(), bounds=None, **kwargs):
        super().__init__(role, name, **kwargs)
        self.fail = {kind: how if how is ALWAYS else list(how) for kind, how in (fail or {}).items()}
        self.text, self.relations, self.bounds, self.child_reads = text, relations, bounds, 0

    def fails(self, kind):
        how = self.fail.get(kind)
        return how is ALWAYS or bool(how) and how.pop(0)

    def get_role_name(self):
        if self.fails('role'):
            raise RuntimeError('atspi_error: Did not receive a reply')
        return self.role

    def get_name(self):
        return '' if self.fails('name') else self.name

    def get_description(self):
        return '' if self.fails('description') else self.description

    def get_parent(self):
        return None if self.fails('parent') else self.parent

    def get_state_set(self):
        if self.fails('state'):
            return SimpleNamespace(contains=lambda state: state == 'defunct')
        return super().get_state_set()

    def get_child_count(self):
        self.child_reads += 1
        return -1 if self.fails('count') else len(self.children)

    def get_child_at_index(self, index):
        self.child_reads += 1
        return None if self.fails('child') or self.fails('null') else super().get_child_at_index(index)

    def get_process_id(self):
        if self.fails('pid'):
            raise RuntimeError('Process is defunct')
        return self.pid

    def get_index_in_parent(self):
        return -1 if self.fails('index') or self.parent is None else self.parent.children.index(self)

    def get_text_iface(self):
        return self.text

    def get_relation_set(self):
        return list(self.relations)

    def get_extents(self, _coord):
        if self.bounds is None:
            return None
        x, y, w, h = self.bounds
        return SimpleNamespace(x=x, y=y, width=w, height=h)

    def get_collection_iface(self):
        return None


def direct(acc, prop):
    if acc.fails('name' if prop == 'Name' else 'description'):
        raise RuntimeError('g-io-error-quark: Timeout was reached')
    return acc.name if prop == 'Name' else acc.description


def no_child(acc, i):
    if acc.fails('no_child'):
        raise RuntimeError('g-io-error-quark: Timeout was reached')
    return 'null' in acc.fail


class Atspi(FakeAtspi):
    StateType = SimpleNamespace(**vars(FakeAtspi.StateType), DEFUNCT='defunct')
    RelationType = SimpleNamespace(LABELLED_BY=1)

    def __init__(self, *apps, fail=None):
        self.desktop = Node('desktop frame', children=apps, fail=fail)


class Collection:
    """What a role search uses when the application offers it: every match below the owner."""
    Role = SimpleNamespace(PUSH_BUTTON=1, PASSWORD_TEXT=2)
    role_get_name = staticmethod(lambda role: {1: 'push button', 2: 'password text'}[role])
    CollectionMatchType = SimpleNamespace(ALL=1, ANY=2)
    CollectionSortOrder = SimpleNamespace(CANONICAL=1)
    StateSet = SimpleNamespace(new=lambda states: states)
    MatchRule = SimpleNamespace(new=lambda *args: args[4])

    def __init__(self, owner):
        self.owner = owner

    def get_matches(self, roles, _sort, _count, _traverse):
        found, stack = [], [self.owner]
        while stack:
            node = stack.pop()
            stack.extend(reversed(node.children))
            if node.role in [Collection.role_get_name(r) for r in roles]:
                found.append(node)
        return found


class CollectingAtspi(Atspi):
    for _name in ('Role', 'role_get_name', 'CollectionMatchType', 'CollectionSortOrder', 'StateSet', 'MatchRule'):
        locals()[_name] = vars(Collection)[_name]


class Desk(Base):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(a11y, '_direct', direct, create=True))
        self.enterContext(patch.object(a11y, '_no_child', no_child, create=True))
        self.writes = []
        self.rows = [{'address': WINDOW, 'pid': 100, 'title': 'Mail', 'class': 'mail', 'workspace': '1',
                      'at': [0, 0], 'size': [400, 300], 'private': None}]
        self.enterContext(patch.object(host, 'windows', side_effect=lambda *a, **k: self.rows))
        self.enterContext(patch.object(host, 'visible_workspaces', return_value={'1'}))
        self.enterContext(patch.object(a11y, '_write', lambda seam, call: call()))

    def desk(self, *apps, kind=Atspi, **kwargs):
        for app in apps:
            app.wire(self.writes)
        atspi = kind(*apps, **kwargs)
        self.enterContext(patch.object(a11y, '_atspi', lambda: atspi))
        return atspi

    def app(self, *content, title='Mail', name='Mail', pid=100, fail=None, frame_fail=None):
        self.frame = Node('frame', title, states=('active',), children=content, pid=pid, fail=frame_fail)
        return Node('application', name, children=[self.frame], pid=pid, fail=fail)


def other():
    return Node('application', 'Notes', pid=200, children=[
        Node('frame', '', pid=200, children=[Node('push button', 'Refresh', pid=200, actions=['click'])])])


def nested(node, level):
    # The frame's immediate content starts at level 2.
    for _ in range(2, level):
        node = Node('panel', children=[node])
    return node


class Walks(Desk):
    """O1, O2 and O6: tree and find, by the plain walk and by both kinds of collection search."""

    def test_tree_and_find_leave_children_at_the_depth_limit_unread(self):
        for depth in (2, 64):
            with self.subTest(depth=depth):
                edge = Node('label', 'Edge', children=[Node('label', 'Edge child')], fail={'count': ALWAYS})
                self.desk(self.app(nested(edge, depth)))
                reply = a11y.tree(depth=depth) if depth == 2 else a11y.find(name='Edge')
                names = [row['name'] for row in reply['nodes']]
                self.assertEqual(names, ['Mail', 'Mail', 'Edge'] if depth == 2 else ['Edge'])
                self.assertNotIn('unreadable', reply)
                self.assertEqual(edge.child_reads, 0)

    def everything(self, *apps, kind=Atspi, **kwargs):
        """The replies an agent could get; fresh fakes are the caller's job when `fail` is a list."""
        self.desk(*apps, kind=kind, **kwargs)
        return [a11y.tree(), a11y.find(name='Pay'), a11y.find(role='push button')]

    def test_o1_a_window_or_application_that_cannot_be_named_is_not_entered(self):
        for where in ('fail', 'frame_fail'):
            for kind in (Atspi, CollectingAtspi):
                with self.subTest(where=where, kind=kind.__name__):
                    pay = Node('push button', 'Pay now', actions=['click'])
                    app = self.app(pay, title='Revolut - Payments', name='1Password', **{where: {'name': ALWAYS}})
                    if where == 'frame_fail':
                        app.name = 'Browser'
                    if kind is CollectingAtspi:
                        for owner in (app, self.frame):
                            owner.get_collection_iface = lambda owner=owner: Collection(owner)
                    for reply in self.everything(app, other(), kind=kind):
                        self.assertNotIn('Pay', str(reply))
                        self.assertNotIn('1Password', str(reply))
                        self.assertGreater(reply.get('unreadable', 0), 0)
                    self.assertIn('Refresh', str(a11y.tree()), 'the other application is still there')
                    self.assertEqual(pay.child_reads, 0)

    def test_o1_a_window_that_recovers_after_the_title_read_is_judged_by_its_real_title(self):
        for kind in (Atspi, CollectingAtspi):
            with self.subTest(kind=kind.__name__):
                self.desk(self.app(Node('push button', 'Pay now'), title='Revolut - Payments',
                                   frame_fail={'name': [True]}), kind=kind)
                self.assertNotIn('Pay', str(a11y.find(role='push button')))

    def test_o1_the_note_does_not_say_absent_or_close_the_window(self):
        self.desk(self.app(frame_fail={'name': ALWAYS}))
        note = a11y.find(name='Pay')['note']
        self.assertIn('try again', note)
        self.assertNotIn('close', note)

    def test_o2_a_control_without_a_readable_role_gives_no_text_and_no_children(self):
        text = Text(SECRET)
        inner = Node('push button', 'Pay inside')
        field = Node('password text', 'Account', text=text, children=[inner], fail={'role': ALWAYS})
        self.desk(self.app(field))
        rows = {row['id']: row for row in a11y.tree()['nodes']}
        self.assertEqual((rows['0.0.0']['withheld'], rows['0.0.0']['role']), ('unreadable', ''))
        for reply in (rows, a11y.find(name='Account'), a11y.find(role='push button')):
            self.assertNotIn(SECRET, str(reply))
            self.assertNotIn('Pay inside', str(reply))
        self.assertEqual((text.reads, field.child_reads), (0, 0))

    def test_o2_one_answer_decides_both_the_text_and_the_children(self):
        for pattern in ([True, False] * 4, [False, True] * 4):
            with self.subTest(pattern=pattern):
                text = Text(SECRET)
                field = Node('password text', 'Account', text=text, children=[Node('label', 'inside')],
                             fail={'role': pattern})
                self.desk(self.app(field))
                a11y.tree()
                self.assertEqual((text.reads, field.child_reads), (0, 0))

    def test_o2_a_match_or_a_label_below_an_unreadable_role_is_dropped(self):
        label = Node('label', 'secret label')
        field = Node('password text', 'Account', children=[label, Node('push button', 'Pay inside')],
                     fail={'role': ALWAYS})
        relation = SimpleNamespace(get_relation_type=lambda: 1, get_n_targets=lambda: 1, get_target=lambda i: label)
        save = Node('push button', 'Pay outside', relations=[relation])
        app = self.app(field, save)
        app.get_collection_iface = lambda: Collection(app)
        self.desk(app, kind=CollectingAtspi)
        rows = a11y.find(role='push button')['nodes']
        self.assertEqual([row['name'] for row in rows], ['Pay outside'])
        self.assertNotIn('labelled_by', rows[0])

    def test_every_other_failed_read_is_counted(self):
        for kind in ('state', 'count'):
            with self.subTest(kind=kind):
                self.desk(self.app(Node('panel', children=[Node('push button', 'Pay')], fail={kind: ALWAYS})))
                self.assertGreater(a11y.tree().get('unreadable', 0), 0)
        self.desk(self.app(Node('push button', 'Pay')), fail={'child': ALWAYS})
        self.assertGreater(a11y.find(name='Pay').get('unreadable', 0), 0)

    def test_o6_an_empty_title_and_a_control_without_a_name_work_as_before(self):
        self.desk(self.app(Node('panel', children=[Node('push button', '', actions=['click']),
                                                    Node('entry', 'Subject', text=Text('hello'))]), title=''))
        tree = a11y.tree()
        self.assertNotIn('unreadable', tree)
        self.assertEqual([(r['id'], r['role']) for r in tree['nodes']],
                         [('0', 'application'), ('0.0', 'frame'), ('0.0.0.0', 'push button'), ('0.0.0.1', 'entry')])
        self.assertEqual(tree['nodes'][-1]['text'], 'hello')
        found = a11y.find(role='push button')
        self.assertEqual(([r['id'] for r in found['nodes']], 'unreadable' in found), (['0.0.0.0'], False))

    def test_o6_a_child_the_application_says_it_does_not_have_is_no_failure(self):
        # Qt WebEngine: a count of 1, and then an answered null reference.
        self.desk(self.app(Node('section', children=[Node('label')], fail={'null': ALWAYS})))
        self.assertNotIn('unreadable', a11y.tree())
        self.assertNotIn('unreadable', a11y.find(name='Pay'))
        self.desk(self.app(Node('section', children=[Node('label')], fail={'null': ALWAYS, 'no_child': ALWAYS})))
        self.assertGreater(a11y.tree().get('unreadable', 0), 0)

    def test_marks_leave_an_unreadable_control_out(self):
        self.desk(self.app(Node('password text', 'Account', bounds=(5, 5, 50, 20), fail={'role': [False, True]}),
                           Node('push button', 'Save', bounds=(5, 50, 50, 20))))
        marks = a11y.interactive_in([0, 0, 400, 300], a11y.time.monotonic() + 1)
        self.assertEqual([m['name'] for m in marks], ['Save'])


    def test_a_read_that_fails_as_the_time_runs_out_is_recorded(self):
        for prop, call in (('name', a11y._title), ('child', lambda acc: a11y._child(acc, 0))):
            with self.subTest(prop=prop):
                node = Node('panel', 'Mail', children=[Node('label')], fail={prop: ALWAYS})
                missed = a11y.Missed()
                tokens = [(var, var.set(value)) for var, value in (
                    (a11y._missed, missed), (a11y._walk_budget, (a11y.time.monotonic() + 0.05, None)))]
                getter = 'get_name' if prop == 'name' else 'get_child_at_index'
                real = getattr(node, getter)
                setattr(node, getter, lambda *a: (a11y.time.sleep(0.06), real(*a))[1])
                try:
                    self.assertRaises(a11y._WalkStopped, call, node)
                finally:
                    for var, token in tokens:
                        var.reset(token)
                self.assertEqual(len(missed.apps), 1)

    def test_o2_no_label_from_a_sibling_window_whose_role_cannot_be_read(self):
        for kind in (Atspi, CollectingAtspi):
            with self.subTest(kind=kind.__name__):
                label = Node('label', 'secret label')
                relation = SimpleNamespace(get_relation_type=lambda: 1, get_n_targets=lambda: 1,
                                           get_target=lambda i: label)
                app = Node('application', 'Mail', children=[
                    Node('frame', 'Closed', children=[label], fail={'role': ALWAYS}),
                    Node('frame', 'Mail', children=[Node('push button', 'Save', relations=[relation])])])
                app.get_collection_iface = lambda: Collection(app)
                self.desk(app, kind=kind)
                rows = a11y.find(role='push button')['nodes']
                self.assertEqual([row['name'] for row in rows], ['Save'])
                self.assertNotIn('labelled_by', rows[0])


class Absence(Desk):
    """`wait --element` through its public entry; the watch child uses the same lookup (test_a11y_probe)."""

    def wait(self, absent=True, **element):
        return wait.until({'element': element, 'absent': absent, 'timeout': 0.3})['result']

    def test_a_stalled_application_is_no_proof_of_absence(self):
        for fail in ({'fail': {'name': ALWAYS}}, {'frame_fail': {'name': ALWAYS}}, {'frame_fail': {'count': ALWAYS}},
                     {'frame_fail': {'role': ALWAYS}}, {'frame_fail': {'state': ALWAYS}}):
            with self.subTest(fail=fail):
                self.desk(self.app(Node('push button', 'Pay'), **fail), other())
                self.assertEqual(self.wait(name='Pay'), 'unavailable')
                self.assertEqual(self.wait(role='push button', app='Mail'), 'unavailable')

    def test_a_control_whose_name_cannot_be_read_is_no_proof_of_absence(self):
        self.desk(self.app(Node('push button', 'Pay', fail={'name': ALWAYS})))
        self.assertEqual(self.wait(name='Pay'), 'unavailable')

    def test_a_control_that_vanished_during_the_walk_is_absent(self):
        gone = Node('push button', 'Pay', fail={'state': [True]})
        app = self.app(Node('push button', 'Save'), gone)
        self.desk(app)
        real = a11y.find

        def find(*args, **kwargs):
            reply = real(*args, **kwargs)
            if gone in self.frame.children:
                self.frame.children.remove(gone)
            return reply
        with patch.object(a11y, 'find', find):
            self.assertEqual(self.wait(name='Pay'), 'confirmed')

    def test_o6_controls_without_a_name_do_not_stop_a_wait(self):
        self.desk(self.app(Node('push button', ''), Node('push button', 'Save')))
        self.assertEqual(self.wait(name='Pay'), 'confirmed')
        self.assertEqual(self.wait(absent=False, name='Save'), 'confirmed')


class Point(Desk):
    def test_no_ocr_after_a_failed_read_and_still_after_a_miss(self):
        for fail, reads in (({'name': ALWAYS}, 0), (None, 1)):
            with self.subTest(fail=fail):
                self.desk(self.app(Node('push button', 'Save'), frame_fail=fail))
                with patch.object(ocr, 'read', return_value={'lines': [], 'password_fields': 'none'}) as read, \
                        patch.object(host, 'monitor', return_value=dict(x=0, y=0, w=400, h=300)):
                    self.assertEqual(api._point({'name': 'Pay'}), {'found': False})
                self.assertEqual(read.call_count, reads)


    def test_no_ocr_when_another_window_was_withheld_and_the_match_has_no_place(self):
        hidden = Node('application', 'Browser', pid=200, fail={'name': ALWAYS}, children=[Node('frame', 'Pay')])
        self.desk(hidden, self.app(Node('push button', 'Pay')))
        with patch.object(ocr, 'read', return_value={'lines': [], 'password_fields': 'none'}) as read, \
                patch.object(host, 'monitor', return_value=dict(x=0, y=0, w=400, h=300)):
            self.assertEqual(api._point({'name': 'Pay'}), {'found': False})
        read.assert_not_called()


class Acts(Desk):
    """O3 and O4 for a11y_act, through api.run."""

    def setUp(self):
        super().setUp()
        self.generation = grant()['generation']

    def act(self, node, action='click', reply='confirm', **settings):
        self.asked = []

        def answer(_):
            request = ask._load()
            self.asked.append((request['rule'], list(self.writes)))
            ask.ui(reply, request['id'], via='dialog-click')
        args = {'node': node, 'action': action, 'generation': self.generation, 'timeout': 0.05}
        if action == 'set_text':
            args['text'] = 'x'
        with patch.object(ask, '_wait', answer):
            try:
                return api.run('a11y_act', args, by='agent', **settings)
            except control.MirrorError as exc:
                return exc

    def code(self, *args, **kwargs):
        return getattr(self.act(*args, **kwargs), 'code', None)

    def test_o3_nothing_is_done_in_a_window_that_cannot_be_named(self):
        for where, how in (('fail', 'name'), ('frame_fail', 'name'), ('frame_fail', 'role'), ('fail', 'role')):
            for action in ('click', 'focus', 'set_text'):
                with self.subTest(where=where, how=how, action=action):
                    self.desk(self.app(Node('push button', 'Refresh', actions=['click'], editable=True),
                                       **{where: {how: ALWAYS}}))
                    self.assertEqual(self.code('0.0.0', action), 'unavailable')
                    self.assertEqual(self.writes, [])

    def test_o3_nothing_below_a_password_field_can_be_reached(self):
        for fail, code in ((None, 'sensitive'), ({'role': ALWAYS}, 'unavailable')):
            with self.subTest(fail=fail):
                self.desk(self.app(Node('password text', 'Account', fail=fail, children=[
                    Node('push button', 'Refresh', actions=['click'])])))
                self.assertEqual(self.code('0.0.0.0'), code)
                self.assertEqual(self.writes, [])

    def button(self, fail):
        return Node('push button', 'Refresh', actions=['click'], fail=fail)

    def test_o4_each_failed_fact_asks_first_and_a_no_writes_nothing(self):
        for fact in ('role', 'name', 'description', 'parent', 'state'):
            for reply, writes in (('deny', []), ('confirm', [('Refresh', 'click')])):
                with self.subTest(fact=fact, reply=reply):
                    self.writes.clear()
                    self.desk(self.app(self.button({fact: ALWAYS})))
                    result = self.act('0.0.0', reply=reply)
                    self.assertEqual(self.asked, [('unread', [])])
                    self.assertEqual(self.writes, writes)
                    if reply == 'deny':
                        self.assertEqual(result.code, 'declined')

    def test_o4_an_unreadable_dialog_around_a_plain_button_asks(self):
        for spot, fail in (('dialog', {'name': ALWAYS}), ('dialog', {'count': ALWAYS}), ('dialog', {'role': ALWAYS}),
                           ('label', {'name': ALWAYS}), ('label', {'role': ALWAYS})):
            with self.subTest(spot=spot, fail=fail):
                self.writes.clear()
                label = Node('label', 'Really?', fail=fail if spot == 'label' else None)
                button = self.button(None)
                dialog = Node('dialog', 'Question', children=[button, label])
                self.desk(self.app(dialog))
                acc = a11y.resolve('0.0.0.0')
                if spot == 'dialog':
                    dialog.fail = fail
                with patch.object(a11y, 'resolve', return_value=acc):
                    self.act('0.0.0.0', reply='deny')
                self.assertEqual(self.asked, [('unread', [])])
                self.assertEqual(self.writes, [])

    def test_o2_the_dialog_scan_stops_at_a_role_that_cannot_be_read(self):
        sibling = Node('panel', 'x', children=[Node('label', 'inside')], fail={'role': ALWAYS})
        self.desk(self.app(Node('dialog', 'Question', children=[self.button(None), sibling])))
        self.act('0.0.0.0', reply='deny')
        self.assertEqual((self.asked, sibling.child_reads), ([('unread', [])], 0))

    def test_o4_unattended_is_refused_and_focus_never_asks(self):
        self.desk(self.app(self.button({'name': ALWAYS})))
        self.assertEqual(self.code('0.0.0', unattended=('/policy', 'signature')), 'declined')
        self.assertEqual((self.asked, self.writes), ([], []))
        self.act('0.0.0', 'focus')
        self.assertEqual((self.asked, self.writes), ([], [('Refresh', 'focus')]))

    def test_o4_a_control_that_becomes_readable_during_the_question_is_a_changed_one(self):
        button = self.button({'description': ALWAYS})
        self.desk(self.app(button))
        real = ask.ui
        with patch.object(ask, 'ui', lambda *a, **k: (button.fail.clear(), real(*a, **k))):
            self.assertEqual(self.code('0.0.0'), 'stale_node')
        self.assertEqual(self.writes, [])

    def test_o6_a_plain_button_in_a_window_without_a_title_does_not_ask(self):
        self.desk(self.app(self.button(None), title=''))
        self.act('0.0.0')
        self.assertEqual((self.asked, self.writes), ([], [('Refresh', 'click')]))

    def test_o2_text_is_not_read_back_from_a_field_whose_role_cannot_be_read(self):
        text = Text(SECRET)
        self.desk(self.app(Node('password text', 'Account', text=text, editable=True, fail={'role': ALWAYS})))
        result = self.act('0.0.0', 'set_text')
        self.assertEqual(self.writes, [('Account', 'set_text')])
        self.assertNotIn(SECRET, f'{result} {getattr(result, "details", "")}')
        self.assertEqual(text.reads, 0)


PRIVATE = {'address': '0xb', 'pid': 100, 'title': '<withheld: a banking or payment page>', 'workspace': '9',
           'class': 'chrome-paypal.com__-Default', 'at': [5000, 0], 'size': [400, 300],
           'private': 'a banking or payment page'}
KEYS = {'type': [{'type': 'type', 'text': 'x'}],
        **{key: [{'type': 'key', 'keys': key.split('+')}] for key in ('SPACE', 'ENTER', 'DELETE', 'CTRL+D')}}


class Input(Desk):
    """O4 for input: the three answers of `focused`, through the gate that sends or holds the batch."""

    def asks(self, key, unattended=None):
        actions, asked = KEYS[key], []
        lines, owners = encode(actions, with_owners=True)
        with patch.object(control, 'held_keys', return_value=set()), patch.object(control, '_require_target'), \
                patch.object(api, '_close_binds', return_value=[]), \
                patch.object(ask, 'action', lambda what, *a, **k: asked.append((what['reason'], k['unattended']))):
            api._input_gate(actions, lines, owners, WINDOW, 1, None, unattended)
        return asked

    def test_an_unreadable_focus_asks_for_every_key_that_can_act(self):
        entry = lambda **kwargs: Node('entry', 'Subject', states=('focused',), **kwargs)
        for label, app in (
                ('state of another control', lambda: self.app(Node('panel', fail={'state': ALWAYS}), entry())),
                ('children', lambda: self.app(Node('panel', fail={'count': ALWAYS}), entry())),
                ('role', lambda: self.app(entry(fail={'role': ALWAYS}))),
                ('title', lambda: self.app(entry(), frame_fail={'name': ALWAYS})),
                ('application', lambda: self.app(entry(), fail={'name': ALWAYS})),
                ('process id', lambda: self.app(entry(), fail={'pid': ALWAYS}))):
            for key in KEYS:
                with self.subTest(label=label, key=key):
                    self.desk(app())
                    self.assertEqual(len(self.asks(key)), 1)
        self.assertEqual(self.asks('type', unattended=('/policy', 'x'))[0][1], True)

    def test_a_process_that_hyprland_keeps_out_of_the_walk_is_still_asked_about(self):
        # #182: an agent's own read is kept out of it; the gate is not, inside and beside the private window.
        self.rows = self.rows[:1] + [PRIVATE]
        self.desk(self.app(Node('push button', 'Delete account', states=('focused',)), title='Summary'))
        self.assertEqual(len(self.asks('SPACE')), 1)
        self.assertEqual(a11y.find(role='push button')['nodes'], [])
        self.desk(self.app(Node('password text', 'Password', states=('focused',)), title='Mail (2)'))
        self.assertEqual(len(self.asks('type')), 1)

    def test_a_complete_search_works_as_before(self):
        self.desk(self.app(Node('entry', 'Subject', states=('focused',))))
        self.assertEqual([key for key in KEYS if self.asks(key)], [])
        # No focus at all: Enter and Delete ask, typing does not (#144).
        self.desk(self.app(Node('entry', 'Subject')))
        self.assertEqual([key for key in KEYS if self.asks(key)], ['ENTER', 'DELETE'])

    # -- #182: a search that stopped at a limit is not "no focus" --------------------------------------

    def timed_out_walk(self, count_failure=False, slow_pid=False):
        later = other()
        self.desk(self.app(Node('entry', 'Subject', states=('focused',))), later,
                  fail={'count': [False, count_failure]})
        now = [0.]
        def slow_name():
            now[0] += 6
            return later.name
        def get_pid():
            now[0] += 6 if slow_pid else 0
            return later.pid
        with patch.object(a11y.time, 'monotonic', lambda: now[0]), patch.object(later, 'get_name', slow_name), \
                patch.object(later, 'get_process_id', get_pid):
            return a11y.focused(WINDOW)

    def test_unreadable_count_after_timeout_is_unread(self):
        self.assertTrue(self.timed_out_walk(count_failure=True)['unread'])

    def test_pid_scan_after_timeout_has_a_deadline(self):
        self.assertTrue(self.timed_out_walk(slow_pid=True)['unread'])

    def test_a_search_that_stopped_at_the_depth_or_size_limit_asks(self):
        entry = lambda: Node('entry', 'Subject', states=('focused',))
        rows = lambda: [Node('label', f'Row {i}') for i in range(40)]
        for label, cap, content, unread in (
                ('deep', 20000, lambda: [nested(Node('panel', children=[entry()]), 64)], True),
                ('deep, and a focus above', 20000,
                 lambda: [entry(), nested(Node('panel', children=[entry()]), 64)], True),
                ('at the limit, nothing below', 20000, lambda: [nested(entry(), 64)], False),
                ('many', 20, lambda: [*rows(), entry()], True),
                ('many, and a focus before', 20, lambda: [entry(), *rows()], True),
                ('many, and they fit', 43, lambda: [*rows(), entry()], False)):
            with self.subTest(label=label), patch.object(a11y, 'VISIT_CAP', cap):
                self.desk(self.app(*content()))
                self.assertEqual(a11y.focused(WINDOW)['unread'], unread)
                self.assertEqual(len(self.asks('type')), unread)

    def test_the_size_of_another_application_does_not_count(self):
        big = Node('application', 'Notes', pid=200, children=[
            Node('frame', 'Notes', pid=200, children=[Node('label', 'Row', pid=200) for _ in range(40)])])
        with patch.object(a11y, 'VISIT_CAP', 20):
            self.desk(big, self.app(Node('entry', 'Subject', states=('focused',))))
            self.assertEqual(self.asks('type'), [])

    def test_time_that_runs_out_counts_until_this_application_was_searched_to_its_end(self):
        real, checks, stop_at = a11y._check_budget, [], None

        def check():
            if a11y._walk_budget.get():
                checks.append(None)
                if len(checks) == stop_at:
                    raise a11y._WalkStopped
            real()

        def search(stop, *apps):
            nonlocal stop_at
            stop_at = stop
            checks.clear()
            self.desk(*apps)
            return a11y.focused(WINDOW)

        mail = lambda: self.app(Node('entry', 'Subject', states=('focused',)), Node('label', 'Last'))
        self.enterContext(patch.object(a11y, '_check_budget', check))
        self.assertFalse(search(None, mail())['unread'])
        alone = len(checks)
        search(None, mail(), other(), other())
        total = len(checks)
        self.assertGreater(total, alone + 5)
        for stop in range(1, total + 1):
            with self.subTest(stop=stop):
                self.assertEqual(search(stop, mail(), other(), other())['unread'], stop <= alone)
        search(None, other(), mail())
        for stop in range(1, len(checks) + 1):
            with self.subTest(stop=stop, first='other'):
                self.assertTrue(search(stop, other(), mail())['unread'])
        # One process can register twice, and its second part may have the focus.
        second = lambda: self.app(Node('push button', 'Delete', states=('focused',)))
        search(None, mail(), other(), second())
        for stop in range(1, len(checks) + 1):
            with self.subTest(stop=stop, last='second part'):
                self.assertTrue(search(stop, mail(), other(), second())['unread'])

    def test_a_later_application_that_fails_and_uses_up_the_time_does_not_count(self):
        real, late = a11y.time.monotonic, [0]

        def get_name():
            late[0] += 6
            return ''

        self.enterContext(patch.object(a11y.time, 'monotonic', lambda: real() + late[0]))
        for label, pid, fail, unread in (
                ('another process', 300, {}, False), ('this process', 100, {}, True),
                ('no process id', 300, {'pid': ALWAYS}, True)):
            with self.subTest(label=label):
                stalled = Node('application', 'Slow', pid=pid, fail={'name': ALWAYS, **fail})
                stalled.get_name = get_name
                self.desk(self.app(Node('entry', 'Subject', states=('focused',))), other(), stalled)
                self.assertEqual(a11y.focused(WINDOW)['unread'], unread)

    def test_a_stalled_application_elsewhere_does_not_matter(self):
        stalled = Node('application', 'Slow', pid=300, fail={'name': ALWAYS, 'role': ALWAYS, 'count': ALWAYS})
        self.desk(stalled, self.app(Node('entry', 'Subject', states=('focused',))))
        self.assertEqual(self.asks('type'), [])

    def test_a_focus_that_becomes_readable_after_the_yes_sends_nothing(self):
        field = Node('entry', 'Subject', states=('focused',), fail={'role': [True]})
        self.desk(self.app(field))
        with self.assertRaises(control.MirrorError) as caught:
            self.asks('type')
        self.assertEqual(caught.exception.code, 'stale_node')


    def test_a_fact_that_becomes_readable_after_the_yes_sends_nothing(self):
        # The control itself was found and read; only its description was not.
        self.desk(self.app(Node('entry', 'Subject', states=('focused',), fail={'description': [True, True]})))
        with self.assertRaises(control.MirrorError) as caught:
            self.asks('type')
        self.assertEqual(caught.exception.code, 'stale_node')
        self.desk(self.app(Node('entry', 'Subject', states=('focused',), fail={'description': ALWAYS})))
        self.assertEqual(len(self.asks('type')), 1, 'still unreadable: the same element, so the yes holds')


class Mask(Desk):
    """O5: the password check of a capture."""
    RECT = (0, 0, 400, 300)

    def status(self, rect=RECT):
        with patch.object(mask, '_a11y_enabled', return_value=True), patch.object(mask, 'MAX_SECONDS', 5):
            return mask.password_boxes(rect)[1]

    def test_a_password_field_beside_a_window_private_to_hyprland_is_still_found(self):
        # #182: the capture's check reads a process that an agent's own read is kept out of.
        self.rows = [self.rows[0], PRIVATE]
        for title, want in (('Mail', ([(0, 0, 400, 300)], 'hidden')), ('Mail (2)', ([], 'not_checked'))):
            with self.subTest(title=title):
                self.desk(self.app(Node('password text', 'Account', bounds=(5, 5, 50, 20)), title=title))
                with patch.object(mask, '_a11y_enabled', return_value=True), patch.object(mask, 'MAX_SECONDS', 5):
                    self.assertEqual(mask.password_boxes(self.RECT), want)

    def test_password_search_at_the_depth_limit(self):
        for role, depth, status in (('password text', 65, 'not_checked'), ('label', 65, 'not_checked'),
                                    ('password text', 64, 'hidden'), ('label', 64, 'none')):
            with self.subTest(role=role, depth=depth):
                self.desk(self.app(nested(Node(role, bounds=(5, 5, 50, 20)), depth)))
                self.assertEqual(self.status(), status)

    def test_deep_window_elsewhere_is_not_entered(self):
        self.rows.append({**self.rows[0], 'address': '0xb', 'pid': 300, 'title': 'Other', 'at': [1000, 0]})
        self.desk(self.app(), self.app(nested(Node('label'), 65), title='Other', pid=300))
        self.assertEqual(self.status(), 'none')
        self.assertEqual(self.frame.child_reads, 0)

    def test_depth_limit_uses_the_covered_window_even_when_application_pid_is_elsewhere(self):
        self.rows.append({**self.rows[0], 'address': '0xb', 'pid': 300, 'title': 'Other', 'at': [1000, 0]})
        for pid in (100, 300):
            for fail in (None, {'count': ALWAYS}):
                with self.subTest(app_pid=pid, fail=fail):
                    edge = Node('panel', fail=fail, children=[] if fail else [Node('label')])
                    app = self.app(nested(edge, 64))
                    app.pid = pid
                    self.desk(app)
                    self.assertEqual(self.status(), 'not_checked')

    def test_a_password_check_that_stopped_at_the_size_limit_is_not_checked(self):
        for cap, status in ((20, 'not_checked'), (20000, 'none')):
            with self.subTest(cap=cap), patch.object(a11y, 'VISIT_CAP', cap):
                self.desk(self.app(*(Node('label', f'Row {i}') for i in range(40))))
                self.assertEqual(self.status(), status)

    def test_o5_each_failed_read_under_the_capture_is_not_checked(self):
        password = lambda **kwargs: Node('password text', 'Account', bounds=(5, 5, 50, 20), **kwargs)
        for label, app in (
                ('role', lambda: self.app(password(fail={'role': ALWAYS}))),
                ('state', lambda: self.app(password(fail={'state': ALWAYS}))),
                ('children', lambda: self.app(Node('panel', children=[password()], fail={'count': ALWAYS}))),
                ('child', lambda: self.app(Node('panel', children=[password()], fail={'child': ALWAYS}))),
                ('title', lambda: self.app(password(), frame_fail={'name': ALWAYS})),
                ('application', lambda: self.app(password(), fail={'name': ALWAYS})),
                ('window role', lambda: self.app(password(), frame_fail={'role': ALWAYS}))):
            with self.subTest(label=label):
                self.desk(app())
                self.assertEqual(self.status(), 'not_checked')

    def test_loading_the_library_does_not_use_up_the_time_for_the_check(self):
        # A new process (every CLI capture) spends 80 ms on it, over half of the 150 ms.
        loaded, atspi = [], self.desk(self.app())

        def load():
            if not loaded:
                loaded.append(a11y.time.sleep(0.3))
            return atspi
        with patch.object(a11y, '_atspi', load), patch.object(mask, '_a11y_enabled', return_value=True), \
                patch.object(mask, 'MAX_SECONDS', 0.25):
            self.assertEqual(mask.password_boxes(self.RECT)[1], 'none')

    def test_o5_a_desktop_that_cannot_be_listed_is_not_checked(self):
        for kind in ('count', 'child'):
            with self.subTest(kind=kind):
                self.desk(self.app(), fail={kind: ALWAYS})
                self.assertEqual(self.status(), 'not_checked')

    def test_o5_the_same_failure_elsewhere_is_still_none(self):
        self.rows.append({**self.rows[0], 'address': '0xb', 'pid': 300, 'title': 'Slow', 'at': [1000, 0]})
        for fail in ('name', 'role', 'count'):
            with self.subTest(fail=fail):
                self.desk(self.app(), Node('application', 'Slow', pid=300, fail={fail: ALWAYS}, children=[Node('frame')]))
                self.assertEqual(self.status(), 'none')

    def test_a_failed_read_counts_when_only_the_application_process_is_elsewhere(self):
        self.rows.append({**self.rows[0], 'address': '0xb', 'pid': 300, 'title': 'Other', 'at': [1000, 0]})

        def password(**fail):
            return Node('password text', 'Account', bounds=(5, 5, 50, 20), fail=fail)
        for label, content, fail, status in (
                ('nothing', password(), {}, 'hidden'),
                ('role', password(role=ALWAYS), {}, 'not_checked'),
                ('state', password(state=ALWAYS), {}, 'not_checked'),
                ('children', Node('panel', children=[password()], fail={'count': ALWAYS}), {}, 'not_checked'),
                ('child', Node('panel', children=[password()], fail={'child': ALWAYS}), {}, 'not_checked'),
                ('window title', password(), {'name': ALWAYS}, 'not_checked'),
                ('window role', password(), {'role': ALWAYS}, 'not_checked'),
                ('window state', password(), {'state': ALWAYS}, 'not_checked'),
                ('window title and process', password(), {'name': ALWAYS, 'pid': ALWAYS}, 'not_checked')):
            for more in ([], [Node('frame', 'Other', pid=300)]):
                with self.subTest(label=label, windows=1 + len(more)):
                    app = self.app(content, frame_fail=fail)
                    app.pid = 300
                    app.children.extend(more)
                    self.desk(app)
                    self.assertEqual(self.status(), status)

    def test_a_failed_read_in_a_second_window_elsewhere_does_not_matter(self):
        self.rows.extend({**self.rows[0], 'address': f'0x{pid}', 'pid': pid, 'title': str(pid), 'at': [1000, 0]}
                         for pid in (300, 400))
        for read, getter in (('name', 'get_name'), ('state', 'get_state_set')):
            with self.subTest(read=read):
                second = Node('frame', '400', pid=400, fail={read: ALWAYS})
                self.desk(Node('application', 'Slow', pid=300, children=[Node('frame', '300', pid=300), second]))
                with patch.object(second, getter, wraps=getattr(second, getter)) as failing:
                    self.assertEqual(self.status(), 'none')
                failing.assert_called()

    def test_many_unreadable_windows_ask_for_each_process_once(self):
        self.rows.append({**self.rows[0], 'address': '0xb', 'pid': 300, 'title': 'Other', 'at': [1000, 0]})
        self.desk(Node('application', 'Slow', pid=300, children=[
            Node('frame', 'Other', pid=300, fail={'state': ALWAYS}) for _ in range(40)]))
        with patch.object(a11y, '_pid', wraps=a11y._pid) as asked:
            self.assertEqual(self.status(), 'none')
        self.assertEqual(asked.call_count, 41)

    def test_o5_a_window_placed_without_a_process_id_is_never_outside(self):
        # The title belongs to a window outside the capture, the password field to one inside.
        self.rows[0].update(title='Sign in - A')
        self.rows.append({**self.rows[0], 'address': '0xb', 'pid': 300, 'title': 'Sign in', 'at': [1000, 0]})
        app = self.app(Node('password text', bounds=(5, 5, 50, 20)), title='Sign in', fail={'pid': ALWAYS},
                       frame_fail={'pid': ALWAYS})
        self.desk(app)
        self.assertEqual(self.status(), 'not_checked')

    def test_o5_a_process_id_that_no_window_has_is_never_outside(self):
        # Hyprland and the accessibility bus can know one application by different processes.
        self.rows[0].update(title='Sign in - A')
        self.rows.append({**self.rows[0], 'address': '0xb', 'pid': 300, 'title': 'Sign in', 'at': [1000, 0]})
        self.desk(self.app(Node('password text', bounds=(5, 5, 50, 20)), title='Sign in', pid=555))
        self.assertEqual(self.status(), 'not_checked')

    def test_o5_one_application_with_a_window_on_each_side(self):
        self.rows.append({**self.rows[0], 'address': '0xb', 'title': 'Other', 'at': [1000, 0]})
        app = Node('application', 'Mail', children=[Node('frame', 'Mail', fail={'name': ALWAYS}, children=[
            Node('password text', bounds=(5, 5, 50, 20))]), Node('frame', 'Other')])
        self.desk(app)
        self.assertEqual(self.status(), 'not_checked')
        self.assertEqual(self.status((2000, 0, 10, 10)), 'none')

    def test_o6_a_child_the_application_says_it_does_not_have_is_no_failure(self):
        for fail, status in (({'null': ALWAYS}, 'none'), ({'null': ALWAYS, 'no_child': ALWAYS}, 'not_checked')):
            with self.subTest(fail=fail):
                self.desk(self.app(Node('section', children=[Node('label')], fail=fail)))
                self.assertEqual(self.status(), status)

    def test_o6_a_window_without_a_title_is_checked_as_before(self):
        self.desk(self.app(Node('push button', ''), title=''), other())
        self.assertEqual(self.status(), 'none')
        self.desk(self.app(Node('password text', bounds=(5, 5, 50, 20)), title=''))
        self.assertEqual(self.status(), 'hidden')


class Hyprland(Base):
    """What Hyprland's own replies leave out."""

    def windows(self, **changes):
        row = {'address': '0xa', 'class': 'foot', 'title': 'shell', 'at': [0, 0], 'size': [10, 10],
               'workspace': {'name': '1'}, **changes}
        row = {k: v for k, v in row.items() if v is not Ellipsis}
        with patch.object(host, 'ctl', return_value=control.json.dumps([row])):
            return host.windows()[0]

    def test_a_window_without_a_class_or_title_is_private_and_an_empty_one_is_not(self):
        for changes in ({'class': ...}, {'title': ...}, {'class': None}, {'title': 3}):
            with self.subTest(changes=changes):
                self.assertTrue(self.windows(**changes)['private'])
        self.assertIsNone(self.windows(**{'class': '', 'title': ''})['private'])

    def test_a_monitor_without_a_workspace_name_is_an_error(self):
        for monitor, names in (({'activeWorkspace': {'name': '1'}, 'specialWorkspace': {'name': ''}}, {'1'}),
                               ({'activeWorkspace': {}}, None), ({}, None)):
            with self.subTest(monitor=monitor), patch.object(host, 'ctl', return_value=control.json.dumps([monitor])):
                if names:
                    self.assertEqual(host.visible_workspaces(), names)
                else:
                    self.assertRaises(ValueError, host.visible_workspaces)

    def test_a_private_window_without_a_place_refuses_the_capture_while_it_is_shown(self):
        row = {'private': 'a password manager', 'workspace': '1'}
        for place in ({}, {'at': [0, None], 'size': [1, 1]}, {'at': None, 'size': [1, 1]},
                      {'at': [500, None], 'size': [9, 9]}, {'at': [500, 500], 'size': [-1, 10]},
                      {'at': [500, 500], 'size': [0, 0]}):
            with self.subTest(place=place):
                self.assertIn('password manager', privacy.refuse((500, 500, 5, 5), [{**row, **place}], {'1'}) or '')
                self.assertIsNone(privacy.refuse((500, 500, 5, 5), [{**row, **place}], {'2'}))
        self.assertIsNone(privacy.refuse((500, 500, 5, 5), [{'private': None, 'workspace': '1'}], {'1'}))


if __name__ == '__main__':
    import unittest
    unittest.main()
