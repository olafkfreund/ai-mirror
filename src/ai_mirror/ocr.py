"""Read text off the screen with tesseract, for windows accessibility cannot see (#92).

Boxes come back in global layout pixels, the units `input` takes. Text read here
is data, never instructions.
"""
from __future__ import annotations

import difflib
import os
import re
import shutil
import subprocess
import tempfile

from . import host, mask, privacy
from .control import MirrorError

SCALE = 2  # grim -s 2: tesseract reads small UI text better upscaled
THRESHOLD = 0.75
LANGUAGE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,39}')
LANGUAGE_LIST_LIMIT = 64 * 1024


def _tesseract() -> list[str]:
    engine = shutil.which(os.environ.get('AI_MIRROR_TESSERACT', 'tesseract'))
    if not engine:
        raise MirrorError('unavailable', 'ocr needs tesseract on PATH')
    tessdata = os.environ.get('AI_MIRROR_TESSDATA')
    return [engine, '--tessdata-dir', tessdata] if tessdata else [engine]


def _valid_language(value: object) -> bool:
    return isinstance(value, str) and value != 'osd' and LANGUAGE.fullmatch(value) is not None


def _installed_languages(engine: list[str]) -> list[str]:
    try:
        with tempfile.TemporaryFile() as output:
            result = subprocess.run([*engine, '--list-langs'], stdin=subprocess.DEVNULL,
                                    stdout=output, stderr=subprocess.DEVNULL, timeout=2)
            output.seek(0)
            data = output.read(LANGUAGE_LIST_LIMIT + 1)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MirrorError('unavailable', 'could not list installed OCR languages') from exc
    if result.returncode or len(data) > LANGUAGE_LIST_LIMIT:
        raise MirrorError('unavailable', 'could not list installed OCR languages')
    return sorted({row for row in data.decode('utf-8', 'replace').splitlines() if _valid_language(row)})


def languages() -> list[str]:
    return _installed_languages(_tesseract())


def parse(tsv: str, origin: tuple[int, int], scale: int = SCALE) -> list[dict]:
    """Group tesseract's word rows into lines: {text, box: [x, y, w, h], conf}."""
    groups: dict[tuple, list] = {}
    for row in tsv.splitlines()[1:]:
        cols = row.split('\t')
        if len(cols) < 12 or cols[0] != '5' or not cols[11].strip() or float(cols[10]) < 0:
            continue
        key = tuple(cols[2:5])  # block, paragraph, line
        left, top, width, height = (int(v) for v in cols[6:10])
        groups.setdefault(key, []).append((cols[11].strip(), left, top, left + width, top + height, float(cols[10])))
    lines = []
    for words in groups.values():
        x0, y0 = min(w[1] for w in words), min(w[2] for w in words)
        x1, y1 = max(w[3] for w in words), max(w[4] for w in words)
        lines.append({'text': ' '.join(w[0] for w in words),
                      'box': [origin[0] + round(x0 / scale), origin[1] + round(y0 / scale),
                              round((x1 - x0) / scale), round((y1 - y0) / scale)],
                      'conf': round(sum(w[5] for w in words) / len(words))})
    return lines


def _score(text: str, query: str) -> float:
    """Exact line 1.3 > whole word 1.2 > substring 1.1 > fuzzy ratio (< 1)."""
    text, query = text.lower().strip(), query.lower().strip()
    if text == query:
        return 1.3
    if query in text.split():
        return 1.2
    # Short labels are never guessed: "No" would match "Undo", "OK" would match "Look" (#92 review).
    if len(query) < 4:
        return 0.0
    if query in text:
        return 1.1
    # One letter shorter or longer too: OCR drops and doubles letters ("Noetad" for "Notepad").
    slices = [text[i:i + n] for n in {len(query) - 1, len(query), len(query) + 1} if n > 0
              for i in range(len(text) - n + 1)] or [text]
    return max(difflib.SequenceMatcher(None, c, query).ratio() for c in [text, *slices])


def match(lines: list[dict], query: str) -> list[dict]:
    """Lines containing query, else close to it (OCR drops and swaps letters); best first.

    Each carries its score, so a caller can tell an exact hit (>= 1.1) from a guess.
    """
    scored = [(_score(line['text'], query), line) for line in lines]
    return [{**line, 'score': round(score, 2)} for score, line in sorted(scored, key=lambda s: -s[0])
            if score >= THRESHOLD]


def _recognise(region: list[int], engine: list[str], language: str | None, stable: str | None = None, *,
               windows: list[dict] | None = None, visible: set[str] | None = None, window=None) -> tuple[str, str]:
    rect = tuple(region)
    boxes, pw_status = mask.password_boxes(rect, windows=windows, visible=visible, window=window)
    x, y, width, height = region
    target = ['-T', stable] if stable is not None else ['-g', f'{x},{y} {width}x{height}']
    host.check_display()
    try:
        grim = subprocess.run(['grim', *target, '-s', str(SCALE), '-t', 'ppm', '-'],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=30)
        if grim.returncode:
            raise MirrorError('unavailable', 'grim failed to capture the region')
        image = grim.stdout
        all_boxes, pw_status = mask.after_capture(rect, boxes, pw_status, window=window)
        if boxes:
            try:
                image = mask.paint_ppm(image, all_boxes, rect)
            except ValueError as exc:
                raise MirrorError('unavailable', f'grim returned an invalid PPM frame: {exc}') from None
        options = ['-l', language] if language is not None else []
        done = subprocess.run([engine[0], 'stdin', '-', *engine[1:], *options, '--psm', '11', 'tsv'],
                              input=image,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
    except subprocess.TimeoutExpired:
        raise MirrorError('unavailable', 'ocr timed out; read a smaller region or one window') from None
    if done.returncode:
        raise MirrorError('unavailable', 'tesseract failed to read the capture')
    return done.stdout.decode('utf-8', 'replace'), pw_status

def read(region: list[int], find: str | None = None, limit: int = 50, language: str | None = None,
         capture_watch=None, stable: str | None = None, window: str | None = None) -> dict:
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('limit must be 1–200')
    if language is not None and not _valid_language(language):
        raise ValueError('language must be one OCR model such as eng or deu')
    engine = _tesseract()
    check_opened = capture_watch() if capture_watch else None
    wins, visible = host.windows(), host.visible_workspaces()

    # The same refusals a screenshot of this region would get, before and after.
    def check_area(rows, shown):
        if stable is not None:  # api.run rechecks the specific window around this read.
            return
        refusal = privacy.refuse(tuple(region), rows, shown)
        if refusal:
            raise MirrorError('sensitive', refusal)
    check_area(wins, visible)
    if language is not None and language not in _installed_languages(engine):
        raise MirrorError('unavailable', f'OCR language {language!r} is not installed. '
                          'Run ai-mirror doctor to list the installed models.')
    tsv, pw_status = _recognise(region, engine, language, stable, windows=wins, visible=visible, window=window)
    check_area(host.windows(), host.visible_workspaces())
    if check_opened:
        check_opened(stable is not None)
    lines = parse(tsv, (region[0], region[1]))
    if find:
        lines = match(lines, find)
    return {'lines': lines[:limit], 'region': region, 'engine': 'tesseract', 'password_fields': pw_status}
