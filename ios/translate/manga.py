#!/usr/bin/env python3
"""Initial D Special Stage's story and rival scenes (CDVD/DATA/MANGA/MG_OBJ.AFS) in English.

A scene file (ROBJ) starts with six section offsets and then a table of u32 file offsets, one per script word: control words
(W_0, N, K_1, C_0 ...) and the text, cut into phrases. The game relocates the table when it loads the file, lays the phrases of a
message out one after another and wraps between phrases; a phrase ending in "\\n" is followed by a space. Its glyphs come from the
scene's own glyph page (MG_KNJ.AFS, KNJxx or KSTxx, 512x512 with 23 x 23 cells) through the scene's character list (a string named
after the page, Shift-JIS codes in rising order): a character is drawn from the cell at its place in the list.

English is written with two letters to a cell ("digraphs"): every pair of characters gets a code of its own (from the kanji range,
so the game gives it no special meaning), each scene's list holds the codes its text uses, and the page is replaced through a
texture override drawn from that list. Nothing is overwritten in the scene file: the English phrases and the new list are added at
its end and the table entries point at them.

    manga.py extract <MG_OBJ dir> <out.json>                 every message, for translating
    manga.py build <MANGA dir> <en.json> <names.json> <boot ELF> <out dir> --obj-lba N --knj-lba N [--only RVL01,...]
                                                            disc_patch.bin (PS2_DISC_PATCH), name_patches.txt (--patches)
    manga.py rekey <in.json> <out.json>                     a table keyed by the Japanese -> the same keyed by text_key()

The tables in the repository hold no text of the game: a translation is filed under text_key() of its Japanese, and the
Japanese is read from the player's own disc and program when the patch is built. Tables keyed by the Japanese itself, for
translating and correcting, stay outside the repository (games/<name>/tl/source/); "rekey" turns one into the repository's form.
"""
import hashlib
import json
import os
import re
import struct
import sys

TEXT_MIN = 0x80
SPEAKER_TABLE, CAR_TABLE = 0x2CF5E8, 0x2CF400  # program addresses of the speaker names and the car nicknames (8-byte slots)
NAME_SPAN = 0x400                              # how far past its start a table's names reach


def text_key(text):
    """The key a translation is filed under: a fingerprint of the Japanese (the first 12 hex digits of the SHA-1 of its UTF-8)."""
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:12]


def table_strings(elf, start, span=NAME_SPAN):
    """The Shift-JIS strings from file offset <start> on: {text: offset}."""
    out, at = {}, start
    while at < start + span:
        if elf[at] == 0:
            at += 1
            continue
        end = elf.index(b'\0', at)
        try:
            out.setdefault(elf[at:end].decode('cp932'), at)
        except UnicodeDecodeError:
            pass
        at = end + 1
    return out


def names_from_program(elf, keyed):
    """{Japanese: English} for a names table keyed by text_key(), the Japanese read from the program's own tables."""
    phoff = struct.unpack_from('<I', elf, 28)[0]
    _, foff, vaddr = struct.unpack_from('<3I', elf, phoff)
    base = vaddr - foff
    out = {}
    for part, addr in (('speakers', SPEAKER_TABLE), ('cars', CAR_TABLE)):
        found = {text_key(t): t for t in table_strings(elf, addr - base)}
        missing = [en for k, en in keyed[part].items() if k not in found]
        if missing:
            raise ValueError(f'{part}: not in the program at {addr:08X}: {missing}')
        out[part] = {found[k]: en for k, en in keyed[part].items()}
    return out['speakers'], out['cars'], base


def load_scene(path):
    d = open(path, 'rb').read()
    secs = struct.unpack_from('<6I', d, 4)
    end = min(secs)
    entries = []  # (table offset, string offset or None, bytes or None)
    for at in range(0x1C, end, 4):
        p = struct.unpack_from('<I', d, at)[0]
        if p == 0 or p >= len(d):
            entries.append((at, None, None))
            continue
        e = d.find(b'\0', p)
        entries.append((at, p, d[p:e]))
    return d, secs, entries


def is_text(s):
    """A phrase: Shift-JIS with at least one two-byte character (a lone byte of 0xA1..0xDF is a value, not text)."""
    if not s or s[0] < TEXT_MIN:
        return False
    try:
        t = s.decode('cp932')
    except UnicodeDecodeError:
        return False
    return any(len(ch.encode('cp932')) == 2 for ch in t)


def messages(entries):
    """Runs of text phrases between control words: [(first entry index, [phrase bytes ...])]."""
    out, cur, start = [], [], None
    for i, (_, _, s) in enumerate(entries):
        if s is not None and is_text(s):
            if not cur:
                start = i
            cur.append(s)
            continue
        if cur:
            out.append((start, cur))
            cur = []
    if cur:
        out.append((start, cur))
    return out


def jp_of(phrases):
    return ''.join(p.decode('cp932') for p in phrases)


