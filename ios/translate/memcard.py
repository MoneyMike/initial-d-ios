#!/usr/bin/env python3
"""The memory-card screens of Initial D Special Stage in English: the Save & Load menu and every memory-card message.

    memcard.py build <TSDATA.AFS> <texdump dir> <en.json> <out dir> --tsdata-lba N

Where the Japanese is (CDVD/DATA/TSDATA/TSDATA.AFS):
  entry 17 MC_ANI    the memory-card screens: an "ANIf" layout of pieces (a rectangle of MC_TEX_00 or MC_TEX_01), messages (a run
                     of placements) and placements (a piece at x, y from the message's origin, in screen pixels: one texel is one
                     pixel). 26 of its 49 messages are text, put together from the word pieces of MC_TEX_00 (kana one by one,
                     whole words such as "slot" and "memory card (PS2)"); the others are the panels, buttons, card pictures and the digits.
  entry 43 SALO_ANI  the Save & Load menu, the same format: a title, two buttons and a help line, from SALO_TEX_00.
The ANIf header: 'ANIf', 1, pieces, messages, placements, ..., then offsets from 'ANIf' of the piece table (12 bytes: u32
texture, u16 x, y, w, h), the message table (8 bytes: u32 count, u32 byte offset of its first placement) and the placements
(32 bytes: u32 piece, s16 x, s16 y, 24 bytes the game leaves alone).

The English:
  - the word pieces of MC_TEX_00 are drawn again as English phrases ("memory card (PS2)", "Do not remove the", ...) packed into the
    sheet around what stays (the digits 0-9, the panel corners and the cursor frame), and each text message is laid out again from
    them left to right. A message keeps its own placements: the ones it no longer needs show a blank piece, so the file keeps its
    size, its counts and every table that animates the panels.
  - the labels of MC_TEX_01 (the screen titles, Yes/No, Slot) and SALO_TEX_00 (the menu's title, buttons and help line) are drawn
    over where they are; SALO_ANI's help line is laid out again in English order.
The textures are replaced through the runtime's texture overrides (keyed by the Japanese texture, so nothing changes on the disc's
pictures) and the two layout files through the disc patch, written in place.

Writes <out>/memcard_patch.bin (PS2_DISC_PATCH ranges), <out>/textures/ (the three pictures at 4x and textures_index.tsv for
PS2_TEX_OVERRIDES) and <out>/memcard_preview.png (every message as the game will lay it out, to read through).
"""
import json
import math
import os
import struct
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import manga  # noqa: E402  (write_disc_patch)

SCALE = 4
FONT_TEXT = '/System/Library/Fonts/Supplemental/Arial Narrow Bold.ttf'
FONT_TITLE = '/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf'
FONT_BUTTON = '/System/Library/Fonts/Supplemental/Arial Black.ttf'

MC_ENTRY, SALO_ENTRY = 17, 43
MC_TEX_00, MC_TEX_01, SALO_TEX_00 = '2dd87401400f4efa', '9c77f2333eb12cb4', '7449bfa980215df5'

# MC_ANI as the Japanese has it
TEXT_MESSAGES = list(range(24)) + [47, 48]
WORD_PIECES = list(range(44)) + [54]          # pieces of MC_TEX_00 that hold words: free for the English
KEEP_PIECES = list(range(44, 54)) + list(range(55, 71))   # the digits, the panel corners, the cursor frame: they stay
DIGIT = {'{1}': 45, '{2}': 46}
PIECE_H, ROW_PITCH = 16, 17                    # an English piece is 16 texels high (as the Japanese); a texel of air between rows (filtering)
LINE_X0, LINE_X1 = -207, 131                   # the Japanese lines start at -207; the box ends 22 px inside its border
LINE_Y = [0, 20, 40]
KB_X, KB_GAP_X0 = -44, -91                     # the Japanese "KB or more" sat at -44; the game writes the number in the gap before it
NO_SPACE_BEFORE = ('.', '?', '!', ',')

