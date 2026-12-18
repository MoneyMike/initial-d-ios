#!/usr/bin/env python3
"""Initial D Special Stage's tuning-part names (CDVD/DATA/BINARY/CARPARTS.AFS) in English.

Each car has a PARTS_<car>.BIN of fixed-size records; a record holds a part's name as Shift-JIS (the wheels, the STEP 1 intake and
exhaust tune, the engine oil change ...). The tuning screens draw a name one character at a time from a glyph sheet of their own, pc_font in
MODEL/TEXTURE.AFS PARTSCHG.PAC (512 x 256, 4-bit, 22 x 22 cells, 23 to a row). The game finds a character's cell with a table in the
program: 125 eight-byte strings at 0x2CCD08, one character each, reached through 125 pointers at 0x24F4C0. The routine that reads
it (0x191F90) copies exactly 125 pointers and compares the first two bytes of each, so the cell of a character is its place in the
table and there are never more than 125 cells. Characters are placed 19.5 pixels apart.

English is written like the scenes (manga.py): two letters to a cell, each pair with a code of its own. The names are capitals, and
the pairs are chosen across all the names at once so they fit in the 125 cells; a few word gaps come out a cell wide where a pair
could not be shared. The table goes in as memory patches (patches.txt, written every frame), the glyph sheet and the records as
sectors of the disc patch.

    parts.py build <BINARY dir> <MODEL dir> <en.json> <boot ELF> <out dir> --carparts-lba N --texture-lba N
        BINARY dir: CARPARTS.AFS and CARPARTS.TBL; MODEL dir: TEXTURE.AFS and TEXTURE.TBL (as on the disc).
        Writes parts_patch.bin (a disc patch: its records can follow another patch's), parts_patches.txt, parts_preview.png.
"""
import collections
import json
import os
import random
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import manga  # noqa: E402

CELLS = 125                    # the table's size (the lookup copies 125 pointers)
COLS = 23
PITCH = 19.5                   # the game puts a name's characters 19.5 pixels apart
SHEET_W, SHEET_H = 512, 256
SHEET_DATA = 0xF0              # pc_font's pixels in its PAC entry
SHEET_ROLL = 384               # the sheet's pixel p is the entry's pixel p + 384 (GS draw trace: the cells line up with this)
CLEAR = 15
TABLE_FIRST = 'アイウエオカキクケコ'
FONT = '/System/Library/Fonts/Supplemental/DIN Condensed Bold.ttf'
ALLOWED = set(" -/0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")
NAME_RE = re.compile(rb'(?:[\x81-\x9f\xe0-\xef][\x40-\xfc])+')


def afs_files(afs, tbl):
    ents = manga.afs_entries(afs)
    names = [tbl[o:tbl.index(b'\0', o)].decode() for o in (struct.unpack_from('<I', tbl, 4 * i)[0] for i in range(len(ents)))]
    return ents, names


def clean(text):
    t = re.sub(r'\s+', ' ', text.upper()).strip()
    bad = set(t) - ALLOWED
    if bad:
        raise ValueError(f'characters the part font cannot have: {sorted(bad)} in {text!r}')
    return t


# ---- choosing the cells ----------------------------------------------------------------------------------------------------------

def cuttings(t):
    """Every way to cut a name into cells: two characters; a word's last letter alone (its cell's other half is the space after it,
    the same cell as "X "); a blank cell for a space (a wider gap between words); and a half space in front of the name.
    Returns (cells, wide gaps)."""
    out = []
    for lead in ('', ' '):
        s = lead + t
        n = len(s)

        def go(i, acc, gaps):
            if len(out) > 20000:
                return
            if i == n:
                out.append((tuple(acc), gaps))
                return
            two = s[i:i + 2]
            if len(two) == 2 and two != '  ':
                go(i + 2, acc + [two], gaps)
            one = s[i]
            if one == ' ':
                go(i + 1, acc + ['  '], gaps + 1)
            elif i + 1 == n:
                go(i + 1, acc + [one + ' '], gaps)
            elif s[i + 1] == ' ':
                go(i + 2, acc + [one + ' '], gaps)
        go(0, [], 0)
    return out


