#!/usr/bin/env python3
"""Finds the text blocks in dumped textures (PS2_TEX_DUMP) and draws them numbered, for translating box by box.

    boxes.py <texdump dir> <out dir> <index>...      (index = row of textures_index.tsv, 0 first)

Writes <out>/boxes.json ({key: {index, file, w, h, mode, background, boxes: [[x0, y0, x1, y1], ...]}}) and sheets of the
textures with their boxes numbered (<out>/sheet_N.png), several textures per sheet, enlarged so small text can be read.
"""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw


def text_mask(a):
    """(mask, mode, background): the pixels that are not background. Textures with see-through parts are judged by alpha,
    the others by distance from their most common colour."""
    alpha = a[..., 3].astype(int)
    if (alpha < 16).mean() > 0.15:
        return alpha > 40, 'alpha', None
    rgb = a[..., :3].astype(int)
    q = (rgb // 16).reshape(-1, 3)
    vals, counts = np.unique(q, axis=0, return_counts=True)
    bg = vals[counts.argmax()] * 16 + 8
    return np.abs(rgb - bg).sum(-1) > 110, 'opaque', [int(v) for v in bg]


def groups(profile, gap):
    """Runs of True in a 1-D profile, joining runs separated by at most `gap` Falses."""
    out, start, last = [], None, None
    for i, on in enumerate(profile):
        if not on:
            continue
        if start is None:
            start = i
        elif i - last - 1 > gap:
            out.append((start, last + 1))
            start = i
        last = i
    if start is not None:
        out.append((start, last + 1))
    return out


def split_lines(mask, y0, y1, min_line=9):
    """Lines stacked with no clear gap: cut the band at its thinnest rows, again and again, while both parts stay a line high."""
    counts = mask[y0:y1].sum(axis=1)
    if y1 - y0 < 2 * min_line or counts.max() == 0:
        return [(y0, y1)]
    inner = counts[min_line:len(counts) - min_line]
    if len(inner) == 0:
        return [(y0, y1)]
    cut = int(np.argmin(inner)) + min_line
    if counts[cut] > 0.12 * counts.max():
        return [(y0, y1)]
    return split_lines(mask, y0, y0 + cut, min_line) + split_lines(mask, y0 + cut, y1, min_line)


def find_boxes(mask):
    boxes = []
    bands = [part for y0, y1 in groups(mask.any(axis=1), 1) for part in split_lines(mask, y0, y1)]
    for y0, y1 in bands:
        band = mask[y0:y1]
        h = y1 - y0
        for x0, x1 in groups(band.any(axis=0), max(3, int(h * 0.6))):
            sub = band[:, x0:x1]
            ys = np.where(sub.any(axis=1))[0]
            box = [x0, y0 + int(ys[0]), x1, y0 + int(ys[-1]) + 1]
            if (box[2] - box[0]) * (box[3] - box[1]) >= 12:
                boxes.append(box)
    return boxes


def main():
    dump, out, picks = sys.argv[1], sys.argv[2], [int(v) for v in sys.argv[3:]]
    os.makedirs(out, exist_ok=True)
    rows = [l.rstrip('\n').split('\t') for l in open(os.path.join(dump, 'textures_index.tsv'), encoding='utf-8') if l.strip() and not l.startswith('#')]
    found, tiles = {}, []
    for idx in picks:
        key, w, h, _, _, rel = rows[idx][:6]
        im = Image.open(os.path.join(dump, rel)).convert('RGBA')
        a = np.array(im)
        mask, mode, bg = text_mask(a)
        boxes = find_boxes(mask)
        found[key] = {'index': idx, 'file': rel, 'w': int(w), 'h': int(h), 'mode': mode, 'background': bg, 'boxes': boxes}
        scale = max(2, min(6, 520 // max(int(w), int(h) // 2 or 1)))
        base = Image.new('RGBA', im.size, (110, 110, 110, 255))
        base.alpha_composite(im)
        big = base.convert('RGB').resize((int(w) * scale, int(h) * scale), Image.NEAREST)
        d = ImageDraw.Draw(big)
        for n, (x0, y0, x1, y1) in enumerate(boxes):
            d.rectangle([x0 * scale, y0 * scale, x1 * scale - 1, y1 * scale - 1], outline=(0, 255, 255), width=2)
            d.text((x0 * scale + 2, y0 * scale + 1), str(n), fill=(255, 255, 0), stroke_width=2, stroke_fill=(0, 0, 0))
        title = Image.new('RGB', (big.width, 18), (0, 0, 0))
        ImageDraw.Draw(title).text((4, 3), f'#{idx}  {key}  {w}x{h}  {mode}  {len(boxes)} boxes', fill=(255, 255, 255))
        tile = Image.new('RGB', (big.width, big.height + 18))
        tile.paste(title, (0, 0))
        tile.paste(big, (0, 18))
        tiles.append(tile)
    json.dump(found, open(os.path.join(out, 'boxes.json'), 'w'), indent=1)
    # sheets about 1500 px wide, filled row by row
    sheet_n, row, rows_img, width = 0, [], [], 0

    def flush_sheet():
        nonlocal sheet_n, rows_img
        if not rows_img:
            return
        W = max(r.width for r in rows_img)
        H = sum(r.height for r in rows_img)
        s = Image.new('RGB', (W, H), (30, 30, 30))
        y = 0
        for r in rows_img:
            s.paste(r, (0, y))
            y += r.height
        s.save(os.path.join(out, f'sheet_{sheet_n}.png'))
        sheet_n += 1
        rows_img = []

    def flush_row():
        nonlocal row, width
        if not row:
            return
        H = max(t.height for t in row)
        r = Image.new('RGB', (sum(t.width for t in row) + 8 * len(row), H), (30, 30, 30))
        x = 0
        for t in row:
            r.paste(t, (x, 0))
            x += t.width + 8
        rows_img.append(r)
        row, width = [], 0
        if sum(i.height for i in rows_img) > 1300:
            flush_sheet()

    for t in tiles:
        if width + t.width > 1500:
            flush_row()
        row.append(t)
        width += t.width + 8
    flush_row()
    flush_sheet()
    print(f'{len(found)} textures, {sum(len(v["boxes"]) for v in found.values())} boxes, {sheet_n} sheets in {out}')


if __name__ == '__main__':
    main()