def page_list(d):
    """(offset of the page name, its name, offset of the list, the list's codes)"""
    for tag in (b'KNJ', b'KST'):
        k = d.find(tag)
        while k >= 0:
            e = d.index(b'\0', k)
            name = d[k:e]
            if re.fullmatch(rb'K(NJ|ST)\d\d', name):
                p = e + 1
                e2 = d.index(b'\0', p)
                raw = d[p:e2]
                return k, name.decode(), p, [raw[i:i + 2] for i in range(0, len(raw), 2)]
            k = d.find(tag, k + 1)
    raise ValueError('no glyph page name')


WAIT, CAR, PAUSE = '<W>', '<CAR>', '<...>'


def is_keep(s):
    return all(ch in KEEP for ch in s.decode('cp932').replace('\n', '').replace('\x07', ''))


def boxes(entries):
    """The message boxes of a script: what lies between two N words (each box starts with one). A box is a list of items:
    ('text', first entry, [phrases]) for a run of phrases, ('keep', ...) for a run of pauses and lone marks (left as they are),
    ('car', None, None) where the game inserts the player's car (M), ('wait', ...) for any other word inside the box."""
    out, cur = [], []
    run, start = [], None

    def end_run():
        nonlocal run, start
        if run:
            cur.append(('keep' if all(is_keep(p) for p in run) else 'text', start, run))
        run, start = [], None

    for i, (_, _, s) in enumerate(entries):
        if s is not None and is_text(s):
            if not run:
                start = i
            run.append(s)
            continue
        end_run()
        if s == b'N':
            if any(k == 'text' for k, _, _ in cur):
                out.append(cur)
            cur = []
        elif s == b'M':
            cur.append(('car', None, None))
        elif cur:
            cur.append(('wait', None, None))
    end_run()
    if any(k == 'text' for k, _, _ in cur):
        out.append(cur)
    # waits at the end of a box mean nothing for its text
    return [trim_box(b) for b in out]


def trim_box(b):
    while b and b[-1][0] == 'wait':
        b = b[:-1]
    out = []
    for item in b:
        if item[0] == 'wait' and (not out or out[-1][0] == 'wait'):
            continue
        out.append(item)
    return out


def box_key(box):
    """The box's Japanese with markers: <W> a pause inside the sentence, <CAR> the player's car, <...> a run of pause marks."""
    parts = []
    for kind, _, phrases in box:
        if kind == 'text':
            parts.append(jp_of(phrases))
        elif kind == 'keep':
            parts.append(PAUSE)
        elif kind == 'car':
            parts.append(CAR)
        else:
            parts.append(WAIT)
    return ''.join(parts)


