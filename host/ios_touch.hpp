#pragma once

// The on-screen pad of the iOS build (host/ios_touch.mm): a UIKit view over the game's picture with a D-pad, a left stick, the four
// face buttons, L1/L2/R1/R2, Select and Start. It is read once per poll by window.cpp's poll_port for the first controller port, and
// hides itself while a game controller is connected. Everything runs on the main thread (SDL's window thread on iOS).

#include <cstdint>

struct SDL_Window;

namespace ios_touch {

// Puts the pad over the window's view (after the Metal view, so it is on top). Safe to call again: the second call does nothing.
void install(SDL_Window *window);

// Shows or hides the pad (hidden while a game controller is connected).
void set_visible(bool on);

// Adds the buttons the fingers hold to `pressed` (the runtime's bit layout: select l3 r3 start up right down left l2 r2 l1 r1
// triangle circle cross square, bit 0 first) and sets the left stick when a finger pushes it and the keyboard did not.
void read(std::uint16_t &pressed, std::uint8_t &lx, std::uint8_t &ly);

// The phone's thermal state (NSProcessInfo): 0 nominal, 1 fair, 2 serious, 3 critical. From serious on iOS slows the GPU.
int thermal_state();

}  // namespace ios_touch
