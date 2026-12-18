"""Tests for AT-SPI Collection search, walk fallback/parity, and node metadata (O7)."""
from threading import Event
from types import SimpleNamespace
from unittest.mock import call, patch

from test_invariants import Base
from ai_mirror import a11y, host


class FakeStateSet:
    def __init__(self, states):
        self._states = set(states)

    def contains(self, state):
        return state in self._states


class FakeMatchRule:
    def __init__(self, states, statematchtype, attributes, attributematchtype,
                 roles, rolematchtype, interfaces, interfacematchtype, invert):
        self.states = states
        self.statematchtype = statematchtype
        self.roles = list(roles or [])
        self.rolematchtype = rolematchtype
        self.invert = invert


class FakeRelation:
    def __init__(self, rel_type, targets):
        self._type = rel_type
        self._targets = list(targets)

    def get_relation_type(self):
        return self._type

    def get_n_targets(self):
        return len(self._targets)

    def get_target(self, i):
        return self._targets[i]


class FakeText:
    def __init__(self, content='', caret=-1):
        self._content = content
        self._caret = caret

    def get_character_count(self):
        return len(self._content)

    def get_text(self, start, end):
        return self._content[start:end]

    def get_caret_offset(self):
        return self._caret


class FakeCollection:
    def __init__(self, owner, *, fail=False, on_call=None):
        self._owner = owner
        self._fail = fail
        self._on_call = on_call
        self.calls = []

    def get_matches(self, rule, sortby, count, traverse):
        self.calls.append((rule, sortby, count, traverse))
        if self._on_call is not None:
            self._on_call()
        if self._fail:
            raise RuntimeError('GLib.Error: Collection unsupported')
        out = []

        def visit(node):
            for child in node._children:
                if len(out) >= count:
                    return
                if _rule_matches(child, rule):
                    out.append(child)
                if traverse:
                    visit(child)

        visit(self._owner)
        return out


def _rule_matches(node, rule: FakeMatchRule) -> bool:
    if rule.states is not None and rule.statematchtype == FakeAtspi.CollectionMatchType.ALL:
        if any(not node._state_set.contains(s) for s in rule.states._states):
            return False
    if rule.roles:
        node_role = FakeAtspi._ROLE_BY_NAME.get(node._role.lower())
        if rule.rolematchtype == FakeAtspi.CollectionMatchType.ANY and node_role not in rule.roles:
            return False
    return True


class FakeAtspi:
    CoordType = SimpleNamespace(SCREEN=0, WINDOW=1)
    CollectionMatchType = SimpleNamespace(INVALID=0, ALL=1, ANY=2, NONE=3, EMPTY=4)
    CollectionSortOrder = SimpleNamespace(INVALID=0, CANONICAL=1)
    RelationType = SimpleNamespace(LABELLED_BY=1, LABEL_FOR=2)
    StateType = SimpleNamespace(
        SHOWING=1, ENABLED=2, FOCUSED=3, FOCUSABLE=4, EDITABLE=5, CHECKED=6,
        SELECTED=7, EXPANDED=8, COLLAPSED=9, PRESSED=10, SENSITIVE=11, MULTI_LINE=12,
    )
    Role = SimpleNamespace(
        APPLICATION=1, FRAME=2, PANEL=3, BUTTON=4, PUSH_BUTTON=5,
        ENTRY=6, TEXT=7, SLIDER=8, CHECK_BOX=9, LABEL=10,
    )
    _NAME_BY_ROLE = {
        1: 'application', 2: 'frame', 3: 'panel', 4: 'button', 5: 'push button',
        6: 'entry', 7: 'text', 8: 'slider', 9: 'check box', 10: 'label',
    }
    _ROLE_BY_NAME = {v: k for k, v in _NAME_BY_ROLE.items()}

    class StateSet:
        @staticmethod
        def new(states):
            return FakeStateSet(states)

    class MatchRule:
        @staticmethod
        def new(*args):
            return FakeMatchRule(*args)

    @classmethod
    def role_get_name(cls, role_val):
        return cls._NAME_BY_ROLE.get(role_val)

    def __init__(self, desktop):
        self._desktop = desktop
        self.timeouts = []

    def set_timeout(self, val, startup):
        self.timeouts.append((val, startup))

    def get_desktop(self, _index):
        return self._desktop