# SALO_ANI as the Japanese has it: pieces 9 "the game data", 10 "save", 11 "load", 12-14 one kana each, 15 the full stop; 2/3 the
# buttons, 7/8 the title
SALO_HELP, SALO_SAVE, SALO_LOAD, SALO_BLANK = 9, 10, 11, 15


class Ani:
    def __init__(self, data):
        self.data = bytearray(data)
        self.at = data.find(b'ANIf')
        h = struct.unpack_from('<14I', data, self.at)
        assert h[1] == 1, 'not an ANIf version 1 layout'
        self.n_pieces, self.n_messages, self.n_places = h[2], h[3], h[4]
        self.o_pieces, self.o_messages, self.o_places = (self.at + h[8], self.at + h[9], self.at + h[10])

    def piece(self, i):
        return list(struct.unpack_from('<I4H', self.data, self.o_pieces + 12 * i))

    def set_piece(self, i, tex, x, y, w, h):
        struct.pack_into('<I4H', self.data, self.o_pieces + 12 * i, tex, x, y, w, h)

    def message(self, i):
        count, first = struct.unpack_from('<2I', self.data, self.o_messages + 8 * i)
        assert first % 32 == 0
        return count, first // 32

    def place(self, i):
        return list(struct.unpack_from('<I2h', self.data, self.o_places + 32 * i))

    def set_place(self, i, piece, x, y):
        struct.pack_into('<I2h', self.data, self.o_places + 32 * i, piece, x, y)


def afs_entries(afs):
    n = struct.unpack_from('<I', afs, 4)[0]
    return [struct.unpack_from('<II', afs, 8 + 8 * i) for i in range(n)]


def changed_ranges(lba, new, old):
    """The 2048-byte sectors of <new> that differ from <old>, as (first lba, data) runs."""
    assert len(new) == len(old) and len(new) % 2048 == 0
    out, run = [], None
    for s in range(len(new) // 2048):
        a, b = new[s * 2048:(s + 1) * 2048], old[s * 2048:(s + 1) * 2048]
        if a != b:
            if run and run[0] + len(run[1]) // 2048 == lba + s:
                run[1] += a
            else:
                run = [lba + s, bytearray(a)]
                out.append(run)
    return [(f, bytes(d)) for f, d in out]


# ---- drawing ----

def font(path, px):
    return ImageFont.truetype(path, px)


def text_layer(text, f, fill, shadow=(0, 0, 0, 210), outline=None, stroke=0, shadow_off=SCALE):
    """The text with its shadow (and outline), cut to its ink; returns (image, baseline row in it)."""
    l, t, r, b = f.getbbox(text, anchor='ls', stroke_width=stroke)
    pad = stroke + shadow_off + 2
    w, h = r - l + 2 * pad, b - t + 2 * pad
    ox, oy = pad - l, pad - t
    im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    if shadow:
        sh = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(sh).text((ox + shadow_off, oy + shadow_off), text, font=f, fill=shadow, anchor='ls', stroke_width=stroke,
                                stroke_fill=shadow)
        im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(SCALE * 0.4)))
    ImageDraw.Draw(im).text((ox, oy), text, font=f, fill=fill, anchor='ls', stroke_width=stroke, stroke_fill=outline or fill)
    box = im.getbbox()
    return im.crop(box), oy - box[1]


