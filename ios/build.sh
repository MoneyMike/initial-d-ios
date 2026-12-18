#!/usr/bin/env bash
# Builds the iOS app of a game that scripts/port.sh already ported, signs it, and optionally installs it on a phone.
#
#   ios/build.sh <name> [--widescreen] [--install] [--copy-disc] [--launch]
#
# --widescreen  show the picture 16:9 (for a game ported with a widescreen patch: port.sh --pnach ... --widescreen)
#
# --install    installs the app on the device (PS2_IOS_DEVICE, a UDID from `xcrun devicectl list devices`)
# --copy-disc  copies games/<name>/disc.iso into the app's Documents as disc.iso (once is enough: it stays when the app is reinstalled)
# --launch     starts the app (the phone must be unlocked)
#
# Needs: the game's generated code (port.sh), third_party/wgpu-native-ios (wgpu-native's ios-aarch64 release) and third_party/sdl2-ios
# (SDL2 built for iOS, see ios/README.md). PS2_MAIN names the checkout that holds games/, generated/ and third_party/ when this
# script runs from a worktree. Signing: PS2_IOS_IDENTITY (a codesigning identity's SHA-1), PS2_IOS_PROFILE (a .mobileprovision whose
# app id covers PS2_IOS_BUNDLE), PS2_IOS_TEAM. Your own values go in ios/local.env (KEY=VALUE lines, kept out of git; the environment
# wins over it); see ios/README.md.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/.." && pwd)
MAIN=${PS2_MAIN:-$ROOT}
[ $# -ge 1 ] || { sed -n '2,15p' "$0"; exit 2; }
name=$1; shift
install=0; copy=0; launch=0; wide=0
for a in "$@"; do
  case "$a" in --install) install=1 ;; --copy-disc) copy=1 ;; --launch) launch=1 ;; --widescreen) wide=1 ;;
    *) echo "unknown option $a" >&2; exit 2 ;; esac
done

if [ -f "$HERE/local.env" ]; then  # read as data, not run
  while IFS='=' read -r k v; do
    case "$k" in ''|\#*) continue ;; esac
    [ -n "${!k:-}" ] || export "$k=$v"
  done < "$HERE/local.env"
fi
need() { echo "set $1 ($2) in ios/local.env or the environment: see ios/README.md" >&2; exit 1; }
TEAM=${PS2_IOS_TEAM:-}; [ -n "$TEAM" ] || need PS2_IOS_TEAM "your Apple team ID"
BUNDLE=${PS2_IOS_BUNDLE:-${PS2_IOS_BUNDLE_PREFIX:-com.example.ps2}.$name}
TITLE=${PS2_IOS_TITLE:-$name}
IDENTITY=${PS2_IOS_IDENTITY:-}; [ -n "$IDENTITY" ] || need PS2_IOS_IDENTITY "the SHA-1 of your signing identity: security find-identity -v -p codesigning"
PROFILE=${PS2_IOS_PROFILE:-}; [ -f "$PROFILE" ] || need PS2_IOS_PROFILE "the path of a .mobileprovision for the bundle id"
DEVICE=${PS2_IOS_DEVICE:-}
[ -n "$DEVICE" ] || [ "$install$copy$launch" = 000 ] || need PS2_IOS_DEVICE "your phone's UDID: xcrun devicectl list devices"
SDL=$MAIN/third_party/sdl2-ios
WGPU=$MAIN/third_party/wgpu-native-ios
GEN=$MAIN/generated/$name
GAME=$MAIN/games/$name
B=$ROOT/build/ios-$name
APP=$B/$name.app
EXE=PS2Game

[ -d "$GEN" ] || { echo "no generated code in $GEN: run scripts/port.sh $name <disc> --native-only first" >&2; exit 1; }
[ -f "$WGPU/lib/libwgpu_native.a" ] || { echo "no wgpu-native for iOS in $WGPU" >&2; exit 1; }
[ -f "$SDL/lib/libSDL2.a" ] || { echo "no SDL2 for iOS in $SDL" >&2; exit 1; }

echo "== libraries (runtime, game code, host)"
cmake -S "$ROOT" -B "$B/cmake" -G Ninja -DCMAKE_SYSTEM_NAME=iOS -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_OSX_DEPLOYMENT_TARGET=16.0 \
  -DCMAKE_BUILD_TYPE=Release -DPS2_WGPU_DIR="$WGPU" -DSDL2_DIR="$SDL/lib/cmake/SDL2" -DPS2_GENERATED="$GEN" > "$B.configure.log" 2>&1 \
  || { tail -20 "$B.configure.log" >&2; exit 1; }
