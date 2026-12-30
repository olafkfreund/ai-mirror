"""The ai-mirror command. Every operation prints JSON for humans, agents and the bar."""
import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from . import a11y, api, control, guide
from .control import MirrorError


def region(value):
    """x,y,width,height -- or [x, y, width, height], which is what the MCP tool takes.

    An agent that has just read the tool description has the JSON form in hand
    and used to get "invalid region value" with no hint of the other one (#35).
    """
    try:
        parts = [int(p) for p in value.strip().strip('[]').replace(' ', '').split(',')]
    except ValueError:
        raise argparse.ArgumentTypeError(
            f'region is x,y,width,height in layout pixels (or [x, y, width, height]); got {value!r}') from None
    if len(parts) != 4:
        raise argparse.ArgumentTypeError(
            f'region is x,y,width,height in layout pixels (or [x, y, width, height]); got {value!r}')
    return parts


def render_audit(result: dict) -> str:
    """One line per entry, and an empty answer that says WHICH empty it is.

    $XDG_RUNTIME_DIR does not survive a reboot, so 'nothing recorded' and
    'this machine rebooted since' are the same file state. Printing "no
    entries" for both turns "I have not looked since rebooting" into an
    all-clear, which is the failure this verb exists to avoid.
    """
    since = result.get('since')
    entries = result.get('entries') or []
    if not entries:
        where = ('nothing has been recorded'
                 if result.get('source') == 'absent'
                 else 'the log exists and holds no entries')
        out = f'{where}. This machine booted'
        out += f' at {since}\n' if since else ' at an unknown time\n'
        out += ('(the log lives under $XDG_RUNTIME_DIR and does not survive a\n'
                ' reboot, so this is not a record of everything that has ever\n'
                ' happened on this machine)\n')
        return out

    lines = []
    for e in entries:
        rest = ' '.join(f'{k}={v}' for k, v in sorted(e.items())
                        if k not in ('at', 'event') and v is not None)
        # (the trailing space keeps a long event name, ask-confirmed, apart from its fields)
        lines.append(f"{e.get('at', '?'):<26}{e.get('event', '?') + ' ':<11}{rest}".rstrip())
    tail = ''
    if result.get('total', 0) > len(entries):
        tail = f"\n({len(entries)} of {result['total']}; -n 0 for all)\n"
    if result.get('skipped'):
        tail += f"({result['skipped']} unreadable line(s) skipped)\n"
    return '\n'.join(lines) + '\n' + tail


