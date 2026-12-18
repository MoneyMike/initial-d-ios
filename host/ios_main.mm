// The iOS app's entry point. SDL2's UIKit main (libSDL2main) starts the app and calls SDL_main, which this file defines (SDL_main.h
// renames main). There is no command line on iOS, so the runner's arguments are made here:
//   the disc:      Documents/disc.iso (copy it in with Finder's file sharing or `devicectl device copy to`), else any .iso in Documents,
//                  else disc.iso inside the app
//   the game dir:  Documents/game (memory card, quick saves, keys.ini, misses.txt, log.txt)
// The runner itself (host/main.cpp) is compiled with main renamed to ps2run_main.

#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>

#include <SDL.h>
#include <SDL_main.h>

#include <cstdio>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

int ps2run_main(int argc, char **argv);

// Apps built with the iOS 27 SDK must use the scene life cycle or they do not launch (Info.plist's UIApplicationSceneManifest names
// this class). It has nothing to do: SDL makes its window on the scene (ios/sdl2-uikit-scenes.patch).
@interface PS2SceneDelegate : UIResponder <UIWindowSceneDelegate>
@property(strong, nonatomic) UIWindow *window;
@end
@implementation PS2SceneDelegate
@end

// SDL_main runs right after launch, before the scene may be connected: run the main loop until it is, so SDL's window gets it.
static void wait_for_scene() {
    for (int i = 0; i < 200; ++i) {
        for (UIScene *scene in UIApplication.sharedApplication.connectedScenes)
            if ([scene isKindOfClass:UIWindowScene.class]) return;
        [NSRunLoop.currentRunLoop runMode:NSDefaultRunLoopMode beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.025]];
    }
}

static std::string find_disc(NSString *docs) {
    NSFileManager *fm = NSFileManager.defaultManager;
    NSString *named = [docs stringByAppendingPathComponent:@"disc.iso"];
    if ([fm fileExistsAtPath:named]) return named.UTF8String;
    for (NSString *f in [fm contentsOfDirectoryAtPath:docs error:nil])
        if ([f.pathExtension.lowercaseString isEqualToString:@"iso"]) return [docs stringByAppendingPathComponent:f].UTF8String;
    NSString *bundled = [NSBundle.mainBundle pathForResource:@"disc" ofType:@"iso"];
    return bundled ? bundled.UTF8String : std::string();
}

int main(int, char *[]) {
    @autoreleasepool {
        NSString *docs = NSSearchPathForDirectoriesInDomains(NSDocumentDirectory, NSUserDomainMask, YES).firstObject;
        const std::string d = docs.UTF8String, game = d + "/game";
        mkdir(game.c_str(), 0755);
        chdir(game.c_str());
        // the log of this run (and the one before), readable with the Files app or devicectl
        rename((game + "/log.txt").c_str(), (game + "/log-previous.txt").c_str());
        if (std::freopen((game + "/log.txt").c_str(), "w", stderr)) std::setvbuf(stderr, nullptr, _IOLBF, 0);
        std::fprintf(stderr, "[ios] documents %s\n", d.c_str());
        // the runner's PS2_ switches have no shell to come from: Documents/game/env.txt holds KEY=VALUE lines (# starts a comment).
        // PS2_IOS_ARGS: more of the runner's arguments, separated by spaces (e.g. --press 300:start for a scripted test).
        if (std::FILE *env = std::fopen((game + "/env.txt").c_str(), "r")) {
            char line[16384];
            while (std::fgets(line, sizeof line, env)) {
                std::string s(line);
                while (!s.empty() && (s.back() == '\n' || s.back() == '\r' || s.back() == ' ')) s.pop_back();
                const std::size_t eq = s.find('=');
                if (s.empty() || s[0] == '#' || eq == std::string::npos) continue;
                setenv(s.substr(0, eq).c_str(), s.substr(eq + 1).c_str(), 1);
                std::fprintf(stderr, "[ios] env.txt: %s\n", s.c_str());
            }
            std::fclose(env);
        }
        // The console's own resolution, enlarged by the Sharp + smooth edges look: on an iPhone 15 Pro Max (A17 Pro) a race holds 60 fps
        // at 1x, but drew 35-44 fps at 2x and 10-13 fps at 3x (the GPU is the limit; menus and films hold 60 at 2x and 3x).
        // env.txt's PS2_SCALE=2 or 3 asks for more on a faster phone.
        setenv("PS2_SCALE", "1", 0);
        // English menus and other picture replacements shipped in the app (ios/build.sh --textures)
        if (NSString *tex = [NSBundle.mainBundle pathForResource:@"textures" ofType:nil]) setenv("PS2_TEX_OVERRIDES", tex.UTF8String, 0);
        // translated disc files shipped in the app (ios/translate/manga.py): read instead of the disc's own sectors; env.txt's
        // PS2_DISC_PATCH=none leaves the disc as it is
        if (NSString *patch = [NSBundle.mainBundle pathForResource:@"disc_patch" ofType:@"bin"]) setenv("PS2_DISC_PATCH", patch.UTF8String, 0);
        if (const char *p = getenv("PS2_DISC_PATCH"); p && std::string(p) == "none") unsetenv("PS2_DISC_PATCH");
        wait_for_scene();
        std::fprintf(stderr, "[ios] scenes connected: %lu\n", static_cast<unsigned long>(UIApplication.sharedApplication.connectedScenes.count));

        const std::string disc = find_disc(docs);
        if (disc.empty()) {
            SDL_ShowSimpleMessageBox(SDL_MESSAGEBOX_ERROR, "No disc",
                                     "Put the game's disc image (disc.iso) into this app's Documents folder: on the Mac, Finder > your iPhone > "
                                     "Files, or `xcrun devicectl device copy to`.",
                                     nullptr);
            return 1;
        }
        std::fprintf(stderr, "[ios] disc %s\n", disc.c_str());
        std::vector<std::string> args = {"ps2run"};
        // a game ported with patches (port.sh --pnach): the patched program the code was translated from, the patches written into
        // memory, and the 16:9 picture when the patches are a widescreen one (ios/build.sh puts these in the app)
        NSString *res = NSBundle.mainBundle.resourcePath;
        NSString *elf = [res stringByAppendingPathComponent:@"boot.elf"], *patches = [res stringByAppendingPathComponent:@"patches.txt"];
        if ([NSFileManager.defaultManager fileExistsAtPath:elf]) args.push_back(elf.UTF8String);
        args.insert(args.end(), {"--disc", disc, "--window", "--game-dir", game, "--memcard", game + "/memcard.ps2", "--misses", game + "/misses.txt"});
        if ([NSFileManager.defaultManager fileExistsAtPath:patches]) args.insert(args.end(), {"--patches", patches.UTF8String});
        if ([NSFileManager.defaultManager fileExistsAtPath:[res stringByAppendingPathComponent:@"widescreen"]] && !getenv("PS2_IOS_4x3")) args.push_back("--widescreen");
        if (const char *extra = getenv("PS2_IOS_ARGS")) {
            std::string word;
            for (const char *p = extra;; ++p) {
                if (*p == ' ' || *p == '\0') {
                    if (!word.empty()) args.push_back(word);
                    word.clear();
                    if (*p == '\0') break;
                } else {
                    word += *p;
                }
            }
        }
        std::vector<char *> argv;
        for (std::string &a : args) argv.push_back(a.data());
        argv.push_back(nullptr);
        return ps2run_main(static_cast<int>(args.size()), argv.data());
    }
}