ninja -C "$B/cmake" ps2host > "$B.ninja.log" 2>&1 || { grep -E 'error|FAILED' -A3 "$B.ninja.log" | head -40 >&2; exit 1; }

echo "== app"
rm -rf "$APP"; mkdir -p "$APP"
xcrun -sdk iphoneos clang++ -arch arm64 -miphoneos-version-min=16.0 -std=c++20 -fobjc-arc -O2 -I"$SDL/include/SDL2" \
  "$ROOT/host/ios_main.mm" "$B/cmake/libps2host.a" "$B/cmake/libps2game.a" "$B/cmake/libps2runtime.a" "$WGPU/lib/libwgpu_native.a" \
  "$SDL/lib/libSDL2main.a" "$SDL/lib/libSDL2.a" \
  -framework Metal -framework QuartzCore -framework Foundation -framework CoreFoundation -framework IOSurface -framework UIKit \
  -framework CoreVideo -framework CoreAudio -framework AudioToolbox -framework AVFoundation -framework CoreBluetooth -framework CoreGraphics \
  -framework CoreMotion -framework OpenGLES -weak_framework GameController -weak_framework CoreHaptics -lobjc -liconv \
  -o "$APP/$EXE"

# the icon: the game's own title picture from the exploring run when there is one (games/<name>/shots), else none
icons=""
for shot in "$GAME/shots/frame_03600.ppm" "$GAME/shots/frame_03300.ppm"; do
  [ -f "$shot" ] || continue
  if python3 - "$shot" "$APP" << 'EOF'
