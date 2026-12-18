"""No content of a private window reaches the agent (#146, O1).

No desktop: hyprctl, grim and tesseract are stubbed.
"""
import json
import socket
import struct
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import browser, control, events, herdr, host, mcp, ocr, privacy

from test_events import ME, state
from test_invariants import Base

LONG = 'p' * 280 + ' Private Browsing'
TSV = 'header\n5\t1\t1\t1\t1\t1\t0\t0\t20\t20\t90\tSecret\n'
BANK = {'private': 'a banking or payment page', 'title': '<withheld: a banking or payment page>'}


def win(address='0xa', title='shell', cls='foot', workspace='1', at=(0, 0), size=(800, 600), **extra):
    return {'address': address, 'class': cls, 'title': title, 'at': list(at), 'size': list(size),
            'monitor': 1, 'workspace': workspace, 'stableId': '18000005', 'pid': 7, **extra}


def client(**kwargs):
    row = win(**kwargs)
    return {**row, 'workspace': {'name': row['workspace']}, 'mapped': True}


class Titles(Base):
    def windows(self, *clients):
        with patch.object(host, 'ctl', return_value=json.dumps(clients)):
            return host.windows()

    def test_a_marker_past_the_cut_is_withheld_and_still_refuses(self):
        rows = self.windows(client(title=LONG))
        self.assertEqual(rows[0]['private'], 'a private browsing window')
        self.assertEqual(rows[0]['title'], '<withheld: a private browsing window>')
        self.assertTrue(privacy.refuse((0, 0, 100, 100), rows, {'1'}))

    def test_an_ordinary_title_is_cut_as_before(self):
        row = self.windows(client(title='x' * 300))[0]
        self.assertIsNone(row['private'])
        self.assertEqual(row['title'], 'x' * 240)

    def test_of_reads_the_verdict_and_falls_back_to_the_text(self):
        # "banking" does not match its own pattern, so only the verdict can tell.
        self.assertEqual(privacy.of(win(**BANK)), BANK['private'])
        self.assertIsNone(privacy.of(win(title='Revolut', private=None)))
        self.assertEqual(privacy.of(win(title='Revolut')), BANK['private'])

    def test_every_caller_reads_the_verdict(self):
        rows = [win(**BANK)]
        self.assertTrue(privacy.refuse((0, 0, 10, 10), rows, {'1'}))
        for call in (lambda: control._window_capture('0xa'), lambda: browser._viewport({'pid': 7}),
                     lambda: herdr._window('0xa')):
            with patch.object(host, 'windows', return_value=rows), \
                    patch.object(host, 'visible_workspaces', return_value={'1'}), \
                    patch.object(host, 'monitors', return_value=[]):
                with self.assertRaises(control.MirrorError) as ctx:
                    call()
            self.assertEqual(ctx.exception.code, 'sensitive')


class Redact(Base):
    def test_a_title_of_an_unknown_window_is_withheld(self):
        self.assertEqual(events.redact('windowtitlev2', '1a,Vault, main', {}), '1a,<withheld: unknown window>')
        self.assertEqual(events.redact('windowtitlev2', '1a,notes', {'1a': 'foot'}), '1a,notes')

    def test_screencast_withholds_a_window_name_and_keeps_a_monitor(self):
        self.assertEqual(events.redact('screencastv2', '1,1,Vault, main', {}), '1,1,<withheld>')
        self.assertEqual(events.redact('screencastv2', '1,0,DP-1', {}), '1,0,DP-1')


