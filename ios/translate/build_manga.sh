#!/usr/bin/env bash
# Builds the English story and rival scenes, tuning-part names and memory-card screens of Initial D Special Stage into
# games/<name>/tl/manga (disc_patch.bin, name_patches.txt, textures/), which ios/build.sh puts in the app.
#
#   ios/translate/build_manga.sh [<checkout>] [<name>]      (defaults: $PS2_MAIN or this checkout, initiald; name the checkout that
#                                                            holds games/ when this runs from a worktree)
#
# The scene files and glyph pages are read from the game's own disc image (games/<name>/disc.iso) into a scratch folder; nothing on
# the disc image changes.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
MAIN="${1:-${PS2_MAIN:-$(cd "$here/../.." && pwd)}}"
NAME="${2:-initiald}"
GAME="$MAIN/games/$NAME"
WORK="$GAME/tl/manga-work"
OUT="$GAME/tl/manga"
mkdir -p "$WORK"
files=(CDVD/DATA/MANGA/MG_OBJ.AFS CDVD/DATA/MANGA/MG_OBJ.TBL CDVD/DATA/MANGA/MG_KNJ.AFS CDVD/DATA/MANGA/MG_KNJ.TBL
       CDVD/DATA/BINARY/CARPARTS.AFS CDVD/DATA/BINARY/CARPARTS.TBL CDVD/DATA/MODEL/TEXTURE.AFS CDVD/DATA/MODEL/TEXTURE.TBL
       CDVD/DATA/TSDATA/TSDATA.AFS)
python3 "$MAIN/scripts/disc.py" extract "$GAME/disc.iso" "$WORK" "${files[@]}" > /dev/null
lba() { python3 "$MAIN/scripts/disc.py" list "$GAME/disc.iso" | awk -v f="$1" '$4 == f { print $2 }'; }
OBJ_LBA=$(lba CDVD/DATA/MANGA/MG_OBJ.AFS)
KNJ_LBA=$(lba CDVD/DATA/MANGA/MG_KNJ.AFS)
python3 - "$WORK/CDVD/DATA/MANGA" << 'EOF'
import os, struct, sys
d = sys.argv[1]
for arc in ('MG_OBJ', 'MG_KNJ'):
    a = open(os.path.join(d, arc + '.AFS'), 'rb').read()
    t = open(os.path.join(d, arc + '.TBL'), 'rb').read()
    n = struct.unpack_from('<I', a, 4)[0]
    os.makedirs(os.path.join(d, arc), exist_ok=True)
    for i in range(n):
        o = struct.unpack_from('<I', t, 4 * i)[0]
        name = t[o:t.index(b'\0', o)].decode()
        off, size = struct.unpack_from('<II', a, 8 + 8 * i)
        open(os.path.join(d, arc, name), 'wb').write(a[off:off + size])
EOF
python3 "$here/manga.py" build "$WORK/CDVD/DATA/MANGA" "$here/$NAME-manga-en.json" "$here/$NAME-names.json" "$GAME/patched/$(ls "$GAME/patched" | head -1)" "$OUT" \
  --obj-lba "$OBJ_LBA" --knj-lba "$KNJ_LBA"
# the tuning-part names: their own patch, then its sector ranges after the scenes' and its memory patches after the names'
python3 "$here/parts.py" build "$WORK/CDVD/DATA/BINARY" "$WORK/CDVD/DATA/MODEL" "$here/$NAME-parts-en.json" "$GAME/patched/$(ls "$GAME/patched" | head -1)" "$WORK/parts" \
  --carparts-lba "$(lba CDVD/DATA/BINARY/CARPARTS.AFS)" --texture-lba "$(lba CDVD/DATA/MODEL/TEXTURE.AFS)"
tail -c +15 "$WORK/parts/parts_patch.bin" >> "$OUT/disc_patch.bin"   # past its 14-byte header: the records go on from the scenes'
cat "$WORK/parts/parts_patches.txt" >> "$OUT/name_patches.txt"
# the memory-card screens (Save & Load): two layout files rewritten in place, and three pictures for the app's textures
python3 "$here/memcard.py" build "$WORK/CDVD/DATA/TSDATA/TSDATA.AFS" "$GAME/texdump" "$here/$NAME-memcard-en.json" "$WORK/memcard" \
  --tsdata-lba "$(lba CDVD/DATA/TSDATA/TSDATA.AFS)"
tail -c +15 "$WORK/memcard/memcard_patch.bin" >> "$OUT/disc_patch.bin"
rm -rf "$OUT/textures" && cp -R "$WORK/memcard/textures" "$OUT/textures"
echo "English scenes, part names and memory-card screens in $OUT"