class FakeNode:
    def __init__(self, name, role, *children, showing=True, states=(), pid=None,
                 bounds=(3, 5, 20, 10), text=None, relations=(), collection=False,
                 collection_fail=False, collection_on_call=None):
        self._name = name
        self._role = role
        self._children = list(children)
        self._parent = None
        self._index = -1
        for i, child in enumerate(self._children):
            child._parent = self
            child._index = i
        st = set(states)
        if showing:
            st.add(FakeAtspi.StateType.SHOWING)
        self._state_set = FakeStateSet(st)
        self._pid = pid
        self._bounds = bounds
        self._text = text
        self._relations = list(relations)
        self.collection = (FakeCollection(self, fail=collection_fail, on_call=collection_on_call)
                           if collection else None)

    def get_name(self):
        return self._name

    def get_role_name(self):
        return self._role

    def get_child_count(self):
        return len(self._children)

    def get_child_at_index(self, i):
        return self._children[i] if 0 <= i < len(self._children) else None

    def get_parent(self):
        return self._parent

    def get_index_in_parent(self):
        return self._index

    def get_process_id(self):
        return self._pid

    def get_state_set(self):
        return self._state_set

    def get_component_iface(self):
        if self._bounds is None:
            return None
        x, y, w, h = self._bounds
        return SimpleNamespace(get_extents=lambda _coord: SimpleNamespace(x=x, y=y, width=w, height=h))

    def get_action_iface(self):
        return None

    def get_text_iface(self):
        return self._text

    def get_value_iface(self):
        return None

    def get_relation_set(self):
        return self._relations

    def get_collection_iface(self):
        return self.collection


def _make_app(*, app_collection=False, frame_collection=False):
    label_user = FakeNode('Username', 'label')
    btn_save = FakeNode('Save', 'button', bounds=(10, 20, 40, 15))
    btn_cancel = FakeNode('Cancel', 'button', bounds=(60, 20, 40, 15))
    entry = FakeNode(
        'User input', 'entry',
        text=FakeText('alice', caret=3),
        relations=[FakeRelation(FakeAtspi.RelationType.LABELLED_BY, [label_user])],
        bounds=(10, 40, 100, 20),
    )
    hidden_btn = FakeNode('Save Hidden', 'button', showing=False)
    hidden_panel = FakeNode('Hidden Panel', 'panel',
                            FakeNode('Save Inside Hidden', 'button', showing=True),
                            showing=False)
    panel = FakeNode('Toolbar', 'panel', btn_save, btn_cancel, hidden_btn, hidden_panel, label_user, entry)
    frame_main = FakeNode('Document', 'frame', panel, collection=frame_collection)
    frame_dialog = FakeNode('Save Dialog', 'frame',
                            FakeNode('Save As', 'button', bounds=(5, 5, 30, 12)),
                            collection=frame_collection)
    app = FakeNode('Chromium', 'application', frame_main, frame_dialog,
                   pid=42, collection=app_collection)
    return app


