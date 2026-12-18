#!/usr/bin/env python3
"""Checks a batch of story/rival scene translations against what the game can show.

    check_manga_batch.py <batch.json> <out.json>

batch.json: [{"id", "scene", "jp"}], out.json: {"<id>": "<English>"}. Prints every problem (missing ids, markers that differ from the
Japanese, characters the font lacks, boxes longer than three lines) and exits 1 if there is any.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import manga  # noqa: E402


def problems(jp, en):
    out = []
    want = re.findall(r'<W>|<CAR>|<\.\.\.>', jp)
    have = re.findall(r'<W>|<CAR>|<\.\.\.>', en)
    if want != have:
        out.append(f'markers {have} should be {want}')
    try:
        text = manga.clean_en(en)
    except ValueError as why:
        return out + [str(why)]
    plain = re.sub(r'<W>|<CAR>|<\.\.\.>', '', text)
    if len(plain) > 120:
        out.append(f'{len(plain)} characters (at most 120)')
    # the game starts a new line after a pause: each pause group is wrapped by itself (a cell spare for each piece in it)
    lines = 0
    groups = re.split(r'<W>', text)
    for group in groups:
        pieces = len(re.findall(r'<CAR>|<\.\.\.>', group)) * 2 + 1
        g = group.replace('<CAR>', manga.CAR_SPACE).replace('<...>', '..')
        for part in g.split('\n'):
            if part.strip():
                try:
                    lines += len(manga.wrap_lines(part.strip(), manga.LINE_CELLS - (pieces - 1)))
                except manga.TooLong as why:
                    out.append(str(why))
    allowed = max(manga.MAX_LINES, len(groups))
    if lines > allowed:
        out.append(f'{lines} lines (at most {allowed}; each pause starts a new line)')
    if not plain.strip():
        out.append('empty')
    return out


def main():
    batch = json.load(open(sys.argv[1], encoding='utf-8'))
    out = json.load(open(sys.argv[2], encoding='utf-8'))
    bad = 0
    for item in batch:
        key = str(item['id'])
        if key not in out:
            print(f'{key}: missing')
            bad += 1
            continue
        for p in problems(item['jp'], out[key]):
            print(f'{key}: {p}  | {out[key]!r}')
            bad += 1
    extra = set(out) - {str(i['id']) for i in batch}
    for key in sorted(extra):
        print(f'{key}: not in the batch')
        bad += 1
    print(f'{len(batch)} items, {bad} problems')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