def build_parser():
    path = guide()
    parser = argparse.ArgumentParser(prog='ai-mirror', description='Let an AI agent drive your Hyprland desktop',
                                     formatter_class=argparse.RawDescriptionHelpFormatter,  # a wrapped path cannot be read
                                     epilog=path and f'Guide for agents, install and use: {path}')
    commands = parser.add_subparsers(dest='op', required=True)
    for name in ('status', 'doctor', 'windows', 'shell_state', 'mcp'):
        commands.add_parser(name)
    p = commands.add_parser('observation', help='show or change the local observation policy')
    p.add_argument('mode', nargs='?', choices=[*control.OBSERVATION_MODES, 'resume'])
    p.add_argument('--highlight', choices=['on', 'off'], help='outline the pointer target before each action')
    p = commands.add_parser('control', help='agent: ask the human for control; arm: enable unattended requests for this session; '
                                            'off: revoke, disarm and release held keys; '
                                            'confirm/deny: answer the waiting request')
    p.add_argument('mode', choices=['agent', 'off', 'arm', 'confirm', 'deny', 'resume'])
    p.add_argument('id', nargs='?', default=argparse.SUPPRESS, help='the request id; required for confirm, optional for deny (the waiting one)')
    p.add_argument('--id', dest='id', default=argparse.SUPPRESS, help='handoff id to resume')
    p.add_argument('--via', choices=['dialog-key', 'dialog-click'], help='how the dialog was answered (audit only)')
    p.add_argument('--key', type=int, help='the key that answered, with --via dialog-key (audit only)')
    p.add_argument('--mods', type=int, help='its modifiers, with --via dialog-key (audit only)')
    p = commands.add_parser('screenshot')
    p.add_argument('--no-mask-private', dest='mask_private', action='store_false')
    p.add_argument('--marks', nargs='?', const=True, choices=['ocr'], help='label controls, optionally adding OCR lines')
    p.add_argument('--out')
    p.add_argument('--output', help="monitor name or 'all' (default: focused)")
    p.add_argument('--region', type=region)
    p.add_argument('--max-size', dest='max_size', type=int)
    p.add_argument('--window', help='address of one window to capture, even on a hidden workspace (from windows)')
    p = commands.add_parser('input')
    p.add_argument('--generation', type=int, required=True)
    # Typing must name its target (#24), so without this the CLI could only
    # click (#26). A window's address, or a layer surface's, from `windows`.
    p.add_argument('--window', help='address of the window, or surface under layers, to type into (from windows)')
    p.add_argument('--confirm', type=json.loads, help='one wait predicate as JSON, checked as a change after sending')
    p.add_argument('actions', type=json.loads, help='JSON action array; see docs/usage.md')
    p = commands.add_parser('window')
    p.add_argument('--generation', type=int, required=True)
    p.add_argument('action', choices=['focus', 'close', 'float', 'center', 'fullscreen', 'workspace', 'resize'])
    p.add_argument('address')
    p.add_argument('--workspace')
    p.add_argument('--mode', choices=['fullscreen', 'maximized'])
    p.add_argument('--w', type=int)
    p.add_argument('--h', type=int)
    p.add_argument('--enabled', action=argparse.BooleanOptionalAction)
    p.add_argument('--timeout', type=float)
    p = commands.add_parser('launch')
    p.add_argument('--generation', type=int, required=True)
    p.add_argument('--timeout', type=float)
    p.add_argument('argv', nargs=argparse.REMAINDER, help='program and arguments after --')
    p = commands.add_parser('speak', help='say a short text aloud with local TTS')
    p.add_argument('--generation', type=int, required=True)
    p.add_argument('text')
    p = commands.add_parser('clipboard')
    p.add_argument('action', choices=['read', 'write'])
    p.add_argument('--generation', type=int, help='required for write')
    p.add_argument('text', nargs='?')
    p = commands.add_parser('a11y-tree')
    p.add_argument('--app')
    p.add_argument('--depth', type=int, default=12)
    p.add_argument('--max-nodes', dest='max_nodes', type=int, default=400)
    p = commands.add_parser('a11y-find')
    p.add_argument('--name')
    p.add_argument('--role')
    p.add_argument('--app')
    p.add_argument('--limit', type=int, default=20)
    p = commands.add_parser('point', help='ring one control on screen for 4 seconds, without clicking it')
    p.add_argument('--name', required=True, help='accessible name, or text on the focused monitor')
    p.add_argument('--role')
    p.add_argument('--app')
    p = commands.add_parser('ocr', help='read text on screen, with boxes in global pixels')
    p.add_argument('--window', help='window address, from windows')
    p.add_argument('--region', type=region)
    p.add_argument('--find', help='fuzzy match')
    p.add_argument('--language', help='installed Tesseract language (default: eng)')
    p.add_argument('--limit', type=int, default=50)
    p = commands.add_parser('terminal-read', help='read a visible Herdr pane under an active CLI grant')
    p.add_argument('--window', required=True, help='window address, from windows')
    p.add_argument('--generation', type=int, required=True)
    p.add_argument('--pane', help='pane ID from the visible tab, defaults to its focused pane')
    p = commands.add_parser('a11y-act')
    p.add_argument('node')
    p.add_argument('action')
    p.add_argument('--text')
    p.add_argument('--value', type=float)
    p.add_argument('--generation', type=int, required=True)
    p.add_argument('--expect', type=json.loads)
    p.add_argument('--timeout', type=float)
    p = commands.add_parser('audit', help='what was asked, answered and stopped on this desktop')
    p.add_argument('-n', type=int, default=20, help='how many recent entries (0 for all)')
    p.add_argument('--json', action='store_true', help='the raw records instead of the reading')
    p = commands.add_parser('wait', help='confirm a prerequisite holds before acting on it')
    p.add_argument('--layer', help='a layer surface with this namespace, e.g. nixarchy-pkg-menu')
    p.add_argument('--window-class', dest='window_class')
    p.add_argument('--window-title', dest='window_title', help='substring match')
    p.add_argument('--workspace')
    p.add_argument('--monitor', help='this monitor is focused')
    p.add_argument('--layout', help='every keyboard reports this keymap')
    p.add_argument('--owner', choices=['agent', 'off', 'pending', 'handoff'], help='control owner state')
    p.add_argument('--element', type=json.loads, help='JSON object with role or name and optional app')
    p.add_argument('--text', type=json.loads, help='JSON object with query and region or window')
    p.add_argument('--settled', type=json.loads, help='JSON object with quiet_ms and region or window')
    p.add_argument('--absent', action='store_true', help='wait for it to stop holding')
    p.add_argument('--timeout', type=float)
    p = commands.add_parser('watch', help='show or cancel the running watch; only an MCP server can start one')
    p.add_argument('action', choices=['status', 'cancel'])
    p = commands.add_parser('index', help='what this host looks like: keys, plugins, gotchas')
    p.add_argument('--section', action='append',
                   help='show this section instead of the default (repeatable; also apps, measured); default is state, keys, plugins, nav, gotchas')
    p.add_argument('--find', help='search the omarchy-* command summaries')
    p.add_argument('--json', action='store_true', help='JSON instead of Markdown')
    p = commands.add_parser('preview', help='toggle, show or hide the live preview')
    p.add_argument('action', choices=['toggle', 'show', 'hide'])
    return parser