def plan(texts, limit=CELLS, gap_weight=1.0, restarts=60, seed=1):
    """Cells for every name, as few wide gaps as fit in `limit` cells (a search over the cuttings; the same answer every time)."""
    V = {t: cuttings(t) for t in texts}
    rnd = random.Random(seed)
    best = None
    for _ in range(restarts):
        choice = {t: rnd.randrange(len(V[t])) for t in texts}
        for _ in range(60):
            changed = False
            for t in rnd.sample(texts, len(texts)):
                others = collections.Counter()
                for u, k in choice.items():
                    if u != t:
                        others.update(set(V[u][k][0]))
                pick, value = choice[t], None
                for k, (cells, gaps) in enumerate(V[t]):
                    v = sum(1 for c in set(cells) if not others[c]) + gaps * gap_weight + len(cells) * 0.01
                    if value is None or v < value:
                        value, pick = v, k
                if pick != choice[t]:
                    choice[t] = pick
                    changed = True
            if not changed:
                break
        cells = set()
        gaps = 0
        for t, k in choice.items():
            cells |= set(V[t][k][0])
            gaps += V[t][k][1]
        key = (gaps, len(cells))
        if len(cells) <= limit and (best is None or key < best[0]):
            best = (key, {t: list(V[t][k][0]) for t, k in choice.items()})
    if best is None:
        raise ValueError(f'the names need more than {limit} cells: shorten them or share more words')
    return best[1], best[0]


# ---- drawing ---------------------------------------------------------------------------------------------------------------------

def render_cell(cell):
    """A cell's 4-bit picture (22 x 22, CLEAR where see-through): two capitals, each centred in half of the 19.5 pixels the game moves
    on per character, white with the grey rim the sheet's colours give (index 14 white, lower ones darker and fainter)."""
    from PIL import Image, ImageDraw, ImageFont
    import numpy as np
    f = ImageFont.truetype(FONT, 21 * 4)
    big = np.zeros((22, 22), float)
    half = PITCH / 2
    for j, ch in enumerate(cell):
        if ch == ' ':
            continue
        # drawn four times as large with a 2-pixel outline, then shrunk: the letters gain half a pixel of weight, to sit beside the
        # screen's own bold words ("fitted.")
        im = Image.new('L', (240, 160), 0)
        ImageDraw.Draw(im).text((80, 120), ch, font=f, fill=255, anchor='ls', stroke_width=2, stroke_fill=255)
        im = im.resize((60, 40), Image.LANCZOS)
        box = im.getbbox()
        if not box:
            continue
        g = im.crop((box[0], 0, box[2], 40))
        # a fifth wider than the condensed face (so a pair fills its cell), at most the half cell less a pixel's gap; the narrow ones
        # (I, 1, -, /) as they are, or they turn into bars
        grow = 1.2 if g.width >= 5 else 1.0
        squeezed = g.width * grow > half - 1.2
        w = min(g.width * grow, half - 1.2)
        g = g.resize((max(1, round(w * 4)), 40), Image.LANCZOS).resize((max(1, round(w)), 40), Image.LANCZOS)
        gx = half * j + half / 2 - g.width / 2
        x0 = int(np.floor(gx))
        frac = gx - x0
        arr = np.array(g).astype(float) / 255.0
        if squeezed:  # narrowing blurs a wide letter (W, M) to grey: bring its strokes back to white
            arr = arr / max(arr.max(), 1e-6) * 1.35
        arr = np.clip(arr * 1.3, 0, 1)
        if frac > 0.05:
            sh = np.zeros((arr.shape[0], arr.shape[1] + 1))
            sh[:, :-1] += arr * (1 - frac)
            sh[:, 1:] += arr * frac
            arr = sh
        for yy in range(40):
            ty = yy - 12  # the picture's baseline (row 30) is the cell's row 18
            if 0 <= ty < 22:
                for xx in range(arr.shape[1]):
                    tx = x0 + xx
                    if 0 <= tx < 22:
                        big[ty, tx] = max(big[ty, tx], arr[yy, xx])
    big[:, 19:] = 0   # the next character's cell starts 19.5 pixels on
    out = np.full((22, 22), CLEAR, np.uint8)
    on = big >= 0.12
    out[on] = np.clip(np.round(big[on] * 14), 0, 14).astype(np.uint8)
    return out


