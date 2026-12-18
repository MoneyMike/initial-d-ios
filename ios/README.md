# Initial D Special Stage on iPhone, in English

This fork adds three things to ps2-native-recomp:

- **An iPhone build of the runner.** It has an on-screen pad, a UIKit surface for the WebGPU renderer and a 16:9 picture. iOS
  allows no code compiled at run time, so anything the build lacks runs in the interpreter and is noted in `misses.txt` for the
  next build. `ios/build.sh` links, signs and installs it.
- **`PS2_DISC_PATCH`.** The runner reads changed disc sectors from a patch file instead of the disc image. The image itself is
  never written.
- **An English translation of Initial D Special Stage (Japan, SLPM-65268):**
  - the menus and screens of the early story (57 textures)
  - all 3,032 story and rival dialogue boxes, with the speaker and car names
  - the 49 tuning-part names
  - the Save & Load screens and every memory-card message

## No game data in this repository

Nothing taken from the game is stored here: no disc image, no program, no textures and no Japanese text. The translation
tables hold only English, each line filed under a fingerprint of its Japanese (`manga.text_key`). When the tools build the
patch, they read the Japanese from your own disc and program and match the fingerprints.

Everything built from your disc stays on your computer:

- `games/initiald/`
- the disc patch and the English textures
- the app

Please don't share those files.

## What you need

- **The game:** your own copy of Initial D Special Stage (Japan, SLPM-65268) as a disc image.
- **A Mac with:**
  - Xcode
  - CMake, Ninja and bash 4 or newer (Homebrew)
  - Python 3 with Pillow and NumPy
- **An Apple developer account:**
  - a signing certificate
  - a provisioning profile that includes your iPhone
  - with a free account the app stops opening after 7 days, with a paid one after a year
- **Two libraries in `third_party/`:**
  - `wgpu-native-ios`: wgpu-native's `ios-aarch64` release, v29.0.1.1
  - `sdl2-ios`: SDL 2.32.10 built for iOS. Apply `ios/sdl2-uikit-scenes.patch` first, because the iOS 27 SDK needs the scene
    lifecycle. Then build and install it:
    ```bash
    cmake -S SDL2-2.32.10 -B sdl2-ios-build -G Ninja -DCMAKE_SYSTEM_NAME=iOS -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_OSX_DEPLOYMENT_TARGET=16.0 -DCMAKE_BUILD_TYPE=Release -DSDL_SHARED=OFF -DSDL_STATIC=ON -DSDL_TEST=OFF -DCMAKE_INSTALL_PREFIX="$PWD/sdl2-ios"
    ```
    ```bash
    ninja -C sdl2-ios-build install
    ```

## Building it

**1. Port the game.** How it works is in the main README. For the 16:9 picture, add PCSX2's widescreen patch for this disc,
`SLPM-65268_A62EBC2C.pnach` from PCSX2's patch collection. Leave both `--pnach` options out for 4:3.

```bash
scripts/port.sh initiald /path/to/your-disc.iso --native-only --pnach /path/to/SLPM-65268_A62EBC2C.pnach --pnach-section "Widescreen 16:9"
```

The night races (Myogi races 3 and 4) use vector-unit programs that only run there. Translate them too, or they run in the
interpreter and the races crawl (13-24 fps on an iPhone 15 Pro Max):

1. Play a night race once on the Mac with `PS2_VU_RECORD=games/initiald/vu1` set.
2. Translate the recordings:
   ```bash
   build/tools/vurecomp games/initiald/vu1 generated/initiald --vu0-dir games/initiald/vu0
   ```
3. Rebuild.

**2. Collect the menu textures.** The English menus are drawn over the game's own textures, so those come from your disc. Run
the game on the Mac with `PS2_TEX_DUMP=games/initiald/texdump` set (see "Texture dumping" in the main README) and visit the
screens once:

- the title and main menu
- a story race, with the pause menu, a replay and the results
- the tuning screen
- Save & Load

**3. Build the translation:**

```bash
python3 ios/translate/render.py games/initiald/texdump ios/translate/initiald-boxes.json ios/translate/initiald-en.json games/initiald/tl/en
```

```bash
bash ios/translate/build_manga.sh
```

`render.py` names any texture it has not seen yet; those screens stay Japanese. `build_manga.sh` reads the story scenes, part
lists and memory-card layouts from your disc and writes `games/initiald/tl/manga`.

**4. Build and install the app.** Copy `ios/local.env.example` to `ios/local.env` and fill in your team ID, signing identity,
profile and phone. `local.env` stays out of git. Then:

```bash
bash ios/build.sh initiald --widescreen --install --copy-disc
```

`--copy-disc` is only needed the first time: the disc stays in the app's Documents when you reinstall.

## Playing

- The app's settings are in `Documents/game/env.txt`, which you can open in the Files app.
- `PS2_DISC_PATCH=none` in `env.txt` turns the translation off.
- To save, go to **Save & Load** on the main menu, then **SAVE** and **SLOT 1**. The first time, the game offers to format the
  memory card: choose **YES**. After that, the game loads your save by itself when it starts.

## What is not translated yet

- **Later menus and banners.** The menu translation covers the screens up to the fourth story race. Later rival banners and
  other screens show Japanese until their textures are dumped and added to `initiald-en.json`.
- **The name-entry keyboard** is left as it is.

## Correcting a translation

`manga.py extract` lists every dialogue box from your disc. Keep a table keyed by the Japanese outside the repository, for
example in `games/initiald/tl/source/`. Then turn it into the repository's form:

```bash
python3 ios/translate/manga.py rekey <your table> ios/translate/initiald-manga-en.json
```

`parts.py` and the names table work the same way.

## Credits

The runtime is [ps2-native-recomp](https://github.com/exoteric33/ps2-native-recomp) by exoteric33, built on
[ps2-web-recomp](https://github.com/snuri00/ps2-web-recomp) by Samir Nuri (both MIT). Initial D and Initial D Special Stage
belong to their owners. This is a fan project and not affiliated with them.