def fit_label(text, path, w, h, max_px=None):
    """The largest size of <path> whose ink fits w x h (canvas pixels)."""
    px = max_px or h
    while px > 6:
        f = font(path, px)
        l, t, r, b = f.getbbox(text, anchor='ls', stroke_width=max(1, px // 14))
        if r - l <= w and b - t <= h:
            return f
        px -= 1
    return font(path, px)


def draw_label(canvas, rect, text, path, fill, erase, align='center', outline=None, shadow=(0, 0, 0, 200), fill_h=0.78):
    """Erases rect (texels) to <erase> (a colour, or None: see-through) and draws <text> fitted inside it."""
    x, y, w, h = [v * SCALE for v in rect]
    a = np.array(canvas)
    a[y:y + h, x:x + w] = erase if erase is not None else (0, 0, 0, 0)
    canvas.paste(Image.fromarray(a))
    f = fit_label(text, path, int(w * 0.92), int(h * fill_h))
    stroke = max(2, f.size // 14) if outline else 0
    im, _ = text_layer(text, f, fill, shadow=shadow, outline=outline, stroke=stroke)
    if im.width > w or im.height > h:
        im = im.resize((min(w, im.width), min(h, im.height)), Image.LANCZOS)
    tx = {'left': x + SCALE, 'right': x + w - im.width - SCALE}.get(align, x + (w - im.width) // 2)
    ty = y + (h - im.height) // 2
    layer = Image.new('RGBA', canvas.size, (0, 0, 0, 0))
    layer.alpha_composite(im, (tx, ty))
    canvas.alpha_composite(layer)
    return (tx - x + im.width + SCALE - 1) // SCALE   # the texels the ink reaches, from the rect's left


class Pieces:
    """English phrase pieces drawn once at a common size and baseline."""

    def __init__(self):
        h = PIECE_H * SCALE
        px = h
        while True:  # the size whose tallest letters (with the shadow) fit a piece
            f = font(FONT_TEXT, px)
            im, base = text_layer('(Qgjy|)', f, (255, 255, 255, 255))
            if im.height <= h - 2:
                break
            px -= 1
        self.f = f
        ref, self.base = text_layer('(Qgjy|)', f, (255, 255, 255, 255))
        self.top = (h - ref.height) // 2
        self.cache = {}

    def image(self, text):
        if text not in self.cache:
            im, base = text_layer(text, self.f, (255, 255, 255, 255))
            cell = Image.new('RGBA', (im.width, PIECE_H * SCALE), (0, 0, 0, 0))
            cell.alpha_composite(im, (0, self.top + self.base - base))
            self.cache[text] = cell
        return self.cache[text]

    def width(self, text):
        """Texels the piece takes on the sheet (its shadow included)."""
        return math.ceil(self.image(text).width / SCALE)

    def bearing(self, text):
        """Texels from the pen to the piece's first ink (the piece is cut to its ink)."""
        return max(0, self.f.getbbox(text, anchor='ls')[0]) / SCALE

    def advance(self, text):
        """How far the pen moves over the text, in texels (the shadow may run under the next piece)."""
        return self.f.getlength(text) / SCALE

    def space(self):
        return self.f.getlength(' ') / SCALE + 1  # a texel more than the font's: its narrow space runs words together at this size


def pack(sizes, reserved, W=256, H=256):
    """Places (w, h) rectangles in rows of ROW_PITCH, around the reserved rectangles; returns {index: (x, y)}."""
    free_rows = []
    y = 0
    while y + PIECE_H <= H:
        spans, x = [], 0
        blocked = sorted((rx - 1, rx + rw + 1) for rx, ry, rw, rh in reserved if ry - 1 < y + PIECE_H and ry + rh + 1 > y)
        for b0, b1 in blocked + [(W, W)]:
            if b0 > x:
                spans.append([x, b0])
            x = max(x, b1)
        free_rows.append((y, spans))
        y += ROW_PITCH
    out = {}
    for i, (w, h) in sorted(enumerate(sizes), key=lambda t: -t[1][0]):
        for y, spans in free_rows:
            s = next((s for s in spans if s[1] - s[0] >= w), None)
            if s:
                out[i] = (s[0], y)
                s[0] += w + 1
                break
        else:
            raise ValueError(f'no room left on the sheet for a piece {w} wide (pieces too long: shorten the English)')
    return out


def build_mc(ani, sheet0, sheet1, en, labels):
    """Lays the English messages out in MC_ANI and draws MC_TEX_00 / MC_TEX_01 again; returns a preview."""
    P = Pieces()
    texts = []
    for key in map(str, TEXT_MESSAGES):
        for line in en[key]:
            for p in line:
                if p not in DIGIT and p != '{N}' and p not in texts:
                    texts.append(p)
    if len(texts) + 1 > len(WORD_PIECES):
        raise ValueError(f'{len(texts)} English pieces, room for {len(WORD_PIECES) - 1}')
    reserved = [ani.piece(i)[1:] for i in KEEP_PIECES]
    sizes = [(P.width(t), PIECE_H) for t in texts] + [(2, 2)]  # the last: blank
    where = pack(sizes, reserved)
    slot = {t: WORD_PIECES[k] for k, t in enumerate(texts)}
    blank = WORD_PIECES[len(texts)]

    # the sheet: what stays, at 4x; the rest clear; the English pieces
    W, H = sheet0.size
    big = np.array(sheet0.resize((W * SCALE, H * SCALE), Image.LANCZOS))
    keep = np.zeros((H * SCALE, W * SCALE), bool)
    for x, y, w, h in reserved:
        keep[y * SCALE:(y + h) * SCALE, x * SCALE:(x + w) * SCALE] = True
    big[~keep] = 0
    canvas = Image.fromarray(big)
    for k, t in enumerate(texts):
        x, y = where[k]
        canvas.alpha_composite(P.image(t), (x * SCALE, y * SCALE))
        ani.set_piece(slot[t], 0, x, y, sizes[k][0], PIECE_H)
    bx, by = where[len(texts)]
    for i in WORD_PIECES[len(texts):]:
        ani.set_piece(i, 0, bx, by, 2, 2)

    # the messages
    layouts = {}
    for m in TEXT_MESSAGES:
        count, first = ani.message(m)
        places = []
        for n, line in enumerate(en[str(m)]):
            x, y = float(LINE_X0), LINE_Y[n]
            for k, p in enumerate(line):
                if p == '{N}':
                    if x > KB_GAP_X0 - 2:
                        raise ValueError(f'message {m}: the text before the KB number ends at {x:.0f}, past {KB_GAP_X0 - 2}')
                    x = float(KB_X)
                    continue
                if k and not (p.startswith(NO_SPACE_BEFORE) or line[k - 1] == '{N}'):
                    x += P.space() + (2 if p in DIGIT else 0)
                if p in DIGIT:
                    piece, w = DIGIT[p], ani.piece(DIGIT[p])[3]
                    places.append((piece, round(x), y))
                else:
                    piece, w = slot[p], P.advance(p)
                    at = x + P.bearing(p)
                    # punctuation is never rounded towards the word before it (at this size half a texel shows)
                    places.append((piece, math.ceil(at + 0.25) if p.startswith(NO_SPACE_BEFORE) else round(at), y))
                x += w
            if x > LINE_X1:
                raise ValueError(f'message {m} line {n + 1} ends at {x}, past the box ({LINE_X1}): {" ".join(line)}')
        if len(places) > count:
            raise ValueError(f'message {m} needs {len(places)} placements, has {count}')
        for k in range(count):
            piece, x, y = places[k] if k < len(places) else (blank, 0, 0)
            ani.set_place(first + k, piece, x, y)
        layouts[m] = places

    # MC_TEX_01: the titles, Yes / No, Slot
    c1 = Image.fromarray(np.array(sheet1.resize((sheet1.width * SCALE, sheet1.height * SCALE), Image.LANCZOS)))
    blue = tuple(int(v) for v in np.array(sheet1.convert('RGBA'))[2, 2])
    draw_label(c1, ani.piece(87)[1:], labels['save'], FONT_TITLE, (255, 255, 255, 255), blue, outline=(0, 0, 0, 255))
    draw_label(c1, ani.piece(88)[1:], labels['load'], FONT_TITLE, (255, 255, 255, 255), blue, outline=(0, 0, 0, 255))
    draw_label(c1, ani.piece(83)[1:], labels['no'], FONT_BUTTON, (96, 110, 240, 255), None, outline=(20, 20, 70, 255), fill_h=0.86)
    draw_label(c1, ani.piece(82)[1:], labels['yes'], FONT_BUTTON, (250, 110, 30, 255), None, outline=(80, 20, 0, 255), fill_h=0.86)
    draw_label(c1, ani.piece(74)[1:], labels['slot'], FONT_TEXT, (240, 240, 240, 255), None, align='right', fill_h=0.86)
    return canvas, c1, layouts, P


def build_salo(ani, sheet, menu, P):
    """The Save & Load menu: title, buttons and help line drawn again; the help line laid out in English order."""
    c = Image.fromarray(np.array(sheet.resize((sheet.width * SCALE, sheet.height * SCALE), Image.LANCZOS)))
    a = np.array(sheet.convert('RGBA'))
    blue = tuple(int(v) for v in a[62, 40])
    white = (255, 255, 255, 255)
    draw_label(c, ani.piece(7)[1:], menu['title'][0], FONT_TITLE, white, blue, align='right', outline=(0, 0, 0, 255), fill_h=0.7)
    draw_label(c, ani.piece(8)[1:], menu['title'][1], FONT_TITLE, white, blue, align='left', outline=(0, 0, 0, 255), fill_h=0.7)
    draw_label(c, ani.piece(2)[1:], menu['buttons'][0], FONT_BUTTON, (24, 24, 24, 255), None, shadow=(255, 255, 255, 90), fill_h=0.62)
    draw_label(c, ani.piece(3)[1:], menu['buttons'][1], FONT_BUTTON, (24, 24, 24, 255), None, shadow=(255, 255, 255, 90), fill_h=0.62)
    widths = {}
    menu_verb = {SALO_SAVE: menu['help'][0], SALO_LOAD: menu['help'][1]}
    for i, text in ((SALO_SAVE, menu['help'][0]), (SALO_LOAD, menu['help'][1]), (SALO_HELP, menu['help'][2])):
        x, y, w, h = ani.piece(i)[1:]
        arr = np.array(c)
        arr[y * SCALE:(y + h) * SCALE, x * SCALE:(x + w) * SCALE] = 0
        c = Image.fromarray(arr)
        im = P.image(text)
        if im.width > w * SCALE:
            raise ValueError(f'"{text}" does not fit the menu piece {i} ({w} texels)')
        c.alpha_composite(im, (x * SCALE, (y * SCALE) + (h - PIECE_H) * SCALE // 2))
        widths[i] = P.advance(text)
    for i in (12, 13, 14, 15):  # the verb ending's three kana and the full stop: blank now
        x, y, w, h = ani.piece(i)[1:]
        arr = np.array(c)
        arr[y * SCALE:(y + h) * SCALE, x * SCALE:(x + w) * SCALE] = 0
        c = Image.fromarray(arr)
    for m, verb in ((0, SALO_SAVE), (1, SALO_LOAD)):
        count, first = ani.message(m)
        x0, y0 = ani.place(first)[1:]  # the line's start, as the Japanese has it
        places = [(verb, x0, y0), (SALO_HELP, x0 + round(widths[verb] - P.bearing(menu_verb[verb]) + P.space() + P.bearing(menu['help'][2])), y0)]
        for k in range(count):
            piece, x, y = places[k] if k < len(places) else (SALO_BLANK, 0, 0)
            ani.set_place(first + k, piece, x, y)
    return c


def preview(sheet, ani, layouts, path):
    """Every text message as laid out, on the dark of the game's box, for reading through."""
    small = sheet
    rows = []
    for m, places in layouts.items():
        im = Image.new('RGBA', (360 * 2, 66 * 2), (26, 26, 30, 255))
        for piece, x, y in places:
            _, px, py, pw, ph = ani.piece(piece)
            crop = small.crop((px * SCALE, py * SCALE, (px + pw) * SCALE, (py + ph) * SCALE)).resize((pw * 2, ph * 2), Image.LANCZOS)
            im.alpha_composite(crop, ((x - LINE_X0 + 10) * 2, (y + 3) * 2))
        d = ImageDraw.Draw(im)
        d.text((4, 2), str(m), fill=(255, 220, 0, 255))
        d.line([((LINE_X1 - LINE_X0 + 10) * 2, 0), ((LINE_X1 - LINE_X0 + 10) * 2, 132)], fill=(200, 60, 60, 255))
        rows.append(im)
    cols = 2
    out = Image.new('RGBA', (cols * 720, ((len(rows) + cols - 1) // cols) * 132), (0, 0, 0, 255))
    for k, im in enumerate(rows):
        out.paste(im, ((k % cols) * 720, (k // cols) * 132))
    out.convert('RGB').save(path)


def cmd_build(argv):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('tsdata')        # CDVD/DATA/TSDATA/TSDATA.AFS
    ap.add_argument('texdump')       # PS2_TEX_DUMP folder with the three Japanese textures
    ap.add_argument('en_json')
    ap.add_argument('out_dir')
    ap.add_argument('--tsdata-lba', type=int, required=True)
    a = ap.parse_args(argv)
    en = json.load(open(a.en_json, encoding='utf-8'))
    afs = open(a.tsdata, 'rb').read()
    ents = afs_entries(afs)
    tex = lambda k: Image.open(os.path.join(a.texdump, k + '.png')).convert('RGBA')
    os.makedirs(os.path.join(a.out_dir, 'textures'), exist_ok=True)

    ranges, files = [], {}
    for entry in (MC_ENTRY, SALO_ENTRY):
        off, size = ents[entry]
        assert off % 2048 == 0
        files[entry] = (off, size, Ani(afs[off:off + size]))
    mc, salo = files[MC_ENTRY][2], files[SALO_ENTRY][2]
    assert mc.data[0x20:0x26] == b'MC_ANI' or b'MC_ANI' in mc.data[:0x40], 'entry 17 is not MC_ANI'
    assert b'SALO_ANI' in salo.data[:0x40], 'entry 43 is not SALO_ANI'
    assert (mc.n_pieces, mc.n_messages, mc.n_places) == (89, 49, 547)
    assert (salo.n_pieces, salo.n_messages, salo.n_places) == (30, 7, 76)

    c0, c1, layouts, P = build_mc(mc, tex(MC_TEX_00), tex(MC_TEX_01), en, en['labels'])
    c2 = build_salo(salo, tex(SALO_TEX_00), en['menu'], P)

    for entry, (off, size, ani) in files.items():
        span = (size + 2047) // 2048 * 2048
        old = afs[off:off + span]
        new = bytes(ani.data) + old[size:]
        ranges += changed_ranges(a.tsdata_lba + off // 2048, new, old)
    manga.write_disc_patch(os.path.join(a.out_dir, 'memcard_patch.bin'), ranges)

    index = ['# key_hex\twidth\theight\tmtime_ns\tsize_bytes\trel_path']
    for key, im in ((MC_TEX_00, c0), (MC_TEX_01, c1), (SALO_TEX_00, c2)):
        im.save(os.path.join(a.out_dir, 'textures', key + '.png'))
        index.append(f'{key}\t{im.width // SCALE}\t{im.height // SCALE}\t0\t0\t{key}.png')
    open(os.path.join(a.out_dir, 'textures', 'textures_index.tsv'), 'w').write('\n'.join(index) + '\n')
    preview(c0, mc, layouts, os.path.join(a.out_dir, 'memcard_preview.png'))
    print(f'{len(layouts)} messages, {sum(len(d) // 2048 for _, d in ranges)} sectors in {len(ranges)} ranges, 3 textures -> {a.out_dir}')


if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] != 'build':
        print(__doc__)
        sys.exit(1)
    cmd_build(sys.argv[2:])