class CollectionParityAndFallback(Base):
    def setUp(self):
        super().setUp()
        self.windows = [
            {'pid': 42, 'title': 'Document', 'at': [100, 50], 'address': '0x1'},
            {'pid': 42, 'title': 'Save Dialog', 'at': [200, 80], 'address': '0x2'},
        ]
        self.enterContext(patch.object(host, 'windows', return_value=self.windows))

    def _run_find(self, desktop, **kwargs):
        spi = FakeAtspi(desktop)
        with patch.object(a11y, '_atspi', return_value=spi):
            return a11y.find(**kwargs), spi

    def test_password_subtree_with_collection_and_marks(self):
        child = FakeNode('secret child', 'button')
        password = FakeNode('Password', 'password text', child, text=FakeText('secret value'))
        public = FakeNode('Save', 'button', relations=[
            FakeRelation(FakeAtspi.RelationType.LABELLED_BY, [password, child])])
        frame = FakeNode('Document', 'frame', password, public)
        app = FakeNode('Browser', 'application', frame, pid=42, collection=True)
        desktop = FakeNode('', 'desktop', app)
        result, spi = self._run_find(desktop, role='button')
        self.assertTrue(app.collection.calls)
        self.assertEqual([row['name'] for row in result['nodes']], ['Save'])
        self.assertNotIn('labelled_by', result['nodes'][0])
        result, _ = self._run_find(desktop, name='Password')
        self.assertEqual(result['nodes'][0]['withheld'], 'password')
        self.assertNotIn('text', result['nodes'][0])
        self.windows[0]['workspace'] = '1'
        with patch.object(a11y, '_atspi', return_value=spi), patch.object(host, 'visible_workspaces', return_value={'1'}):
            marks = a11y.interactive_in([0, 0, 400, 400], a11y.time.monotonic() + 1)
        self.assertEqual([mark['name'] for mark in marks], ['Save'])

    def test_replaced_frame_at_vetted_index(self):
        old = FakeNode('Document', 'frame')
        private = FakeNode('Revolut - Payments', 'frame', FakeNode('Pay', 'button'))

        def replace():
            app._children[0] = private
            private._parent, private._index = app, 0

        app = FakeNode('Chromium', 'application', old, collection=True, collection_on_call=replace)
        res, _ = self._run_find(FakeNode('', 'desktop', app), role='button')
        self.assertEqual(res['nodes'], [])

    def test_relation_to_withheld_frame(self):
        secret = FakeNode('private label', 'label')
        entry = FakeNode('Email', 'entry', relations=[
            FakeRelation(FakeAtspi.RelationType.LABELLED_BY, [secret])])
        app = FakeNode('Chromium', 'application', FakeNode('Document', 'frame', entry),
                       FakeNode('Revolut - Payments', 'frame', secret))
        with patch.object(secret, 'get_name', wraps=secret.get_name) as read:
            res, _ = self._run_find(FakeNode('', 'desktop', app), role='entry')
        read.assert_not_called()
        self.assertNotIn('labelled_by', res['nodes'][0])

    def test_limit_one_before_slow_second_match(self):
        late = FakeNode('Late', 'button')
        frame = FakeNode('Document', 'frame', FakeNode('First', 'button'), late)
        app = FakeNode('Chromium', 'application', frame, collection=True)
        cancel = Event()
        with patch.object(late, 'get_parent', side_effect=cancel.set):
            res, spi = self._run_find(FakeNode('', 'desktop', app), role='button', limit=1,
                                      cancel=cancel)
        self.assertEqual([row['name'] for row in res['nodes']], ['First'])
        self.assertFalse(cancel.is_set())
        self.assertEqual(spi.timeouts[-1], (800, 15000))

    def test_app_collection_matches_walk_parity(self):
        walk_desktop = FakeNode('', 'desktop', _make_app(app_collection=False))
        col_app = _make_app(app_collection=True)
        col_desktop = FakeNode('', 'desktop', col_app)

        for query in (
            dict(role='button'),
            dict(name='Save'),
            dict(name='Save', role='button'),
            dict(role='button', limit=2),
            dict(role='entry'),
            dict(role='slider'),  # empty result on an app with content
        ):
            with self.subTest(query=query):
                col_app.collection.calls.clear()
                walk_res, _ = self._run_find(walk_desktop, **query)
                col_res, _ = self._run_find(col_desktop, **query)
                self.assertEqual(col_res['nodes'], walk_res['nodes'])
                self.assertEqual(col_res['content'], walk_res['content'])
                self.assertEqual(col_res.get('note'), walk_res.get('note'))
                self.assertTrue(col_app.collection.calls)

    def test_frame_collection_matches_walk_parity(self):
        walk_desktop = FakeNode('', 'desktop', _make_app(frame_collection=False))
        col_app = _make_app(frame_collection=True)
        col_desktop = FakeNode('', 'desktop', col_app)

        for query in (dict(role='button'), dict(name='Save'), dict(role='slider')):
            with self.subTest(query=query):
                for frame in col_app._children:
                    frame.collection.calls.clear()
                walk_res, _ = self._run_find(walk_desktop, **query)
                col_res, _ = self._run_find(col_desktop, **query)
                self.assertEqual(col_res['nodes'], walk_res['nodes'])
                self.assertEqual(col_res['content'], walk_res['content'])
                self.assertEqual(col_res.get('note'), walk_res.get('note'))
                self.assertTrue(all(f.collection.calls for f in col_app._children))

    def test_fallback_when_app_lacks_collection(self):
        # GTK4 exposes no Collection interface; walk must still find the control.
        gtk4_app = _make_app(app_collection=False, frame_collection=False)
        desktop = FakeNode('', 'desktop', gtk4_app)
        res, _ = self._run_find(desktop, name='Save', role='button')
        self.assertEqual([n['name'] for n in res['nodes']], ['Save', 'Save As'])

    def test_fallback_when_role_cannot_be_expressed_in_match_rule(self):
        custom = FakeNode('Sparkline', 'custom widget')
        frame = FakeNode('Document', 'frame', custom)
        app = FakeNode('Chromium', 'application', frame, pid=42, collection=True)
        desktop = FakeNode('', 'desktop', app)
        res, _ = self._run_find(desktop, role='custom widget')
        self.assertEqual([n['name'] for n in res['nodes']], ['Sparkline'])
        self.assertEqual(app.collection.calls, [])

    def test_fallback_when_collection_get_matches_raises(self):
        frame = FakeNode('Document', 'frame', FakeNode('Save', 'button'))
        app = FakeNode('Chromium', 'application', frame, pid=42, collection=True, collection_fail=True)
        desktop = FakeNode('', 'desktop', app)
        res, _ = self._run_find(desktop, role='button')
        self.assertEqual([n['name'] for n in res['nodes']], ['Save'])
        self.assertEqual(len(app.collection.calls), 1)

    def test_privacy_never_queries_collection_on_withheld_app_or_frame(self):
        vault = FakeNode('1Password', 'application',
                         FakeNode('Personal Vault', 'frame', FakeNode('Unlock', 'button')),
                         collection=True)
        bank_frame = FakeNode('Revolut - Payments', 'frame',
                              FakeNode('Pay', 'button'), collection=True)
        ok_frame = FakeNode('Document', 'frame',
                            FakeNode('Save', 'button'), collection=True)
        chrome = FakeNode('Google Chrome', 'application', bank_frame, ok_frame,
                          pid=42, collection=True)
        desktop = FakeNode('', 'desktop', vault, chrome)

        res, _ = self._run_find(desktop, role='button')
        self.assertEqual([n['name'] for n in res['nodes']], ['Save'])
        self.assertEqual(res['withheld'], 2)
        self.assertEqual(vault.collection.calls, [])
        self.assertEqual(chrome.collection.calls, [])
        self.assertEqual(bank_frame.collection.calls, [])
        self.assertEqual(len(ok_frame.collection.calls), 1)

    def test_empty_frame_without_children_still_reports_no_content(self):
        empty_app = FakeNode('Chromium', 'application', FakeNode('Document', 'frame'),
                             pid=42, collection=True)
        desktop = FakeNode('', 'desktop', empty_app)
        res, _ = self._run_find(desktop, role='button')
        self.assertEqual(res['nodes'], [])
        self.assertFalse(res['content'])
        self.assertIn('no accessibility content', res['note'])

    def test_deadline_cancel_and_timeout_restore_in_collection_path(self):
        for stop in ('deadline', 'cancel'):
            with self.subTest(stop=stop):
                cancel = Event()
                clock = [1.0]

                def slow():
                    if stop == 'deadline':
                        clock[0] += 6.0
                    else:
                        cancel.set()

                frame = FakeNode('Document', 'frame', FakeNode('Save', 'button'))
                app = FakeNode('Chromium', 'application', frame, pid=42,
                               collection=True, collection_on_call=slow)
                desktop = FakeNode('', 'desktop', app)
                with patch('time.monotonic', side_effect=lambda: clock[0]):
                    res, spi = self._run_find(desktop, role='button', cancel=cancel)
                self.assertTrue(res['truncated'])
                self.assertEqual(spi.timeouts, [(1000, -1), (800, 15000)])

    def test_visit_cap_bounds_collection_query_and_results(self):
        buttons = [FakeNode(f'B{i}', 'button') for i in range(10)]
        frame = FakeNode('Document', 'frame', *buttons)
        app = FakeNode('Chromium', 'application', frame, pid=42, collection=True)
        desktop = FakeNode('', 'desktop', app)
        with patch.object(a11y, 'VISIT_CAP', 5):
            res, _ = self._run_find(desktop, role='button', limit=20)
        # app (1) + frame (1) + 3 buttons = 5 <= VISIT_CAP
        self.assertEqual(len(res['nodes']), 3)
        self.assertLessEqual(app.collection.calls[0][2], 5)