def sheet_from_entry(entry):
    import numpy as np
    raw = np.frombuffer(entry[SHEET_DATA:SHEET_DATA + SHEET_W * SHEET_H // 2], np.uint8)
    lin = np.empty(raw.size * 2, np.uint8)
    lin[0::2] = raw & 15
    lin[1::2] = raw >> 4
    return np.roll(lin, -SHEET_ROLL).reshape(SHEET_H, SHEET_W)


def entry_with_sheet(entry, sheet):
    import numpy as np
    lin = np.roll(sheet.reshape(-1), SHEET_ROLL)
    data = (lin[0::2] | (lin[1::2] << 4)).astype(np.uint8).tobytes()
    out = bytearray(entry)
    out[SHEET_DATA:SHEET_DATA + len(data)] = data
    return bytes(out)


# ---- building --------------------------------------------------------------------------------------------------------------------

def changed_ranges(lba, new, old):
    ranges, run = [], None
    for s0 in range(0, len(new), 2048):
        if new[s0:s0 + 2048] != old[s0:s0 + 2048]:
            if run and run[1] == s0:
                run[1] = s0 + 2048
            else:
                if run:
                    ranges.append((lba + run[0] // 2048, bytes(new[run[0]:run[1]])))
                run = [s0, s0 + 2048]
    if run:
        ranges.append((lba + run[0] // 2048, bytes(new[run[0]:run[1]])))
    return ranges


def preview(path, names, cells_of, sheet, index_of):
    """How the names come out: each cell copied from the new sheet 19.5 pixels after the one before, on the screen's grey."""
    from PIL import Image
    import numpy as np
    rows = len(names)
    img = np.full((rows * 26 + 8, 330), 70, np.float32)
    for r, t in enumerate(names):
        y = 4 + r * 26
        for k, c in enumerate(cells_of[t]):
            i = index_of[c]
            cy, cx = divmod(i, COLS)
            glyph = sheet[cy * 22:cy * 22 + 22, cx * 22:cx * 22 + 22]
            x = 6 + round(k * PITCH)
            for yy in range(22):
                for xx in range(22):
                    v = glyph[yy, xx]
                    if v != CLEAR and x + xx < img.shape[1]:
                        a = (v + 1) / 15.0
                        img[y + yy, x + xx] = img[y + yy, x + xx] * (1 - a) + (40 + 215 * (v / 14.0)) * a
    Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)).resize((660, img.shape[0] * 2), Image.NEAREST).save(path)


def cmd_build(argv):
    import argparse
    import numpy as np
    ap = argparse.ArgumentParser()
    ap.add_argument('binary_dir')
    ap.add_argument('model_dir')
    ap.add_argument('en_json')
    ap.add_argument('elf')
    ap.add_argument('out_dir')
    ap.add_argument('--carparts-lba', type=int, required=True)
    ap.add_argument('--texture-lba', type=int, required=True)
    a = ap.parse_args(argv)
    # en.json is keyed by manga.text_key() of the Japanese name, which is read from the disc below
    keyed = {k: clean(e) for k, e in json.load(open(a.en_json, encoding='utf-8')).items() if not k.startswith('_')}

    # every name on the disc must have English: a character missing from the table would send the game's lookup past its end
    cp_afs = open(os.path.join(a.binary_dir, 'CARPARTS.AFS'), 'rb').read()
    cp_tbl = open(os.path.join(a.binary_dir, 'CARPARTS.TBL'), 'rb').read()
    cp_ents, cp_names = afs_files(cp_afs, cp_tbl)
    found = collections.Counter()
    for off, size in cp_ents:
        for m in NAME_RE.finditer(cp_afs[off:off + size]):
            try:
                found[m.group().decode('cp932')] += 1
            except UnicodeDecodeError:
                pass
    found = {k: v for k, v in found.items() if len(k) >= 2}
    en = {jp: keyed[manga.text_key(jp)] for jp in found if manga.text_key(jp) in keyed}
    missing = sorted(set(found) - set(en))
    if missing:
        raise ValueError(f'part names with no English: {missing}')

    texts = sorted(set(en[jp] for jp in found))
    cells_of, (gaps, used) = plan(texts)
    order = sorted(set(c for v in cells_of.values() for c in v), key=lambda c: (-sum(v.count(c) for v in cells_of.values()), c))
    index_of = {c: i for i, c in enumerate(order)}
    codes = []
    free = manga.sjis_codes()
    for _ in range(CELLS):
        codes.append(next(free))
    print(f'{len(texts)} names in {used} cells ({CELLS} fit), {gaps} wide word gaps, longest {max(len(v) for v in cells_of.values())} cells')

    # the records, in place
    new_cp = bytearray(cp_afs)
    for (off, size), name in zip(cp_ents, cp_names):
        data = bytearray(cp_afs[off:off + size])
        for m in NAME_RE.finditer(bytes(data)):
            try:
                jp = m.group().decode('cp932')
            except UnicodeDecodeError:
                continue
            if jp not in en:
                continue
            text = b''.join(codes[index_of[c]] for c in cells_of[en[jp]]) + b'\0'
            room = m.end()
            while room < len(data) and data[room] == 0 and room - m.start() < 64:
                room += 1
            room -= m.start()
            if len(text) > room:
                raise ValueError(f'{name}: {en[jp]} needs {len(text)} bytes, {jp} has {room}')
            data[m.start():m.end()] = bytes(m.end() - m.start())
            data[m.start():m.start() + len(text)] = text
        new_cp[off:off + size] = data

    # the glyph sheet
    tx_afs = open(os.path.join(a.model_dir, 'TEXTURE.AFS'), 'rb').read()
    tx_tbl = open(os.path.join(a.model_dir, 'TEXTURE.TBL'), 'rb').read()
    tx_ents, tx_names = afs_files(tx_afs, tx_tbl)
    k = tx_names.index('PARTSCHG.PAC')
    pac_off, pac_size = tx_ents[k]
    pac = tx_afs[pac_off:pac_off + pac_size]
    n = struct.unpack_from('<I', pac, 4)[0]
    for i in range(n):
        if pac[0x20 + 0x20 * i:0x30 + 0x20 * i].split(b'\0')[0] == b'pc_font':
            e_off, e_size, _ = struct.unpack_from('<III', pac, 0x30 + 0x20 * i)
            break
    else:
        raise ValueError('PARTSCHG.PAC has no pc_font')
    entry = pac[e_off:e_off + e_size]
    sheet = sheet_from_entry(entry)
    old = sheet.copy()
    # sanity: the old sheet's cell 0 is the table's first character (ink)
    if (old[0:22, 0:22] != CLEAR).sum() < 20:
        raise ValueError('pc_font does not look as expected (cell 0 is empty)')
    for i in range(CELLS):
        r, c = divmod(i, COLS)
        sheet[r * 22:r * 22 + 22, c * 22:c * 22 + 22] = render_cell(order[i]) if i < len(order) else CLEAR
    new_entry = entry_with_sheet(entry, sheet)
    assert sheet_from_entry(new_entry).tolist() == sheet.tolist()
    new_tx = bytearray(tx_afs)
    new_tx[pac_off + e_off:pac_off + e_off + e_size] = new_entry

    # the table: 125 eight-byte strings, rewritten every frame
    elf = open(a.elf, 'rb').read()
    phoff = struct.unpack_from('<I', elf, 28)[0]
    _, foff, vaddr = struct.unpack_from('<3I', elf, phoff)
    base = vaddr - foff
    first = b''.join(ch.encode('cp932').ljust(8, b'\0') for ch in TABLE_FIRST)
    at = elf.find(first)
    if at < 0 or elf.find(first, at + 1) >= 0:
        raise ValueError('the part font table is not in the ELF (or not once)')
    table_addr = base + at
    ptr = elf.find(struct.pack('<I', table_addr))
    if ptr < 0 or struct.unpack_from('<I', elf, ptr + 4 * (CELLS - 1))[0] != table_addr + 8 * (CELLS - 1):
        raise ValueError('the pointers to the part font table are not where expected')
    lines = []
    for i in range(CELLS):
        entry8 = codes[i].ljust(8, b'\0')
        for w in range(2):
            lines.append(f'1 {table_addr + 8 * i + 4 * w:08X} 4 {struct.unpack_from("<I", entry8, 4 * w)[0]:X}')

    os.makedirs(a.out_dir, exist_ok=True)
    ranges = changed_ranges(a.carparts_lba, new_cp, cp_afs) + changed_ranges(a.texture_lba, new_tx, tx_afs)
    manga.write_disc_patch(os.path.join(a.out_dir, 'parts_patch.bin'), ranges)
    open(os.path.join(a.out_dir, 'parts_patches.txt'), 'w').write('\n'.join(lines) + '\n')
    json.dump({t: cells_of[t] for t in texts}, open(os.path.join(a.out_dir, 'parts_cells.json'), 'w'), indent=0)
    preview(os.path.join(a.out_dir, 'parts_preview.png'), texts, cells_of, sheet, index_of)
    print(f'parts patch: {sum(len(d) for _, d in ranges) // 2048} sectors in {len(ranges)} ranges; {len(lines)} table patch words '
          f'(table at {table_addr:08X})')


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'build':
        cmd_build(sys.argv[2:])
    else:
        print(__doc__)
        sys.exit(1)
