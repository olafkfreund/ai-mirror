"""AGENTS.md reaches every agent, and what it tells them to call exists (#185)."""
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import ai_mirror
from ai_mirror import cli, mcp
from ai_mirror.input import needs_window

ROOT = Path(__file__).resolve().parents[1]
USING = re.search(r'^## Using it$(.+?)^## ', (ROOT / 'AGENTS.md').read_text(), re.M | re.S).group(1)


def block(language):
    return re.search(rf'^```{language}$(.+?)^```$', USING, re.M | re.S).group(1).strip().splitlines()


class Guide(unittest.TestCase):
    def test_the_installed_copy_wins_then_the_checkout_then_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(ai_mirror.guide(root))
            checkout = Path(root, 'AGENTS.md')
            checkout.touch()
            self.assertEqual(ai_mirror.guide(root), str(checkout))
            installed = Path(root, 'share/doc/ai-mirror/AGENTS.md')
            installed.parent.mkdir(parents=True)
            installed.touch()
            self.assertEqual(ai_mirror.guide(root), str(installed))
        self.assertEqual(ai_mirror.guide(), str(ROOT / 'AGENTS.md'))

    def test_help_and_instructions_name_it_only_when_it_exists(self):
        for path in ('/x/AGENTS.md', None):
            with self.subTest(path=path), mock.patch.object(cli, 'guide', return_value=path), \
                    mock.patch.object(mcp, 'guide', return_value=path):
                self.assertEqual('/x/AGENTS.md' in cli.build_parser().format_help(), bool(path))
                instructions = mcp.Protocol().instructions
                self.assertEqual('/x/AGENTS.md' in instructions, bool(path))
                self.assertNotIn('None', instructions)

    def test_links_work(self):
        for link in re.findall(r'\]\((?!https:)([^)\s]+)\)', (ROOT / 'AGENTS.md').read_text()):
            with self.subTest(link=link):
                name, _, heading = link.partition('#')
                self.assertIn(name, ('', 'docs/usage.md'), 'the package holds only these two files')
                text = re.sub(r'^```.*?^```', '', (ROOT / (name or 'AGENTS.md')).read_text(), flags=re.M | re.S)
                anchors = [re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
                           for title in re.findall(r'^#+ (.+?)\s*$', text, re.M)]
                self.assertIn(heading, ['', *anchors])

    def names_its_window(self, actions, window):
        self.assertTrue(window or not needs_window(actions or []), 'refused: typing must name its window')

    def test_every_example_call_is_valid(self):
        for line in block('text'):
            name, arguments = line.split(' ', 1)
            with self.subTest(line=line):
                arguments = json.loads(arguments)
                mcp.validate(name, arguments)
                self.names_its_window(arguments.get('actions'), arguments.get('window'))

    def test_every_shell_example_parses(self):
        for line in block('sh'):
            with self.subTest(line=line):
                args = cli.build_parser().parse_args(shlex.split(line)[1:])
                if args.op == 'input':
                    self.names_its_window(args.actions, args.window)

    def test_every_tool_in_the_table_exists(self):
        table = USING.split('### Which tool')[1].split('### ')[0]
        cells = ' '.join(row.split('|')[2] for row in table.splitlines() if row.startswith('| '))
        opt_in = table.split('Prefer ')[1]
        named = set(re.findall(r'`([a-z0-9_]+)`', cells + opt_in))
        named -= {'region', 'marks', 'node', 'frame', 'reason', 'limit', 'handoff'}
        env = {**os.environ, 'AI_MIRROR_SPEECH': '1', 'AI_MIRROR_AUDIO': '1', 'AI_MIRROR_MICROPHONE': '1',
               'PYTHONPATH': str(ROOT / 'src')}
        everything = subprocess.run([sys.executable, '-c', 'from ai_mirror import mcp; print(*mcp.SPECS)'],
                                    env=env, capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(named - set(everything), set())
        self.assertEqual(set(everything) - named, {'status'})


if __name__ == '__main__':
    unittest.main()
