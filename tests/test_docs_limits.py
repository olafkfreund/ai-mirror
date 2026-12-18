"""The docs say what asks before a risky action and, as plainly, what the check does not cover (#144)."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


def section(text, heading):
    """The text under one `##`/`###` heading, with line wraps folded so a phrase can be searched."""
    found = re.search(rf'^#+ {re.escape(heading)}\n(.*?)(?=^#{{1,3}} |\Z)', text, re.M | re.S)
    assert found, f'no section named {heading!r}'
    return ' '.join(found.group(1).split())


class DocsLimits(unittest.TestCase):
    def setUp(self):
        self.usage = (ROOT / 'docs' / 'usage.md').read_text()
        self.readme = (ROOT / 'README.md').read_text()

    def test_usage_says_what_asks_and_what_a_no_returns(self):
        asks = section(self.usage, 'Asking before a risky action')
        for phrase in ('`a11y_act`', '`input`', '`declined`', '30 seconds', 'password field', 'line break',
                       'Ctrl+Enter', 'the grant is kept', '`ask`, `ask-confirmed`', 'never the name'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, asks)

    def test_usage_lists_what_is_not_covered(self):
        limits = section(self.usage, 'What the check does not cover')
        for phrase in ('heuristic', 'pixel', 'custom control', 'silent to AT-SPI', 'Chromium page',
                       'unattended session', 'cannot be read', 'layer surface', 'not in the word tables'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, limits)
        self.assertNotRegex(limits.lower(), r'\b(guarantee[sd]?|safe to|makes .* safe|protects you)\b')

    def test_usage_says_what_each_password_fields_value_means(self):
        row = section(self.usage, 'Password fields in captures')
        for phrase in ('`hidden`', '`none`', '`not_checked`', 'exposes no accessibility tree', 'layer surface',
                       'not proof'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, row)

    def test_troubleshooting_explains_the_doctor_ask_field(self):
        trouble = section(self.usage, 'Troubleshooting')
        for phrase in ('`ask`', '`supported`', '`unsupported`', '`unknown`', '`ask_reason`'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, trouble)

    def test_readme_safety_section_names_the_question_and_its_limit(self):
        safety = section(self.readme, 'Safety, plainly')
        for phrase in ('asks you before', '`declined`', 'heuristic', 'docs/usage.md#what-the-check-does-not-cover'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, safety)

    def test_notice_carries_the_freefall_copyright_line(self):
        notice = (ROOT / 'NOTICE').read_text()
        self.assertIn('Copyright (c) 2026 Freefall contributors', notice)
        self.assertIn('MIT License', notice)


if __name__ == '__main__':
    unittest.main()
