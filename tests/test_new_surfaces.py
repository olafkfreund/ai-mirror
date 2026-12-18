from unittest.mock import patch

from test_layer_typing import PANEL, TOAST, WINDOW, layer, typed
from test_invariants import Base, FakeHelper, grant
from ai_mirror import control, host


class NewSurfaces(Base):
    def setUp(self):
        super().setUp()
        self.toast = layer(TOAST, 'toast', 3)
        self.layers = self.enterContext(patch.object(host, 'layers', return_value=[]))
        self.snapshot = self.enterContext(patch.object(host, 'layer_keyboard'))
        self.enterContext(patch.object(host, 'focused_address', return_value=WINDOW))
        self.generation = grant()['generation']
        self.helper = FakeHelper()

    def send(self, window=WINDOW, lines=('T hello',)):
        return control.run_batch(list(lines), self.generation, self.helper, window=window)

    def test_one_authoritative_snapshot_per_line(self):
        self.snapshot.return_value = [dict(self.toast, interactivity=0)]
        self.layers.reset_mock()
        self.send(lines=('T a', 'T b'))
        self.assertEqual(typed(self.helper), ['T a', 'T b'])
        self.assertEqual(self.snapshot.call_count, 2)
        self.layers.assert_not_called()

    def test_blocking(self):
        for value in (1, 2, 'missing', None):
            with self.subTest(value=value):
                self.layers.return_value = [self.toast]
                row = self.toast if value == 'missing' else dict(self.toast, interactivity=value)
                self.snapshot.return_value = None if value is None else [row]
                with self.assertRaises(control.MirrorError) as caught:
                    self.send()
                self.assertEqual(caught.exception.code, 'wrong_target')
                self.assertEqual(caught.exception.details['blocking'], [
                    dict(address=TOAST, namespace='toast', interactivity=row.get('interactivity'))])
                self.assertIn('wait --layer <namespace> --absent', str(caught.exception))
                self.assertIn('--window <its address>', str(caught.exception))
                self.assertEqual(typed(self.helper), [])

    def test_returned_toast(self):
        self.layers.return_value = [self.toast]
        self.generation = grant()['generation']
        self.snapshot.return_value = []
        self.send()
        self.assertIn('toast', control.read_state()['baseline_departed'])
        self.snapshot.return_value = [dict(self.toast, interactivity=0)]
        self.send()
        self.assertEqual(typed(self.helper), ['T hello'] * 2)

    def test_layer_rival(self):
        panel = dict(layer(PANEL, 'menu', 2), interactivity=1)
        self.snapshot.return_value = [panel, dict(self.toast, interactivity=0)]
        self.send(PANEL)
        self.snapshot.return_value[1]['interactivity'] = 1
        with self.assertRaises(control.MirrorError) as caught:
            self.send(PANEL)
        self.assertEqual(caught.exception.details['blocking'], [
            dict(address=TOAST, namespace='toast', interactivity=1)])
        self.assertIn('wait --layer <namespace> --absent', str(caught.exception))
        self.assertIn('--window <its address>', str(caught.exception))
        self.assertEqual(typed(self.helper), ['T hello'])

    def test_layer_target_missing_from_snapshot(self):
        self.layers.return_value = [layer(PANEL, 'menu', 2)]
        self.snapshot.return_value = []
        with self.assertRaises(control.MirrorError) as caught:
            self.send(PANEL)
        self.assertEqual(caught.exception.code, 'wrong_target')
        self.assertEqual(typed(self.helper), [])