def _overlay_path() -> Path:
    runtime = os.environ.get('XDG_RUNTIME_DIR')
    if not runtime:
        raise MirrorError('unavailable', 'XDG_RUNTIME_DIR is not set')
    return Path(runtime) / 'ai-mirror' / 'overlay.json'


def _preview(action: str) -> int:
    path = _overlay_path()
    if action == 'show':
        hidden = False
    elif action == 'hide':
        hidden = True
    else:
        hidden = False
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                hidden = bool(data.get('preview_hidden', False))
        except (OSError, ValueError):
            pass
        hidden = not hidden

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            'w',
            dir=path.parent,
            prefix='.overlay.',
            suffix='.tmp',
            delete=False,
            encoding='utf-8',
        ) as tmp:
            tmp_path = Path(tmp.name)
            json.dump({'preview_hidden': hidden}, tmp)
            tmp.write('\n')
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
    print(json.dumps({'ok': True, 'preview_hidden': hidden}))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) == 4 and argv[0] == '_watchdog':
        return control.watchdog(int(argv[1]), int(argv[2]), argv[3])
    if len(argv) == 2 and argv[0] == '_mcp-unattended':
        from . import mcp

        try:
            return mcp.main(policy_path=Path(argv[1]))
        except (MirrorError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f'ai-mirror: {exc}', file=sys.stderr)
            return 1
    if len(argv) in (3, 4) and argv[0] == '_audio-ui':
        from . import audio

        try:
            print(json.dumps(audio.ui(*argv[1:])))
            return 0
        except (MirrorError, ValueError, OSError) as exc:
            print(json.dumps({'error': {'code': getattr(exc, 'code', 'unavailable'), 'message': str(exc)}}))
            return 1
    if argv[:1] == ['_ask-ui']:
        from . import ask

        answer = argparse.ArgumentParser(prog='ai-mirror _ask-ui')
        answer.add_argument('action', choices=['confirm', 'deny'])
        answer.add_argument('id')
        answer.add_argument('--via', required=True, choices=['dialog-key', 'dialog-click'])
        answer.add_argument('--key', type=int)
        answer.add_argument('--mods', type=int)
        given = answer.parse_args(argv[1:])
        try:
            print(json.dumps(ask.ui(given.action, given.id, given.via, given.key, given.mods)))
            return 0
        except (MirrorError, ValueError, OSError) as exc:
            print(json.dumps({'error': {'code': getattr(exc, 'code', 'unavailable'), 'message': str(exc)}}))
            return 1
    args = vars(build_parser().parse_args(argv))
    op = args.pop('op').replace('-', '_')
    if op == 'mcp':
        from . import mcp
        return mcp.main()
    if op == 'observation' and args.get('highlight') is not None:
        args['highlight'] = args['highlight'] == 'on'
    if op == 'launch' and args['argv'][:1] == ['--']:
        args['argv'] = args['argv'][1:]
    # The index is the one operation whose usual reader is a language model, so
    # it prints Markdown unless a program asks for JSON.
    as_markdown = op == 'index' and not args.pop('json', False)
    # `audit` is the one verb whose reader is a person deciding whether to
    # trust what an agent did, so it reads without jq unless asked. --json
    # passes the records through unchanged for anything that wants them.
    as_audit = op == 'audit' and not args.pop('json', False)
    previous = None
    if op == 'input':
        previous = signal.signal(signal.SIGUSR1, lambda *_: control.HELPER.abort())
    try:
        if op == 'preview':  # inside the try, so a failure prints the JSON error the widget shows
            return _preview(args['action'])
        # `control agent` is an agent asking, whatever the transport: the person
        # at the keyboard answers it with confirm/deny, and the dialog tells them
        # who is asking (#34). `control off`, which the Super+Shift+Escape binding
        # runs, really is the human.
        by = 'agent' if op == 'control' and args.get('mode') == 'agent' else 'human'
        result = api.run(op, {k: v for k, v in args.items() if v is not None}, by=by)
        if as_markdown:
            from . import index
            sys.stdout.write(index.render(result))
            return 0
        if as_audit:
            sys.stdout.write(render_audit(result))
            return 0
        print(json.dumps(result, ensure_ascii=False))
        return 1 if result.get('ok') is False else 0
    except (MirrorError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        error = {'code': getattr(exc, 'code', 'unavailable'), 'message': str(exc)}
        error.update(getattr(exc, 'details', None) or {})
        print(json.dumps({'error': error}))
        return 1
    except KeyboardInterrupt:
        return 130
    finally:
        try:
            control.HELPER.stop()  # a CLI batch never leaves keys held
        finally:
            if previous is not None:
                signal.signal(signal.SIGUSR1, previous)
            a11y.release_bus()


if __name__ == '__main__':
    sys.exit(main())