import sys
from PIL import Image
shot, app = sys.argv[1], sys.argv[2]
im = Image.open(shot).convert("RGB")
# the bright part of the picture (the title), with a margin, on a black square
box = im.convert("L").point(lambda v: 255 if v > 40 else 0).getbbox() or (0, 0, im.width, im.height)
part = im.crop(box)
side = int(max(part.size) * 1.12)
sq = Image.new("RGB", (side, side), (0, 0, 0))
sq.paste(part, ((side - part.width) // 2, (side - part.height) // 2))
for px, n in ((120, "AppIcon60x60@2x.png"), (180, "AppIcon60x60@3x.png"), (152, "AppIcon76x76@2x.png"), (167, "AppIcon83.5x83.5@2x.png")):
    sq.resize((px, px), Image.LANCZOS).save(f"{app}/{n}")
EOF
  then icons=1; fi
  break
done
icon_plist=""
[ -z "$icons" ] || icon_plist="<key>CFBundleIcons</key><dict><key>CFBundlePrimaryIcon</key><dict><key>CFBundleIconFiles</key><array><string>AppIcon60x60</string></array></dict></dict>
<key>CFBundleIcons~ipad</key><dict><key>CFBundlePrimaryIcon</key><dict><key>CFBundleIconFiles</key><array><string>AppIcon60x60</string><string>AppIcon76x76</string><string>AppIcon83.5x83.5</string></array></dict></dict>"

sdk=$(xcrun -sdk iphoneos --show-sdk-version)
cat > "$APP/Info.plist" << EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>$EXE</string>
<key>CFBundleIdentifier</key><string>$BUNDLE</string>
<key>CFBundleName</key><string>$TITLE</string>
<key>CFBundleDisplayName</key><string>$TITLE</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>CFBundleVersion</key><string>$(date +%Y%m%d%H%M)</string>
<key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
<key>CFBundleSupportedPlatforms</key><array><string>iPhoneOS</string></array>
<key>DTPlatformName</key><string>iphoneos</string>
<key>DTSDKName</key><string>iphoneos$sdk</string>
<key>MinimumOSVersion</key><string>16.0</string>
<key>UIDeviceFamily</key><array><integer>1</integer><integer>2</integer></array>
<key>UIRequiredDeviceCapabilities</key><array><string>arm64</string><string>metal</string></array>
<key>UILaunchScreen</key><dict><key>UIColorName</key><string></string></dict>
<key>UIApplicationSceneManifest</key><dict>
  <key>UIApplicationSupportsMultipleScenes</key><false/>
  <key>UISceneConfigurations</key><dict><key>UIWindowSceneSessionRoleApplication</key><array><dict>
    <key>UISceneConfigurationName</key><string>Default</string>
    <key>UISceneDelegateClassName</key><string>PS2SceneDelegate</string>
  </dict></array></dict>
</dict>
<key>UIStatusBarHidden</key><true/>
<key>UIViewControllerBasedStatusBarAppearance</key><false/>
<key>UISupportedInterfaceOrientations</key><array><string>UIInterfaceOrientationLandscapeLeft</string><string>UIInterfaceOrientationLandscapeRight</string></array>
<key>UISupportedInterfaceOrientations~ipad</key><array><string>UIInterfaceOrientationLandscapeLeft</string><string>UIInterfaceOrientationLandscapeRight</string></array>
<key>UIFileSharingEnabled</key><true/>
<key>LSSupportsOpeningDocumentsInPlace</key><true/>
<key>GCSupportsControllerUserInteraction</key><true/>
<key>GCSupportedGameControllers</key><array><dict><key>ProfileName</key><string>ExtendedGamepad</string></dict></array>
$icon_plist
</dict></plist>
EOF
plutil -lint "$APP/Info.plist" > /dev/null

# picture replacements (English menus, ios/translate/): PS2_IOS_TEXTURES, else games/<name>/tl/en when it exists; the app points
# PS2_TEX_OVERRIDES at them (host/ios_main.mm)
# a game ported with patches: the patched program its code was translated from, and the patches written into memory
if [ -d "$GAME/patched" ] && [ -f "$GAME/patches.txt" ]; then
  cp "$(find "$GAME/patched" -type f | head -1)" "$APP/boot.elf"
  cp "$GAME/patches.txt" "$APP/patches.txt"
  echo "patched program and $(wc -l < "$GAME/patches.txt" | tr -d " ") patches"
fi
[ "$wide" = 0 ] || { : > "$APP/widescreen"; echo "16:9 picture"; }

TEXTURES=${PS2_IOS_TEXTURES:-$GAME/tl/en}
if [ -f "$TEXTURES/textures_index.tsv" ]; then
  mkdir -p "$APP/textures" && cp "$TEXTURES"/*.png "$TEXTURES/textures_index.tsv" "$APP/textures/"
  echo "textures: $(ls "$APP/textures" | grep -c png) replacements from $TEXTURES"
fi
# the memory-card screens' pictures (ios/translate/memcard.py, built with the disc patch below): added to the same index
MORE=${PS2_IOS_DISC_PATCH:-$GAME/tl/manga}/textures
if [ -f "$MORE/textures_index.tsv" ]; then
  mkdir -p "$APP/textures" && cp "$MORE"/*.png "$APP/textures/"
  [ -f "$APP/textures/textures_index.tsv" ] || head -1 "$MORE/textures_index.tsv" > "$APP/textures/textures_index.tsv"
  grep -v '^#' "$MORE/textures_index.tsv" >> "$APP/textures/textures_index.tsv"
  echo "textures: $(grep -vc '^#' "$MORE/textures_index.tsv") more from $MORE"
fi

# translated disc files (ios/translate/manga.py): sectors the runner reads instead of the image's (PS2_DISC_PATCH, set by
# host/ios_main.mm), and the memory patches that go with them, added to the game's own
DISC_PATCH=${PS2_IOS_DISC_PATCH:-$GAME/tl/manga}
if [ -f "$DISC_PATCH/disc_patch.bin" ]; then
  cp "$DISC_PATCH/disc_patch.bin" "$APP/disc_patch.bin"
  if [ -f "$DISC_PATCH/name_patches.txt" ]; then
    [ -f "$APP/patches.txt" ] || : > "$APP/patches.txt"
    cat "$DISC_PATCH/name_patches.txt" >> "$APP/patches.txt"
  fi
  echo "disc patch: $(( $(wc -c < "$DISC_PATCH/disc_patch.bin") / 2048 )) sectors from $DISC_PATCH"
fi

echo "== signing"
cp "$PROFILE" "$APP/embedded.mobileprovision"
cat > "$B/entitlements.plist" << EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>application-identifier</key><string>$TEAM.$BUNDLE</string>
<key>com.apple.developer.team-identifier</key><string>$TEAM</string>
<key>get-task-allow</key><true/>
</dict></plist>
EOF
codesign --force --sign "$IDENTITY" --entitlements "$B/entitlements.plist" --timestamp=none "$APP"
codesign --verify --strict "$APP"
echo "$APP ($(du -sh "$APP" | cut -f1))"

if [ "$install" = 1 ]; then
  echo "== installing on $DEVICE"
  xcrun devicectl device install app --device "$DEVICE" "$APP" | tail -3
fi
if [ "$copy" = 1 ]; then
  echo "== copying the disc into the app's Documents (a few minutes)"
  xcrun devicectl device copy to --device "$DEVICE" --domain-type appDataContainer --domain-identifier "$BUNDLE" \
    --source "$GAME/disc.iso" --destination Documents/disc.iso | tail -3
fi
if [ "$launch" = 1 ]; then
  echo "== launching"
  xcrun devicectl device process launch --device "$DEVICE" "$BUNDLE" | tail -2
fi