def cmd_extract(obj_dir, out_json):
    seen = {}
    order = []
    for f in sorted(os.listdir(obj_dir)):
        if not f.endswith('.BIN'):
            continue
        d, secs, entries = load_scene(os.path.join(obj_dir, f))
        for box in boxes(entries):
            key = box_key(box)
            if key not in seen:
                seen[key] = {'jp': key, 'scenes': [], 'phrases': [len(p) for k, _, p in box if k == 'text']}
                order.append(key)
            if f[:-4] not in seen[key]['scenes']:
                seen[key]['scenes'].append(f[:-4])
    json.dump([seen[k] for k in order], open(out_json, 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
    print(f'{len(order)} different message boxes, {sum(len(k) for k in order)} characters')

# ---------------------------------------------------------------------------------------------------------------- building

PAGE_COLS = 23
PAGE_DATA = 0xF0          # the page's 4-bit pixels (512 x 512, low nibble first) in a KNJ/KST .PAC; its 16 colours follow at the end
PAGE_BYTES = 0x20000
CLEAR = 15                # the page's see-through colour; 0..14 are opaque greys, 14 white
FONT = ('/System/Library/Fonts/Menlo.ttc', 1, 16)          # Menlo Bold, letters narrowed to fit two to a cell
FONT3 = ('/System/Library/Fonts/Supplemental/Arial Narrow Bold.ttf', 0, 13)  # names of more than six letters: three to a cell
KEEP = '　・：…‥！？※'                                    # kept with the scene's own glyph (pauses, the name column)
ALLOWED = set(" !\"#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[]_abcdefghijklmnopqrstuvwxyz~")


def sjis_codes():
    """Shift-JIS codes of the kanji range, rising: the game gives them no meaning of their own."""
    for lead in list(range(0x88, 0xA0)) + list(range(0xE0, 0xEB)):
        for trail in list(range(0x40, 0x7F)) + list(range(0x80, 0xFD)):
            c = bytes([lead, trail])
            if c >= b'\x88\x9f':
                yield c


class Codes:
    """One code for every cell text (1 to 3 characters), the same in every scene."""
    def __init__(self):
        self.of = {}
        self.free = sjis_codes()

    def get(self, cell):
        if cell not in self.of:
            self.of[cell] = next(self.free)
        return self.of[cell]


def clean_en(text):
    t = (text.replace('…', '...').replace('’', "'").replace('‘', "'").replace('“', '"').replace('”', '"')
         .replace('—', '-').replace('–', '-').replace('　', ' '))
    trail = t.endswith(' ')  # a message the game follows with an inserted word (M: the car) keeps its space
    t = '\n'.join(re.sub(r'[ \t]+', ' ', part).strip() for part in t.split('\n')) + (' ' if trail else '')
    bad = set(t) - ALLOWED - {'\n'}
    if bad:
        raise ValueError(f'characters the font does not have: {sorted(bad)} in {text!r}')
    return t


def pair_cells(text, banned=frozenset()):
    """Two characters to a cell, left to right; a pair that is banned (too rare for the scene's page) becomes two single cells."""
    out, i = [], 0
    while i < len(text):
        two = text[i:i + 2]
        if len(two) == 2 and two not in banned:
            out.append(two)
            i += 2
        else:
            out.append(text[i])
            i += 1
    return out


NARROW = '\x01'  # a cell drawn three letters wide (a long name), written in front of the cell's letters


def name_cells(text):
    if len(text) <= 6:
        return [text[i:i + 2] for i in range(0, len(text), 2)]
    if len(text) <= 9:
        return [NARROW + text[i:i + 3] for i in range(0, len(text), 3)]
    raise ValueError(f'name too long for its slot: {text}')


LINE_CELLS = 21   # a line holds 22 cells; the newline that ends a box takes one
MAX_LINES = int(os.environ.get('MANGA_MAX_LINES', '3'))  # lines a message box shows (a fourth would leave the screen)


class TooLong(ValueError):
    pass


def wrap_lines(text, width=None):
    """The English in lines of at most `width` (LINE_CELLS) cells, broken at spaces."""
    width = width or LINE_CELLS
    lines, cur = [], ''
    for w in text.split(' '):
        cand = f'{cur} {w}' if cur else w
        if len(pair_cells(cand)) <= width:
            cur = cand
            continue
        if not cur:
            raise TooLong(f'a word longer than a line: {w}')
        lines.append(cur)
        cur = w
        if len(pair_cells(cur)) > width:
            raise TooLong(f'a word longer than a line: {w}')
    lines.append(cur)
    return lines


def split_line(line, k):
    """A line cut into k pieces at spaces, about even; with too few spaces, words are cut too (the pieces join with no gap)."""
    if k == 1:
        return [line]
    words = line.split(' ')
    if len(words) >= k:
        out, cur = [], []
        per = len(line) / k
        for i, w in enumerate(words):
            cur.append(w)
            left_words, left_pieces = len(words) - i - 1, k - len(out) - 1
            if left_pieces and (left_words == left_pieces or len(' '.join(cur)) >= per):
                out.append(' '.join(cur) + ' ')
                cur = []
        out.append(' '.join(cur))
        return out
    size = max(1, -(-len(line) // k))
    pieces = [line[i:i + size] for i in range(0, len(line), size)]
    while len(pieces) < k:
        pieces.append(pieces[-1][-1:]) if False else pieces.append('')
    return pieces[:k]


def layout(text, n):
    """The n phrases of a message for its English: whole lines of the wrapped text, the extra phrases cutting the longest lines. The
    game lays phrases out one after another and starts a new line when the next one does not fit, so the lines come out as wrapped
    here. Raises TooLong when the text needs more lines than the message has phrases, or than the box shows."""
    lines = [l for part in text.split('\n') for l in wrap_lines(part)]
    if len(lines) > MAX_LINES:
        raise TooLong(f'{len(lines)} lines, the box shows {MAX_LINES}')
    if len(lines) > n:
        # fewer phrases than lines: the lines share phrases, broken by the game's own line break (0x07)
        per_phrase = [[] for _ in range(n)]
        for i, l in enumerate(lines):
            per_phrase[min(i, n - 1) if n > 1 else 0].append(l)
        return ['\x07'.join(ls) + ('\x07' if k < n - 1 else '') for k, ls in enumerate(per_phrase)]
    per = [1] * len(lines)
    for _ in range(n - len(lines)):
        best = max(range(len(lines)), key=lambda i: len(lines[i]) / per[i])
        per[best] += 1
    chunks = []
    for line, k in zip(lines, per):
        pieces = split_line(line, k)
        # a piece of odd length would end in a cell holding only its space, a gap two letters wide: the space starts the next piece
        for j in range(len(pieces) - 1):
            if len(pieces[j]) % 2 and pieces[j].endswith(' '):
                pieces[j] = pieces[j][:-1]
                pieces[j + 1] = ' ' + pieces[j + 1]
        chunks += pieces
        if len(chunks) and line is not lines[-1]:
            chunks[-1] = chunks[-1].rstrip(' ') + '\x07'
    # check with the game's own rule: phrases go on the line while they fit
    used, count = 0, 1
    for c in chunks:
        parts = c.split('\x07')
        w = len(pair_cells(parts[0]))
        if used and used + w > LINE_CELLS + 1:
            count += 1
            used = 0
        used += w
        for part in parts[1:]:
            count += 1
            used = len(pair_cells(part))
    if count > MAX_LINES:
        raise TooLong('the phrases do not wrap into the box')
    return chunks


CAR_SPACE = 'X' * 10  # room for the longest car name the game may insert (Cappuccino, 25GT Turbo)


def split_markers(text):
    """The English cut at its markers: [(text, marker after it or None)]."""
    out, pos = [], 0
    for m in re.finditer(r'<W>|<CAR>|<\.\.\.>', text):
        out.append((text[pos:m.start()], m.group(0)))
        pos = m.end()
    out.append((text[pos:], None))
    return out


def plan_box(box, english):
    """The phrases to write for one message box: [(entry index, text with 0x07 line breaks, keeps the Japanese newline)].
    Text after a pause (<W>) starts a new line, as the game does; the car (<CAR>) and pause marks (<...>) stay in the line. Raises
    TooLong when the box needs more than MAX_LINES lines (a box with more pauses than that gets one line for each)."""
    pieces = split_markers(english)
    want = [m for _, m in pieces if m]
    have = [{'wait': WAIT, 'car': CAR, 'keep': PAUSE}[k] for k, _, _ in box if k != 'text']
    if want != have:
        raise TooLong(f'markers {want} do not match the Japanese {have}')
    # the English for each text run, in order (a text run takes the English between the markers around it)
    texts, gap = [], 0
    for kind, start, phrases in box:
        if kind == 'text':
            texts.append(pieces[gap][0])
        else:
            gap += 1
    # groups: the game starts a new line after a pause
    groups, cur = [], []
    ti = 0
    for kind, start, phrases in box:
        if kind == 'wait':
            if cur:
                groups.append(cur)
            cur = []
            continue
        if kind == 'text':
            cur.append(('text', start, phrases, texts[ti].strip(' ') if not cur else texts[ti]))
            ti += 1
        elif kind == 'car':
            cur.append(('car', None, None, CAR_SPACE))
        else:
            cur.append(('keep', start, phrases, '..' * sum(len(p.decode('cp932').strip('\n\x07')) for p in phrases)))
    if cur:
        groups.append(cur)
    lines_used = 0
    plans = []
    for gi, group in enumerate(groups):
        joined = ''.join(t for _, _, _, t in group)
        if not joined.strip():
            continue
        # wrap the group's text as a whole (the car and pause marks take their room), then put the breaks back in the runs
        # each run starts its own pairs of letters, so a line holding pieces of several runs takes up to a cell more for each
        lines = []
        for part in joined.split('\n'):
            lines += wrap_lines(part, LINE_CELLS - (len(group) - 1))
        lines_used += len(lines)
        if lines_used > max(MAX_LINES, len(groups)):
            raise TooLong(f'{lines_used} lines, the box shows {MAX_LINES} (one per pause if there are more pauses)')
        breaks, pos = set(), 0
        for line in lines[:-1]:
            pos += len(line)
            # wrap_lines dropped the space it broke at; the text has it (or a newline)
            breaks.add(pos)
            pos += 1
        flat = joined.replace('\n', ' ')
        pos = 0
        for k, (kind, start, phrases, t) in enumerate(group):
            seg_start, seg_end = pos, pos + len(t)
            pos = seg_end
            if kind != 'text':
                continue
            seg = flat[seg_start:seg_end]
            # breaks inside this run become newlines in it; a break right after it ends it with a line break
            local = sorted(b - seg_start for b in breaks if seg_start <= b < seg_end)
            out, last = [], 0
            for b in local:
                out.append(seg[last:b].rstrip(' '))
                last = b + 1 if b < len(seg) and seg[b] == ' ' else b
            out.append(seg[last:])
            text = '\n'.join(out)
            starts_line = seg_start in breaks or seg_start == 0 or (seg_start - 1) in breaks
            ends_box = gi == len(groups) - 1 and k == len(group) - 1
            break_after = (not ends_box) and (seg_end in breaks or (seg_end + 1) in breaks or k == len(group) - 1)
            if not text.strip():
                raise TooLong('an empty piece of English for a run of text')
            lead_break = k > 0 and seg_start in breaks  # the line broke right after the car or the pause marks before it
            chunks = layout(text.strip('\n').lstrip(' ') if (starts_line or lead_break) else text, len(phrases))
            if lead_break:
                chunks[0] = '\x07' + chunks[0].lstrip(' ')
            if break_after:
                chunks[-1] = chunks[-1].rstrip(' ') + '\x07'
            for j, (chunk, ph) in enumerate(zip(chunks, phrases)):
                plans.append((start + j, chunk, ph.endswith(b'\n') and j == len(phrases) - 1 and ends_box))
    return plans


def render_cell(cell):
    """A cell's 4-bit picture (22 x 22, CLEAR where see-through): white letters with the grey rim of the game's own font, one to a slot
    of 9 pixels: the game draws each character's 22 x 22 square 18 pixels after the one before, so letters come out evenly spaced
    and ink stays left of column 18, where the next square starts."""
    from PIL import Image, ImageDraw, ImageFont
    import numpy as np
    narrow = cell.startswith(NARROW)
    cell = cell.lstrip(NARROW)
    n = len(cell)
    path, idx, size = FONT3 if narrow else FONT
    f = ImageFont.truetype(path, size, index=idx)
    big = np.zeros((22, 22), float)
    slots = 3 if narrow else 2
    pitch = 6.0 if narrow else 9.0                       # the game puts characters 18 pixels apart: letters 9 apart in a cell and across
    first = 3.0 if narrow else 4.5                       # the centre of the first slot
    width = 5.4 if narrow else 8.2                       # the widest a letter may be
    for j, ch in enumerate(cell):
        if ch == ' ':
            continue
        im = Image.new('L', (40, 30), 0)
        d = ImageDraw.Draw(im)
        d.text((10, 21 if not narrow else 20), ch, font=f, fill=255, anchor='ls')
        box = im.getbbox()
        if not box:
            continue
        g = im.crop((box[0], 0, box[2], 30))
        if g.width > width:
            g = g.resize((max(1, round(width * 4)), 30), Image.LANCZOS).resize((max(1, round(width)), 30), Image.LANCZOS)
        gx = first + j * pitch - g.width / 2
        gx = min(max(gx, 0.3), 17.7 - g.width)   # before the next character's square, which starts 18 pixels on
        x0 = int(np.floor(gx))
        frac = gx - x0
        arr = np.array(g).astype(float) / 255.0
        if frac > 0.05:  # place at a fraction of a pixel by shifting the picture
            sh = np.zeros((arr.shape[0], arr.shape[1] + 1))
            sh[:, :-1] += arr * (1 - frac)
            sh[:, 1:] += arr * frac
            arr = sh
        for yy in range(30):
            ty = yy - 5  # the picture's row 5 is the cell's row 0 (baseline at cell row 16)
            if 0 <= ty < 22:
                for xx in range(arr.shape[1]):
                    tx = x0 + xx
                    if 0 <= tx < 22:
                        big[ty, tx] = max(big[ty, tx], arr[yy, xx])
    big[:, 18:] = 0
    big[:1, :] = 0
    big[21:, :] = 0
    out = np.full((22, 22), CLEAR, np.uint8)
    on = big >= 0.16
    out[on] = np.clip(np.round(big[on] * 14), 0, 14).astype(np.uint8)
    if os.environ.get('MANGA_DEBUG_RAMP'):  # every cell a ramp from dark (column 0) to white (column 21)
        out[:, :] = (np.arange(22) * 14 // 21).astype(np.uint8)[None, :]
        return out
    if os.environ.get('MANGA_DEBUG_RULER') and len(cell) == 2 and cell[0] == cell[1] and cell[0] in 'abcdefghijklmnopqrstuv':
        k = ord(cell[0]) - ord('a')   # "aa" marks column and row 0, "bb" 1, ... "vv" 21
        out[:, :] = CLEAR
        out[:, k] = 14
        out[k, :] = 8
        return out
    if os.environ.get('MANGA_DEBUG_CELLS'):  # cell edges drawn, to see which part of a cell the game shows
        out[:, :] = CLEAR
        out[0, :] = 14
        out[:, 0] = 14
        out[21, :] = 8
        out[:, 21] = 8
        out[11, 4:18] = 14
    return out


def cell_box(i):
    # the game draws a character as a 22 x 22 square taken from column 22 x c, row 22 x r of the page (GS draw trace)
    r, c = divmod(i, PAGE_COLS)
    return c * 22, r * 22


def page_pixels(pac):
    import numpy as np
    raw = np.frombuffer(pac[PAGE_DATA:PAGE_DATA + PAGE_BYTES], np.uint8)
    px = np.empty(raw.size * 2, np.uint8)
    px[0::2] = raw & 15
    px[1::2] = raw >> 4
    return px.reshape(512, 512)


def page_bytes(px):
    flat = px.reshape(-1)
    return (flat[0::2] | (flat[1::2] << 4)).astype('uint8').tobytes()


def build_scene(path, en, codes, names, cars, report):
    d, secs, entries = load_scene(path)
    name_off, page_name, list_off, old_list = page_list(d)
    old_chars = [c.decode('cp932') for c in old_list]
    tokens = {s for _, _, s in entries if s is not None and not is_text(s)}
    plans = []
    missing = []
    for box in boxes(entries):
        key = box_key(box)
        if text_key(key) not in en:
            missing.append(key)
            continue
        try:
            plans += plan_box(box, clean_en(en[text_key(key)]))
        except TooLong as why:
            report['long'].append((os.path.basename(path), key, en[text_key(key)], 0, str(why)))
    if missing:
        report['missing'] += [(os.path.basename(path), m) for m in missing]
        return None
    if any(f == os.path.basename(path) for f, *_ in report['long']):
        return None  # a scene is English all through or not at all
    # the cells of this scene: its text, the names it may show, the car names if its script inserts one (M)
    speakers = [en_name for jp_name, en_name in names.items() if all(ch in old_chars for ch in jp_name)]
    extra = [c for n in speakers for c in name_cells(n)]
    if b'M' in tokens:
        extra += [c for n in cars.values() for c in pair_cells(n)]
    keep = [ch for ch, code in zip(old_chars, old_list) if code[0] == 0x81 or ch in KEEP]
    budget = PAGE_COLS * PAGE_COLS - len(keep) - len(set(extra))
    banned = set()
    while True:
        cells_of = {i: [pair_cells(part, banned) for part in chunk.split('\x07')] for i, chunk, _ in plans}
        used = {}
        for parts in cells_of.values():
            for cl in parts:
                for c in cl:
                    used[c] = used.get(c, 0) + 1
        distinct = set(used) | set(extra)
        if len(distinct) + len(keep) <= PAGE_COLS * PAGE_COLS:
            break
        pairs = sorted((n, c) for c, n in used.items() if len(c) == 2 and c not in set(extra))
        for n, c in pairs[:max(1, (len(distinct) + len(keep) - PAGE_COLS * PAGE_COLS))]:
            banned.add(c)
    report['scenes'].append((os.path.basename(path), len(distinct) + len(keep), len(banned)))
    # the new list (rising codes) and page
    entries_list = sorted([(ch.encode('cp932'), ('keep', ch)) for ch in keep] + [(codes.get(c), ('cell', c)) for c in sorted(distinct)])
    # Written in place: the script's strings (control words and phrases, every one its own copy on the disc) are packed again with
    # one copy of each, the new phrases and the new list among them, into the bytes they and the old list held and what the file's
    # last sector has left over (the game reads whole sectors). A string some other word of the file also points at keeps its place.
    # The entry keeps its place in the archive, so the table of contents the game read at start-up stays right, and so do save states.
    table = {at for at, _, _ in entries}
    elsewhere = {struct.unpack_from('<I', d, i)[0] for i in range(4, len(d) - 3, 4) if i not in table}
    old_list_end = d.index(b'\0', list_off) + 1
    movable = {p: len(s) + 1 for at, p, s in entries if p is not None and p not in elsewhere and p not in (name_off, list_off)}
    free = [(p, p + n) for p, n in sorted(movable.items())]
    free.append((list_off, old_list_end))
    room = len(d) + (-len(d)) % 2048
    free.append((len(d), room))
    free.sort()
    merged = []
    for lo, hi in free:
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
        else:
            merged.append((lo, hi))
    new = bytearray(d) + bytes(room - len(d))
    for lo, hi in merged:
        new[lo:hi] = bytes(hi - lo)
    text_of = {i: b'\x07'.join(b''.join(codes.get(c) for c in part) for part in cells_of[i]) + (b'\n' if nl else b'') + b'\0'
               for i, chunk, nl in plans}
    blobs = {}
    for i, (at, p, s) in enumerate(entries):
        if p is None or p not in movable:
            continue
        blobs.setdefault(text_of.get(i, s + b'\0'), []).append(i)
    list_blob = b''.join(code for code, _ in entries_list) + b'\0'
    order = [(list_blob, None)] + sorted(((b, ix) for b, ix in blobs.items()), key=lambda t: -len(t[0]))
    holes = [list(h) for h in merged]
    placed_end = len(d)
    list_at = None
    for blob, ix in order:
        for h in sorted(holes, key=lambda h: h[1] - h[0]):  # best fit
            if h[1] - h[0] >= len(blob):
                at = h[0]
                h[0] += len(blob)
                break
        else:
            report['overflow'].append((os.path.basename(path), sum(len(b) for b, _ in order), sum(hi - lo for lo, hi in merged)))
            return None
        new[at:at + len(blob)] = blob
        placed_end = max(placed_end, at + len(blob))
        if ix is None:
            list_at = at
        else:
            for i in ix:
                struct.pack_into('<I', new, entries[i][0], at)
    # the page's list: the word after the page name's own pointer, in the section that names the page
    found = False
    for at in range(8, list_off - 4, 4):
        if struct.unpack_from('<I', d, at)[0] == list_off and struct.unpack_from('<I', d, at - 4)[0] == name_off:
            struct.pack_into('<I', new, at, list_at)
            found = True
    if not found:
        raise ValueError(f'{path}: no pointer to the character list')
    new = new[:max(len(d), placed_end)]
    while len(new) % 4:
        new.append(0)
    return bytes(new), page_name, entries_list


def build_page(pac, old_list, entries_list):
    import numpy as np
    old_px = page_pixels(pac)
    px = np.full((512, 512), CLEAR, np.uint8)
    old_chars = [c.decode('cp932') for c in old_list]
    for i, (code, (kind, what)) in enumerate(entries_list):
        x, y = cell_box(i)
        if kind == 'keep':
            ox, oy = cell_box(old_chars.index(what))
            px[y:y + 22, x:x + 22] = old_px[oy:oy + 22, ox:ox + 22]
        else:
            px[y:y + 22, x:x + 22] = render_cell(what)
    return pac[:PAGE_DATA] + page_bytes(px) + pac[PAGE_DATA + PAGE_BYTES:]


def afs_entries(a):
    n = struct.unpack_from('<I', a, 4)[0]
    return [struct.unpack_from('<II', a, 8 + 8 * i) for i in range(n)]


def afs_names_ptr(a):
    first = afs_entries(a)[0][0]
    return first - 8, struct.unpack_from('<II', a, first - 8)


def rebuild_afs(a, files, first=None):
    """The archive with new contents for its entries (a list as long as its table), packed from `first` (default: where the first
    entry was), 2048-byte aligned, the name table after them with its size fields updated; never longer than before."""
    ents = afs_entries(a)
    n = len(ents)
    ptr_at, (names_off, names_size) = afs_names_ptr(a)
    first = first if first is not None else ents[0][0]
    out = bytearray(first)
    out[0:8] = a[0:8]
    pos = first
    for i, data in enumerate(files):
        struct.pack_into('<II', out, 8 + 8 * i, pos, len(data))
        out += data
        pos += len(data)
        while len(out) % 2048:
            out.append(0)
        pos = len(out)
    names = bytearray(a[names_off:names_off + names_size])
    for i, data in enumerate(files):
        struct.pack_into('<I', names, 48 * i + 44, len(data))
    struct.pack_into('<II', out, first - 8, len(out), names_size)
    out += names
    if len(out) > len(a):
        raise ValueError(f'the archive grew past its place on the disc: {len(out)} > {len(a)}')
    out += bytes(len(a) - len(out))
    return bytes(out)


def name_patches(elf, base_addr, table, en_of, cells_for):
    """Memory patches (patches.txt lines, place 1: written every frame, so a save state made before them gets them too) writing the
    English names into their slots."""
    lines = []
    for jp, en_name in en_of.items():
        raw = jp.encode('cp932') + b'\0'
        at = elf.find(raw, table)
        if at < 0 or at > table + NAME_SPAN:
            raise ValueError(f'name {jp} not found')
        nxt = at + len(raw)
        while nxt < len(elf) and elf[nxt] == 0:
            nxt += 1
        slot = (nxt - at) & ~3  # up to the next string, in whole words
        text = b''.join(cells_for(en_name)) + b'\0'
        if len(text) > slot:
            raise ValueError(f'{en_name} does not fit the slot of {jp} ({slot} bytes)')
        text = text.ljust(slot, b'\0')
        addr = base_addr + at
        for k in range(0, slot, 4):
            lines.append(f'1 {addr + k:08X} 4 {struct.unpack_from("<I", text, k)[0]:X}')
    return lines


def write_disc_patch(path, ranges):
    with open(path, 'wb') as f:
        f.write(b'PS2DISCPATCH1\n')
        for first, data in ranges:
            assert len(data) % 2048 == 0
            f.write(struct.pack('<II', first, len(data) // 2048))
            f.write(data)


def cmd_build(argv):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('manga_dir')              # extracted CDVD/DATA/MANGA (MG_OBJ.AFS, MG_KNJ.AFS and their entries in MG_OBJ/, MG_KNJ/)
    ap.add_argument('en_json')
    ap.add_argument('names_json')
    ap.add_argument('elf')
    ap.add_argument('out_dir')
    ap.add_argument('--obj-lba', type=int, required=True)
    ap.add_argument('--knj-lba', type=int, required=True)
    ap.add_argument('--only', default='')    # comma separated scenes to translate (the rest stay Japanese)
    a = ap.parse_args(argv)
    en = json.load(open(a.en_json, encoding='utf-8'))
    elf = open(a.elf, 'rb').read()
    names, cars, base = names_from_program(elf, json.load(open(a.names_json, encoding='utf-8')))
    obj_afs = open(os.path.join(a.manga_dir, 'MG_OBJ.AFS'), 'rb').read()
    knj_afs = open(os.path.join(a.manga_dir, 'MG_KNJ.AFS'), 'rb').read()
    obj_tbl = open(os.path.join(a.manga_dir, 'MG_OBJ.TBL'), 'rb').read()
    knj_tbl = open(os.path.join(a.manga_dir, 'MG_KNJ.TBL'), 'rb').read()

    def tbl_names(tbl, n):
        return [tbl[o:tbl.index(b'\0', o)].decode() for o in (struct.unpack_from('<I', tbl, 4 * i)[0] for i in range(n))]

    obj_names = tbl_names(obj_tbl, len(afs_entries(obj_afs)))
    knj_names = tbl_names(knj_tbl, len(afs_entries(knj_afs)))
    only = set(x for x in a.only.split(',') if x)
    codes = Codes()
    report = {'missing': [], 'scenes': [], 'overflow': [], 'long': []}
    obj_files = []
    knj_files = [knj_afs[o:o + s] for o, s in afs_entries(knj_afs)]
    for i, (off, size) in enumerate(afs_entries(obj_afs)):
        data = obj_afs[off:off + size]
        name = obj_names[i]
        if only and name[:-4] not in only:
            obj_files.append(data)
            continue
        path = os.path.join(a.manga_dir, 'MG_OBJ', name)
        built = build_scene(path, en, codes, names, cars, report)
        if built is None:
            obj_files.append(data)
            continue
        new, page_name, entries_list = built
        obj_files.append(new)
        k = knj_names.index(page_name + '.PAC')
        _, _, _, old_list = page_list(data)
        knj_files[k] = build_page(knj_files[k], old_list, entries_list)
    if report['long']:
        print(f"{len(report['long'])} messages are too long for their box:", file=sys.stderr)
        for f, jp, e, n, why in report['long']:
            print(f'  {f} [{n}] {jp!r} -> {e!r}: {why}', file=sys.stderr)
    if report['missing']:
        miss = sorted(set(m for _, m in report['missing']))
        print(f'{len(miss)} messages have no English yet; their scenes stay Japanese:', file=sys.stderr)
        for s in sorted(set(f for f, _ in report['missing'])):
            print('  ', s, file=sys.stderr)
    for s, cells, banned in report['scenes']:
        print(f'{s}: {cells} cells on its page{f", {banned} rare pairs split" if banned else ""}')
    if report['overflow']:
        for f, need, have in report['overflow']:
            print(f'{f}: the English needs {need} bytes, the scene has {have}: shorten its lines (the scene stays Japanese)', file=sys.stderr)
    new_obj = bytearray(obj_afs)
    names_ptr_at, (names_off, names_size) = afs_names_ptr(obj_afs)
    for i, ((off, size), data) in enumerate(zip(afs_entries(obj_afs), obj_files)):
        if len(data) > size + (-size) % 2048:
            raise ValueError('a scene outgrew its sectors')
        new_obj[off:off + len(data)] = data
        struct.pack_into('<II', new_obj, 8 + 8 * i, off, len(data))
        struct.pack_into('<I', new_obj, names_off + 48 * i + 44, len(data))
    new_knj = bytearray(knj_afs)
    for (off, size), data in zip(afs_entries(knj_afs), knj_files):
        assert len(data) == size
        new_knj[off:off + size] = data
    os.makedirs(a.out_dir, exist_ok=True)
    ranges = []
    for lba, new_a, old_a in ((a.obj_lba, new_obj, obj_afs), (a.knj_lba, new_knj, knj_afs)):
        sec = 2048
        run = None
        for s0 in range(0, len(new_a), sec):
            if new_a[s0:s0 + sec] != old_a[s0:s0 + sec]:
                if run and run[1] == s0:
                    run[1] = s0 + sec
                else:
                    if run:
                        ranges.append((lba + run[0] // sec, bytes(new_a[run[0]:run[1]])))
                    run = [s0, s0 + sec]
        if run:
            ranges.append((lba + run[0] // sec, bytes(new_a[run[0]:run[1]])))
    write_disc_patch(os.path.join(a.out_dir, 'disc_patch.bin'), ranges)
    lines = name_patches(elf, base, SPEAKER_TABLE - base, names, lambda t: [codes.get(c) for c in name_cells(t)])
    lines += name_patches(elf, base, CAR_TABLE - base, cars, lambda t: [codes.get(c) for c in pair_cells(t)])
    open(os.path.join(a.out_dir, 'name_patches.txt'), 'w').write('\n'.join(lines) + '\n')
    json.dump({k: v.hex() for k, v in codes.of.items()}, open(os.path.join(a.out_dir, 'codes.json'), 'w'), indent=0)
    print(f'disc patch: {sum(len(d) for _, d in ranges) // 2048} sectors in {len(ranges)} ranges; {len(lines)} name patch words; '
          f'{len(codes.of)} cell codes')


if __name__ == '__main__':
    if sys.argv[1] == 'extract':
        cmd_extract(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == 'build':
        cmd_build(sys.argv[2:])
    elif sys.argv[1] == 'rekey':
        src = json.load(open(sys.argv[2], encoding='utf-8'))

        def rekey(table):  # nested tables ("speakers", "cars") keep their names; "_..." entries are notes
            out = {}
            for k, v in table.items():
                if isinstance(v, dict):
                    out[k] = rekey(v)
                else:
                    out[k if k.startswith('_') else text_key(k)] = v
            return out

        json.dump(rekey(src), open(sys.argv[3], 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
    else:
        print(__doc__)
