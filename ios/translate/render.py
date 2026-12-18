#!/usr/bin/env python3
"""Draws English over dumped textures and writes them as texture overrides (PS2_TEX_OVERRIDES).

    render.py <texdump dir> <boxes.json> <spec.json> <out dir> [--scale 4]

spec.json: {"<texture key>": [entry, ...], ...}. An entry says where the Japanese is and what goes there:
  "box": n | "boxes": [n, ...]   boxes of boxes.json; several boxes are one line cut into pieces (a banner wrapped onto two rows of the
                                 texture): the English is laid out along their pieces end to end
  "rect": [x0, y0, x1, y1]       a rectangle of the texture instead
  "region": [...], "pick": p     the text inside the region: "bright", "dark" or a colour "#rrggbb" (tolerance "tol", default 90)
  "cols": N | "rows": N          the rectangle is N words side by side / N lines: cut at its N-1 widest gaps; "en" is then a list
  "en": text                     the English ("" erases only); "\\n" makes several lines in one rectangle
  "font": bold|italic|narrow|black|serif   (default bold), "align": left|center|right (default center)
  "fill", "outline", "shadow": "#rrggbb" or "none"   (default: measured from the Japanese: the inside of its strokes and their edge)
  "erase": clear|bg|ring|median|tile[:N]|#rrggbb[aa]|none   clear = transparent, bg = the texture's background colour, ring = each row filled
                                 from the colours just left and right of the rectangle, median = the colour around it (default: clear on
                                 see-through textures, bg on the others), tile:N[,M] = text on a pattern that repeats every N pixels across (default 6) and M down (default N, 0: no),
                                 from:<key> = the same pixels of a texture earlier in the spec as its erasing left them (a button of the
                                 same frame); "pad" grows it; "erase_region": true erases the whole region, "erase_rect": [...] or [[...], ...] other ones
  "size": px                     the letters' height in texture pixels (default: fitted)
  "ink": n                       tile erase: the least brightness of a stroke (default 60; higher on a background with grey highlights)
Writes <out>/<key>.png at --scale times the texture's size and <out>/textures_index.tsv listing them.
"""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONTS = {
    'bold': '/System/Library/Fonts/Supplemental/Arial Bold.ttf',
    'italic': '/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf',
    'narrow': '/System/Library/Fonts/Supplemental/Arial Narrow Bold.ttf',
    'narrowitalic': '/System/Library/Fonts/Supplemental/Arial Narrow Bold Italic.ttf',
    'black': '/System/Library/Fonts/Supplemental/Arial Black.ttf',
    'serif': '/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf',
}


def hexcol(s):
    s = s.lstrip('#')
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))


def lum(c):
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def mask_of(a, mode, bg):
    if mode == 'alpha':
        return a[..., 3] > 40
    return np.abs(a[..., :3].astype(int) - np.array(bg)).sum(-1) > 110


