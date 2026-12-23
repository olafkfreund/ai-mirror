"""GTK4 reports positions that lose the padding of every parent (#176)."""
import unittest
from types import SimpleNamespace

from test_invariants import Base

from ai_mirror import a11y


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
        ):
            with self.subTest(name=name, version=version):
                self.assertEqual(a11y.toolkit(root(name, version)), expected)


if __name__ == '__main__':
    unittest.main()