class Capture(Base):
    """`lists` is what each successive window query returns; `during` runs while grim does."""

    def setUp(self):
        super().setUp()
        self.recorder = events.Recorder()
        self.dest = control.root() / 'x.png'
        self.captures = 0
        for target, name, value in (
                (events, 'RECORDER', self.recorder), (events, 'RUNNING', True), (events, 'CONNECTED', True),
                (events, 'seed', lambda: {}), (control, 'SERVER', ME),
                (host, 'check_display', lambda: None), (host, 'visible_workspaces', lambda: {'1'}),
                (host, 'monitors', lambda: [{'id': 1, 'name': 'DP-1'}]),
                (host, 'monitor', lambda n=None: {'x': 0, 'y': 0, 'w': 800, 'h': 600, 'name': 'DP-1'}),
                (ocr, '_tesseract', lambda: ['/fixture/tesseract'])):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def patched(self, lists, during=None):
        lists = list(lists)

        def grabbed():
            self.captures += 1
            if during:
                self.assertFalse(self.recorder.lock.locked())
                during()

        def grim(argv, **kw):
            grabbed()
            self.assertEqual(argv[-1], '-')
            png = (b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR'
                                       + struct.pack('>II', 800, 600))
            return SimpleNamespace(returncode=0, stdout=png, stderr='')

        def recognise(*args, windows, visible, window):
            grabbed()
            return TSV, 'none'

        stack = (patch.object(host, 'windows', lambda *a, **k: lists.pop(0) if len(lists) > 1 else lists[0]),
                 patch.object(control.subprocess, 'run', grim), patch.object(ocr, '_recognise', recognise))
        for patcher in stack:
            patcher.start()
            self.addCleanup(patcher.stop)

    def feed(self, *lines):
        for line in lines:
            events.feed(line, state(), self.recorder)

    def refused(self, call):
        with self.assertRaises(control.MirrorError) as ctx:
            call()
        self.assertEqual(ctx.exception.code, 'sensitive')
        self.assertEqual(self.captures, 1)
        return str(ctx.exception)

    def tool(self, name, args):
        result = mcp.call_tool(name, args)
        return result['isError'], result['content'][0]['text']

    def tool_refused(self, name, args):
        error, body = self.tool(name, args)
        self.assertTrue(error, body)
        self.assertEqual(json.loads(body)['code'], 'sensitive')
        self.assertEqual(self.captures, 1)
        self.assertEqual(list(control.root().glob('.capture-*')), [])
        return body


class Recheck(Capture):
    def test_a_window_that_turns_private_drops_a_region_or_output(self):
        for kwargs in ({}, {'region': [0, 0, 10, 10]}, {'track_layout': True}):
            with self.subTest(kwargs):
                self.captures = 0
                self.patched([[win()], [win(title='Revolut someone@example.com')]])
                message = self.refused(lambda: control.screenshot(self.dest, **kwargs))
                self.assertNotIn('example', message)
                self.assertFalse(self.dest.exists())

    def test_a_window_target_that_turns_private_is_dropped_hidden_or_not(self):
        for workspace in ('1', '9'):
            with self.subTest(workspace):
                self.captures = 0
                self.patched([[win(workspace=workspace)], [win(workspace=workspace, title='Revolut')]])
                self.refused(lambda: control.screenshot(self.dest, window='0xa'))
                self.assertFalse(self.dest.exists())

    def test_ocr_text_is_dropped(self):
        self.patched([[win()], [win(title='Revolut')]])
        self.assertNotIn('Secret', self.refused(lambda: ocr.read([0, 0, 10, 10])))

    def test_a_clean_capture_passes(self):
        self.patched([[win()]])
        self.assertTrue(Path(control.screenshot(self.dest)['path']).exists())
        self.assertEqual(ocr.read([0, 0, 10, 10])['lines'][0]['text'], 'Secret')


