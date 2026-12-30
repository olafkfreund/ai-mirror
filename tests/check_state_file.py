"""The packaged StateFile.qml in an offscreen Quickshell: no change of a state file stays unseen (#189)."""
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

SHELL = '''
import QtQuick
import Quickshell
import Quickshell.Io
ShellRoot {
  StateFile {
    id: file
    property int loads: 0
    path: Quickshell.env("STATE")
OVERRIDES
    onLoaded: {
      loads += 1
      console.log("SAW load " + loads + ".")
      STEPS
    }
    onFresh: body => console.log("SAW fresh " + body + ".")
    onLoadFailed: console.log("SAW failed.")
  }
  FileView { id: writer; path: Quickshell.env("STATE"); preload: false; blockWrites: true; atomicWrites: true }
  IpcHandler {
    target: "test"
    function changed(): void { file.fileChanged() }
  }
}
'''

# One notification after the first load. B is written while its read of A completes, and nobody is told: only the
# second read can deliver it.
MISSED = {'OVERRIDES': 'watchChanges: false',
          'STEPS': 'if (loads === 1) Qt.callLater(fileChanged); if (loads === 2) writer.setText("B")'}
PACKAGED = {'OVERRIDES': '', 'STEPS': ''}


class Shell:
    def __init__(self, component, variant):
        self.dir = Path(tempfile.mkdtemp())
        self.state = self.dir / 'state.json'
        shutil.copy(component, self.dir / 'StateFile.qml')
        text = SHELL
        for name, value in variant.items():
            text = text.replace(name, value)
        (self.dir / 'shell.qml').write_text(text)
        self.write('A')
        self.env = {'PATH': os.environ['PATH'], 'HOME': str(self.dir), 'XDG_RUNTIME_DIR': str(self.dir),
                    'QT_QPA_PLATFORM': 'offscreen', 'STATE': str(self.state)}
        self.process = subprocess.Popen(['quickshell', '-p', str(self.dir / 'shell.qml')], env=self.env, text=True,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.seen, self.log = queue.Queue(), []
        threading.Thread(target=self._read, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.process.kill()
        self.process.wait()
        shutil.rmtree(self.dir, ignore_errors=True)

    def _read(self):
        for line in self.process.stdout:
            self.log.append(line)
            if 'SAW ' in line:
                self.seen.put(line.split('SAW ')[1].split('.')[0])

    def write(self, text):
        new = self.dir / 'new'
        new.write_text(text)
        new.replace(self.state)

    def changed(self):
        subprocess.run(['quickshell', 'ipc', '--pid', str(self.process.pid), 'call', 'test', 'changed'],
                       env=self.env, check=True, timeout=20)

    def next(self, timeout=20):
        try:
            return self.seen.get(timeout=timeout)
        except queue.Empty:
            return None

    def expect(self, *wanted):
        got = [self.next() for _ in wanted]
        assert got == list(wanted), f'expected {wanted}, got {got}\n{"".join(self.log[-20:])}'


def missed_notification(component):
    with Shell(component, MISSED) as shell:
        seen = [shell.next(60)] + [shell.next() for _ in range(4)]
        assert sorted(map(str, seen)) == ['fresh A', 'fresh B', 'load 1', 'load 2', 'load 3'], (seen, shell.log)
        shell.changed()
        shell.expect('load 4', 'load 5')  # the same text twice: nothing is handed over
        shell.state.unlink()
        shell.changed()
        shell.expect('failed', 'failed')
        shell.write('B')
        shell.changed()
        seen = [shell.next() for _ in range(3)]
        assert sorted(map(str, seen)) == ['fresh B', 'load 6', 'load 7'], (seen, shell.log)


def quick_pairs(component, pairs=300):
    with Shell(component, PACKAGED) as shell:
        assert shell.next(60), shell.log
        for n in range(pairs):
            shell.write(f'x{n}')
            shell.write(f'y{n}')
            deadline = time.monotonic() + 20
            while shell.next(max(0.01, deadline - time.monotonic())) != f'fresh y{n}':
                assert time.monotonic() < deadline, f'pair {n} stayed on the old text'


if __name__ == '__main__':
    missed_notification(sys.argv[1])
    print('a missed notification: ok')
    quick_pairs(sys.argv[1])
    print('300 quick pairs: ok')