def gaps_split(m, n, axis):
    """Cut positions (n-1 of them) at the widest empty runs of the mask's profile along axis (1 = columns)."""
    prof = m.any(axis=0 if axis == 1 else 1)
    runs, start = [], None
    for i, on in enumerate(prof):
        if not on and start is None:
            start = i
        if on and start is not None:
            if start > 0:
                runs.append((i - start, (start + i) // 2))
            start = None
    runs.sort(reverse=True)
    return sorted(c for _, c in runs[:n - 1])


def measure_style(a, m, rect):
    """(fill, edge) colours of the glyphs in rect: the inside of the strokes and their rim."""
    x0, y0, x1, y1 = rect
    sub, sm = a[y0:y1, x0:x1, :3].astype(int), m[y0:y1, x0:x1]
    if sm.sum() < 4:
        return (255, 255, 255), None
    er = sm.copy()
    for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
        er &= np.roll(np.roll(sm, dy, 0), dx, 1)
    core = sub[er] if er.sum() >= 4 else sub[sm]
    rim = sub[sm & ~er]
    fill = tuple(int(v) for v in np.median(core, axis=0))
    edge = tuple(int(v) for v in np.median(rim, axis=0)) if len(rim) else None
    if edge is not None and abs(lum(edge) - lum(fill)) < 60:
        edge = None
    return fill, edge


def fit_font(path, text, box_w, box_h, size=None):
    """(font, x-squeeze) so that text fits box_w x box_h; letters are squeezed sideways rather than made tiny."""
    target = size or box_h * 0.86
    f = ImageFont.truetype(path, max(4, int(target)))
    l, t, r, b = f.getbbox(text)
    w, h = r - l, b - t
    s = min(1.0, box_h / max(1, h))
    f = ImageFont.truetype(path, max(4, int(target * s)))
    l, t, r, b = f.getbbox(text)
    w = r - l
    squeeze = 1.0
    if w > box_w:
        if box_w / w >= 0.62:
            squeeze = box_w / w
        else:
            shrink = box_w / (w * 0.62)
            f = ImageFont.truetype(path, max(4, int(target * s * shrink)))
            l, t, r, b = f.getbbox(text)
            squeeze = min(1.0, box_w / max(1, r - l))
    return f, squeeze


def draw_line(canvas, text, box, font_path, fill, outline, shadow, align, scale, size):
    """Draws one line of text centred vertically in box (canvas pixels)."""
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    if not text or bw <= 0 or bh <= 0:
        return
    f, squeeze = fit_font(font_path, text, bw * 0.97, bh, size * scale if size else None)
    stroke = max(1, round(f.size * 0.09)) if outline else 0
    l, t, r, b = f.getbbox(text, stroke_width=stroke)
    tw, th = r - l, b - t
    pad = stroke + 4 + (int(f.size * 0.08) if shadow else 0)
    img = Image.new('RGBA', (tw + 2 * pad, th + 2 * pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if shadow:
        off = max(1, round(f.size * 0.08))
        d.text((pad - l + off, pad - t + off), text, font=f, fill=shadow + (255,), stroke_width=stroke, stroke_fill=shadow + (255,))
    d.text((pad - l, pad - t), text, font=f, fill=fill + (255,), stroke_width=stroke, stroke_fill=(outline or fill) + (255,))
    if squeeze < 0.999:
        img = img.resize((max(1, int(img.width * squeeze)), img.height), Image.LANCZOS)
    content_w = img.width - 2 * pad * squeeze
    if align == 'left':
        x = x0 - pad * squeeze
    elif align == 'right':
        x = x1 - content_w - pad * squeeze
    else:
        x = x0 + (bw - content_w) / 2 - pad * squeeze
    y = y0 + (bh - th) / 2 - pad
    canvas.alpha_composite(img, (int(round(x)), int(round(y))))


def render(dump, boxes, spec, out, scale):
    os.makedirs(out, exist_ok=True)
    index = ['# key_hex\twidth\theight\tmtime_ns\tsize_bytes\trel_path']
    cleaned = {}  # key: the texture at 1x with what tile/from erased, for a later "from:<key>"
    missing = [key for key in spec if not os.path.exists(os.path.join(dump, boxes[key]['file']))]
    if missing:  # a screen not visited yet with PS2_TEX_DUMP: those textures stay Japanese
        print(f'{len(missing)} textures not in {dump} yet (left out): {" ".join(missing)}', file=sys.stderr)
    for key, entries in spec.items():
        if key in missing:
            continue
        info = boxes[key]
        im = Image.open(os.path.join(dump, info['file'])).convert('RGBA')
        a = np.array(im)
        m = mask_of(a, info['mode'], info['background'])
        W, H = im.size
        big = np.array(im.resize((W * scale, H * scale), Image.LANCZOS))
        clean = a.copy()
        bg_exact = None
        if info['background']:
            near = np.abs(a[..., :3].astype(int) - np.array(info['background'])).sum(-1) < 40
            bg_exact = [int(v) for v in np.median(a[..., :3][near], axis=0)] if near.any() else info['background']
        lines = []  # (pieces in canvas px, text, style)
        for e in entries:
            # the rectangle(s)
            if 'boxes' in e:
                rects = [info['boxes'][n] for n in e['boxes']]
            elif 'box' in e:
                rects = [info['boxes'][e['box']]]
            elif 'region' in e:
                rx0, ry0, rx1, ry1 = e['region']
                sub = a[ry0:ry1, rx0:rx1]
                pick = e['pick']
                if pick == 'bright':
                    pm = (sub[..., :3].astype(int) @ np.array([299, 587, 114]) / 1000 > 170) & (sub[..., 3] > 40)
                elif pick == 'dark':
                    pm = (sub[..., :3].astype(int) @ np.array([299, 587, 114]) / 1000 < 70) & (sub[..., 3] > 40)
                else:
                    pm = (np.abs(sub[..., :3].astype(int) - np.array(hexcol(pick))).sum(-1) < e.get('tol', 90)) & (sub[..., 3] > 40)
                ys, xs = np.where(pm)
                if len(xs) == 0:
                    print(f'{key}: nothing picked in {e["region"]}', file=sys.stderr)
                    continue
                rects = [[rx0 + int(xs.min()), ry0 + int(ys.min()), rx0 + int(xs.max()) + 1, ry0 + int(ys.max()) + 1]]
                m = m.copy()
                m[ry0:ry1, rx0:rx1] = pm
            else:
                rects = [e['rect']]
            texts = e['en'] if isinstance(e['en'], list) else [e['en']]
            if 'cols' in e or 'rows' in e:
                x0, y0, x1, y1 = rects[0]
                n = e.get('cols', e.get('rows'))
                axis = 1 if 'cols' in e else 0
                cuts = gaps_split(m[y0:y1, x0:x1], n, axis)
                edges = [0] + cuts + [(x1 - x0) if axis == 1 else (y1 - y0)]
                rects = [[x0 + edges[i], y0, x0 + edges[i + 1], y1] if axis == 1 else [x0, y0 + edges[i], x1, y0 + edges[i + 1]] for i in range(n)]
                groups = [[r] for r in rects]
            else:
                groups = [rects]
            if len(texts) == 1 and len(groups) > 1:
                texts = texts * len(groups)
            for g, text in zip(groups, texts):
                # tighten each piece to its glyphs so the measured style and the fit follow the Japanese
                fill, edge = measure_style(a, m, g[0])
                style = {
                    'fill': hexcol(e['fill']) if 'fill' in e else fill,
                    'outline': None if e.get('outline') == 'none' else (hexcol(e['outline']) if 'outline' in e else edge),
                    'shadow': hexcol(e['shadow']) if e.get('shadow', 'none') != 'none' else None,
                    'font': FONTS[e.get('font', 'bold')],
                    'align': e.get('align', 'center'),
                    'size': e.get('size'),
                }
                pad = e.get('pad', 1)
                erase = e.get('erase', 'clear' if info['mode'] == 'alpha' else 'bg')
                erase_rects = (e['erase_rect'] if isinstance(e['erase_rect'][0], list) else [e['erase_rect']]) if 'erase_rect' in e else [e['region']] if e.get('erase_region') and 'region' in e else g
                for (x0, y0, x1, y1) in erase_rects:
                    ex0, ey0, ex1, ey1 = max(0, x0 - pad) * scale, max(0, y0 - pad) * scale, min(W, x1 + pad) * scale, min(H, y1 + pad) * scale
                    if erase == 'clear':
                        big[ey0:ey1, ex0:ex1] = 0
                    elif erase == 'bg':
                        big[ey0:ey1, ex0:ex1, :3] = bg_exact or (0, 0, 0)
                        big[ey0:ey1, ex0:ex1, 3] = 255
                    elif erase == 'median':
                        # the colour around the rectangle (a plain background the text sits on)
                        rx0, ry0, rx1, ry1 = max(0, x0 - pad - 2), max(0, y0 - pad - 2), min(W, x1 + pad + 2), min(H, y1 + pad + 2)
                        ring = np.ones((ry1 - ry0, rx1 - rx0), bool)
                        ring[2:-2, 2:-2] = False
                        around = a[ry0:ry1, rx0:rx1][ring & ~m[ry0:ry1, rx0:rx1]]
                        if len(around):
                            big[ey0:ey1, ex0:ex1] = [int(v) for v in np.median(around, axis=0)]
                    elif erase.startswith('#'):
                        big[ey0:ey1, ex0:ex1, :3] = hexcol(erase)
                        big[ey0:ey1, ex0:ex1, 3] = int(erase[7:9], 16) if len(erase) == 9 else 255  # #rrggbbaa: see-through
                    elif erase.startswith('tile'):
                        # text on a background that repeats every N texture pixels (a checkered button, its shade drifting and dithered
                        # from row to row): only the text's pixels are replaced (light grey strokes and the dark rim around them), each
                        # by the nearest clean pixel a whole number of patterns away in its row, else in its column; the cleaned
                        # texture is enlarged as a whole so the patch is as soft as the rest
                        steps = [int(v) for v in erase.split(':')[1].split(',')] if ':' in erase else [6]
                        nx, ny = steps[0], steps[1] if len(steps) > 1 else steps[0]  # the repeat across and down (0: not down)
                        sx0, sy0, sx1, sy1 = max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad)
                        ux0, ux1 = max(0, min(r[0] for r in erase_rects) - pad), min(W, max(r[2] for r in erase_rects) + pad)
                        uy0, uy1 = max(0, min(r[1] for r in erase_rects) - pad), min(H, max(r[3] for r in erase_rects) + pad)
                        rgb = a[..., :3].astype(int)
                        stroke = ((rgb.max(-1) - rgb.min(-1)) < 25) & (rgb.mean(-1) > e.get('ink', 60))  # "ink": how bright a stroke is at least
                        dark = rgb.mean(-1) < 30
                        inked, rim1 = stroke.copy(), stroke.copy()
                        for dy in range(-2, 3):
                            for dx in range(-2, 3):
                                near = np.roll(np.roll(stroke, dy, 0), dx, 1)
                                if max(abs(dy), abs(dx)) == 1:
                                    rim1 |= near
                                inked |= near if max(abs(dy), abs(dx)) == 1 else near & dark  # the rim: any colour next to a stroke, dark 2 away
                        for y in range(sy0, sy1):
                            for x in range(sx0, sx1):
                                if not inked[y, x]:
                                    continue
                                # a source clear of the text and its dark rim; where the text leaves none in reach, one clear of the
                                # strokes and the pixels touching them
                                got = None
                                for avoid in (inked, rim1, stroke):
                                    for k in range(1, 16):
                                        for xx, yy in ((x - nx * k, y), (x + nx * k, y)) + (((x, y - ny * k), (x, y + ny * k)) if ny else ()):
                                            if ux0 <= xx < ux1 and uy0 <= yy < uy1 and not avoid[yy, xx]:
                                                got = a[yy, xx]
                                                break
                                        if got is not None:
                                            break
                                    if got is not None:
                                        clean[y, x] = got
                                        break
                        big[ey0:ey1, ex0:ex1] = np.array(Image.fromarray(clean).resize((W * scale, H * scale), Image.LANCZOS))[ey0:ey1, ex0:ex1]
                    elif erase.startswith('from:'):
                        # the same rectangle of another texture of this spec, as it was cleaned before (a button of the same frame
                        # whose text runs into the frame's corner)
                        src = cleaned[erase[5:]]
                        sx0, sy0, sx1, sy1 = max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad)
                        clean[sy0:sy1, sx0:sx1] = src[sy0:sy1, sx0:sx1]
                        big[ey0:ey1, ex0:ex1] = np.array(Image.fromarray(clean).resize((W * scale, H * scale), Image.LANCZOS))[ey0:ey1, ex0:ex1]
                    elif erase == 'ring':
                        left = big[ey0:ey1, max(0, ex0 - 2)].astype(float)
                        right = big[ey0:ey1, min(W * scale - 1, ex1 + 1)].astype(float)
                        t = np.linspace(0, 1, ex1 - ex0)[None, :, None]
                        big[ey0:ey1, ex0:ex1] = (left[:, None, :] * (1 - t) + right[:, None, :] * t).astype(np.uint8)
                lines.append(([[v * scale for v in r] for r in g], text, style))
        cleaned[key] = clean
        canvas = Image.fromarray(big)
        for pieces, text, st in lines:
            if not text:
                continue
            if len(pieces) == 1:
                sub = text.split('\n')
                x0, y0, x1, y1 = pieces[0]
                hh = (y1 - y0) / len(sub)
                for i, t in enumerate(sub):
                    draw_line(canvas, t, [x0, int(y0 + i * hh), x1, int(y0 + (i + 1) * hh)], st['font'], st['fill'], st['outline'], st['shadow'],
                              st['align'], scale, st['size'])
                continue
            # a line cut into pieces: draw it along a strip as wide as the pieces together, then put each slice in its place
            hmax = max(p[3] - p[1] for p in pieces)
            total = sum(p[2] - p[0] for p in pieces)
            strip = Image.new('RGBA', (total, hmax), (0, 0, 0, 0))
            draw_line(strip, text, [0, 0, total, hmax], st['font'], st['fill'], st['outline'], st['shadow'], st['align'], scale, st['size'])
            x = 0
            for p in pieces:
                w = p[2] - p[0]
                piece = strip.crop((x, 0, x + w, hmax))
                canvas.alpha_composite(piece, (p[0], p[1] + (p[3] - p[1] - hmax) // 2))
                x += w
        canvas.save(os.path.join(out, f'{key}.png'))
        index.append(f'{key}\t{W}\t{H}\t0\t0\t{key}.png')
    open(os.path.join(out, 'textures_index.tsv'), 'w').write('\n'.join(index) + '\n')
    print(f'{len(spec) - len(missing)} textures written to {out} at {scale}x')


if __name__ == '__main__':
    args = sys.argv[1:]
    scale = 4
    if '--scale' in args:
        i = args.index('--scale')
        scale = int(args[i + 1])
        del args[i:i + 2]
    dump, boxes_json, spec_json, out = args
    render(dump, json.load(open(boxes_json)), json.load(open(spec_json, encoding='utf-8')), out, scale)