class During(Capture):
    """MCP: the recorder sees a window that is gone again by the recheck."""

    SCREEN = (('screenshot', {}), ('ocr', {'region': [0, 0, 10, 10]}))
    WINDOW = (('screenshot', {'window': '0xa'}),)
    CALLS = SCREEN + WINDOW

    def setUp(self):
        super().setUp()
        # These feed the recorder directly; ReaderLag below runs the real reader.
        self.enterContext(patch.object(events, 'caught_up', lambda: True))

    def each(self, check, during=None, calls=CALLS):
        for name, args in calls:
            with self.subTest(name, **args):
                self.captures = 0
                self.recorder.clear(None)
                self.patched([[win()]], during)
                check(name, args)

    def passes(self, name, args):
        error, body = self.tool(name, args)
        self.assertFalse(error, body)

    def test_a_private_window_that_opened_and_closed(self):
        def check(name, args):
            self.assertNotIn('ppp', self.tool_refused(name, args))
        self.each(check, lambda: self.feed('openwindow>>5a,1,firefox,' + LONG, 'closewindow>>5a'))

    def test_an_ordinary_window_passes(self):
        self.each(self.passes, lambda: self.feed('openwindow>>5a,1,foot,~'))

    def test_a_private_window_before_the_capture_passes(self):
        self.patched([[win()]])
        self.feed('openwindow>>5a,1,firefox,' + LONG, 'closewindow>>5a')
        self.passes('screenshot', {})

    def test_a_class_that_fills_the_stored_entry_refuses(self):
        # The entry is cut at events.CAP: the marker goes with the title, or is left as '<w'.
        for length in (400, 292):
            opened = f'openwindow>>5a,1,{"c" * length},Private Browsing'
            self.each(self.tool_refused, lambda: self.feed(opened))

    def test_a_window_whose_title_could_not_be_judged_refuses(self):
        self.each(self.tool_refused, lambda: self.feed('openwindow>>5a,1,foot'))

    def test_a_long_class_or_a_lookalike_title_alone_does_not_refuse(self):
        self.each(self.passes, lambda: self.feed(f'openwindow>>5a,1,{"c" * 400},~', 'openwindow>>5b,1,foot,<withheld: x>'))

    def test_dropped_events_refuse(self):
        self.each(self.tool_refused, lambda: self.feed(*['workspace>>1'] * (events.SIZE + 1)))

    def test_events_lost_with_the_grant_refuse(self):
        def check(name, args):
            self.feed('workspace>>1')  # recording before the capture starts
            self.tool_refused(name, args)

        def revoked():
            self.feed('openwindow>>5a,1,firefox,' + LONG)
            events.feed('workspace>>1', state(owner='off'), self.recorder)
        self.each(check, revoked)

    def test_a_lost_reader_refuses_all_but_a_window_target(self):
        with patch.object(events, 'CONNECTED', False):
            self.each(self.tool_refused, calls=self.SCREEN)
            self.each(self.passes, calls=self.WINDOW)

    def test_a_reader_that_reconnected_during_the_capture_refuses(self):
        lost = lambda: self.recorder.gap('lost')
        self.each(self.tool_refused, lost, self.SCREEN)
        self.each(self.passes, lost, self.WINDOW)


class ReaderLag(Capture):
    """MCP: an event still on its way through the real reader when the capture ends."""

    def setUp(self):
        super().setUp()
        self.layers_read, self.reading = threading.Event(), threading.Event()

        def mapped_under(namespace):
            self.reading.set()
            self.layers_read.wait(5)
        for target, name, value in ((control, '_load', lambda: state()), (events, 'mapped_under', mapped_under)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        ours, self.hyprland = socket.socketpair()
        reader = threading.Thread(target=events._session, args=(self.recorder, lambda: ours), daemon=True)
        reader.start()
        self.addCleanup(reader.join, 5)
        self.addCleanup(self.hyprland.close)
        self.addCleanup(self.layers_read.set)
        self.hyprland.sendall(b'workspace>>1\n')
        deadline = time.monotonic() + 5
        while not self.recorder.cursor() and time.monotonic() < deadline:
            time.sleep(0.005)

    def private_behind_a_slow_layer_query(self):
        self.hyprland.sendall(b'closelayer>>bar\nopenwindow>>5a,1,firefox,Private Browsing\nclosewindow>>5a\n')
        self.assertTrue(self.reading.wait(5))

    def test_the_check_waits_for_the_reader(self):
        def during():
            self.private_behind_a_slow_layer_query()
            threading.Timer(0.05, self.layers_read.set).start()
        for name, args in During.CALLS:
            with self.subTest(name, **args):
                self.captures = 0
                self.reading.clear()
                self.layers_read.clear()
                self.patched([[win()]], during)
                self.assertIn('opened during the capture', self.tool_refused(name, args))

    def test_a_reader_that_stays_behind_refuses_all_but_a_window_target(self):
        self.patched([[win()]], self.private_behind_a_slow_layer_query)
        self.assertIn('not been read', self.tool_refused('screenshot', {}))
        self.captures = 0
        self.patched([[win()]])
        self.assertFalse(self.tool('screenshot', {'window': '0xa'})[0])

    def test_half_an_event_is_not_caught_up(self):
        self.patched([[win()]], lambda: self.hyprland.sendall(b'openwindow>>5a,1,firefox,Priv'))
        self.tool_refused('screenshot', {})
        self.hyprland.sendall(b'ate Browsing\n')
        self.assertTrue(events.caught_up(5))

    def test_an_idle_reader_passes(self):
        self.patched([[win()]], lambda: self.hyprland.sendall(b'openwindow>>5a,1,foot,~\n'))
        error, body = self.tool('screenshot', {})
        self.assertFalse(error, body)


if __name__ == '__main__':
    unittest.main()