class NodeMetadata(Base):
    def test_labelled_by_and_caret_on_entry(self):
        labels = [FakeNode(f'Label {i}', 'label') for i in range(5)]
        empty_label = FakeNode('', 'label')
        other_target = FakeNode('Ignored', 'label')
        acc = FakeNode(
            'Email', 'entry',
            text=FakeText('hello', caret=2),
            relations=[
                FakeRelation(FakeAtspi.RelationType.LABEL_FOR, [other_target]),
                FakeRelation(FakeAtspi.RelationType.LABELLED_BY, [empty_label, labels[0], labels[1]]),
                FakeRelation(FakeAtspi.RelationType.LABELLED_BY, [labels[2], labels[3], labels[4]]),
            ],
        )
        frame = FakeNode('Document', 'frame', acc, empty_label, *labels)
        desktop = FakeNode('', 'desktop', FakeNode('Chromium', 'application', frame))
        with patch.object(a11y, '_atspi', return_value=FakeAtspi(desktop)), patch.object(host, 'windows', return_value=[]):
            row = a11y.find(role='entry')['nodes'][0]
        self.assertEqual(row['labelled_by'], ['Label 0', 'Label 1', 'Label 2'])
        self.assertEqual(row['caret'], 2)
        self.assertEqual(row['text'], 'hello')

    def test_caret_zero_on_empty_text_and_omitted_when_negative(self):
        empty_with_caret = FakeNode('Search', 'entry', text=FakeText('', caret=0))
        row = a11y._node(empty_with_caret, '0.0.0', FakeAtspi)
        self.assertEqual(row['caret'], 0)
        self.assertNotIn('text', row)
        self.assertNotIn('labelled_by', row)

        no_caret = FakeNode('Static', 'label', text=FakeText('hi', caret=-1))
        row2 = a11y._node(no_caret, '0.0.1', FakeAtspi)
        self.assertNotIn('caret', row2)
        self.assertEqual(row2['text'], 'hi')

        no_text = FakeNode('OK', 'button')
        row3 = a11y._node(no_text, '0.0.2', FakeAtspi)
        self.assertNotIn('caret', row3)
        self.assertNotIn('labelled_by', row3)
