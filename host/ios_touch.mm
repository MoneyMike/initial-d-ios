// The on-screen pad of the iOS build: see ios_touch.hpp.

#import <UIKit/UIKit.h>

#include "ios_touch.hpp"

#include <SDL.h>
#include <SDL_syswm.h>

#include <algorithm>
#include <atomic>
#include <cmath>

namespace {

// the runtime's button bits (window.cpp's kNames order)
enum : std::uint16_t {
    kSelect = 1u << 0, kStart = 1u << 3, kUp = 1u << 4, kRight = 1u << 5, kDown = 1u << 6, kLeft = 1u << 7,
    kL2 = 1u << 8, kR2 = 1u << 9, kL1 = 1u << 10, kR1 = 1u << 11, kTriangle = 1u << 12, kCircle = 1u << 13, kCross = 1u << 14, kSquare = 1u << 15,
};

std::atomic<std::uint16_t> g_buttons{0};
std::atomic<bool> g_stick_on{false};
std::atomic<int> g_stick_x{0x80}, g_stick_y{0x80};

CGFloat dist(CGPoint a, CGPoint b) { return std::hypot(a.x - b.x, a.y - b.y); }

struct PadRound {
    std::uint16_t bit;
    CGPoint c;
    CGFloat r;
};
struct PadRect {
    std::uint16_t bit;
    CGRect f;
};

}  // namespace

@interface PS2PadView : UIView
@end

@implementation PS2PadView {
    // geometry, made again by layoutSubviews
    CGPoint _dpadC;
    CGFloat _dpadR;
    CGPoint _stickC;
    CGFloat _stickR;
    PadRound _face[4];
    PadRect _rects[6];  // L1 L2 R1 R2 Select Start
    // drawing
    NSMutableArray<CAShapeLayer *> *_layers;  // one per control, in the order of _bitsOfLayer
    std::uint16_t _bitsOfLayer[16];
    CAShapeLayer *_dpadArms[4];               // up right down left
    CAShapeLayer *_knob;
    // the finger on the stick
    UITouch *_stickTouch;
}

- (instancetype)initWithFrame:(CGRect)frame {
    if ((self = [super initWithFrame:frame])) {
        self.multipleTouchEnabled = YES;
        self.backgroundColor = UIColor.clearColor;
        self.autoresizingMask = UIViewAutoresizingFlexibleWidth | UIViewAutoresizingFlexibleHeight;
        _layers = [NSMutableArray array];
    }
    return self;
}

static UIColor *fillOff() { return [UIColor colorWithWhite:1.0 alpha:0.10]; }
static UIColor *fillOn() { return [UIColor colorWithWhite:1.0 alpha:0.42]; }
static UIColor *stroke() { return [UIColor colorWithWhite:1.0 alpha:0.45]; }

- (CAShapeLayer *)shape:(UIBezierPath *)path {
    CAShapeLayer *l = [CAShapeLayer layer];
    l.path = path.CGPath;
    l.fillColor = fillOff().CGColor;
    l.strokeColor = stroke().CGColor;
    l.lineWidth = 1.5;
    [self.layer addSublayer:l];
    return l;
}

- (void)label:(NSString *)text at:(CGPoint)c size:(CGFloat)size color:(UIColor *)color {
    CATextLayer *t = [CATextLayer layer];
    t.string = text;
    t.fontSize = size;
    t.font = (__bridge CFTypeRef)[UIFont boldSystemFontOfSize:size];  // the font itself: a ".SF" name falls back to Times
    t.foregroundColor = color.CGColor;
    t.alignmentMode = kCAAlignmentCenter;
    t.contentsScale = UIScreen.mainScreen.scale;
    const CGFloat w = std::max<CGFloat>(size * 3, size * 0.75 * text.length);  // wide enough for SELECT and START
    t.frame = CGRectMake(c.x - w / 2, c.y - size * 0.62, w, size * 1.3);
    [self.layer addSublayer:t];
}

- (void)layoutSubviews {
    [super layoutSubviews];
    for (CALayer *l in [self.layer.sublayers copy]) [l removeFromSuperlayer];
    [_layers removeAllObjects];

    const CGSize s = self.bounds.size;
    const UIEdgeInsets in = self.safeAreaInsets;
    const CGFloat u = std::clamp<CGFloat>(s.height / 430.0, 0.75, 1.4);
    const CGFloat left = in.left + 8 * u, right = s.width - in.right - 8 * u;

    // left: L2 L1 on top, the D-pad, the stick at the bottom
    _rects[1] = {kL2, CGRectMake(left, 12 * u, 112 * u, 40 * u)};
    _rects[0] = {kL1, CGRectMake(left, 58 * u, 112 * u, 40 * u)};
    _dpadC = CGPointMake(left + 82 * u, 178 * u);
    _dpadR = 64 * u;
    _stickC = CGPointMake(left + 82 * u, s.height - 88 * u);
    _stickR = 60 * u;
    // right: R2 R1 on top, the face buttons below
    _rects[3] = {kR2, CGRectMake(right - 112 * u, 12 * u, 112 * u, 40 * u)};
    _rects[2] = {kR1, CGRectMake(right - 112 * u, 58 * u, 112 * u, 40 * u)};
    const CGPoint fc = CGPointMake(right - 88 * u, s.height - 150 * u);
    const CGFloat off = 56 * u, br = 29 * u;
    _face[0] = {kTriangle, CGPointMake(fc.x, fc.y - off), br};
    _face[1] = {kCircle, CGPointMake(fc.x + off, fc.y), br};
    _face[2] = {kCross, CGPointMake(fc.x, fc.y + off), br};
    _face[3] = {kSquare, CGPointMake(fc.x - off, fc.y), br};
    // Select and Start at the bottom middle
    _rects[4] = {kSelect, CGRectMake(s.width / 2 - 86 * u, s.height - 38 * u, 72 * u, 28 * u)};
    _rects[5] = {kStart, CGRectMake(s.width / 2 + 14 * u, s.height - 38 * u, 72 * u, 28 * u)};

    int n = 0;
    static NSString *const kRectNames[6] = {@"L1", @"L2", @"R1", @"R2", @"SELECT", @"START"};
    for (int i = 0; i < 6; ++i) {
        const CGFloat radius = i < 4 ? 10 * u : 14 * u;
        [_layers addObject:[self shape:[UIBezierPath bezierPathWithRoundedRect:_rects[i].f cornerRadius:radius]]];
        _bitsOfLayer[n++] = _rects[i].bit;
        const CGRect f = _rects[i].f;
        [self label:kRectNames[i] at:CGPointMake(CGRectGetMidX(f), CGRectGetMidY(f)) size:(i < 4 ? 17 : 11) * u
              color:[UIColor colorWithWhite:1.0 alpha:0.85]];
    }
    static NSString *const kFaceNames[4] = {@"△", @"○", @"✕", @"□"};
    UIColor *const kFaceColors[4] = {
        [UIColor colorWithRed:0.35 green:0.85 blue:0.70 alpha:0.95], [UIColor colorWithRed:1.00 green:0.45 blue:0.45 alpha:0.95],
        [UIColor colorWithRed:0.55 green:0.70 blue:1.00 alpha:0.95], [UIColor colorWithRed:0.95 green:0.60 blue:0.88 alpha:0.95]};
    for (int i = 0; i < 4; ++i) {
        const PadRound &b = _face[i];
        [_layers addObject:[self shape:[UIBezierPath bezierPathWithArcCenter:b.c radius:b.r startAngle:0 endAngle:2 * M_PI clockwise:YES]]];
        _bitsOfLayer[n++] = b.bit;
        [self label:kFaceNames[i] at:b.c size:26 * u color:kFaceColors[i]];
    }
    // the D-pad: four arms
    const CGFloat arm = _dpadR * 0.62, w = _dpadR * 0.66;
    const CGRect arms[4] = {
        CGRectMake(_dpadC.x - w / 2, _dpadC.y - _dpadR, w, arm), CGRectMake(_dpadC.x + _dpadR - arm, _dpadC.y - w / 2, arm, w),
        CGRectMake(_dpadC.x - w / 2, _dpadC.y + _dpadR - arm, w, arm), CGRectMake(_dpadC.x - _dpadR, _dpadC.y - w / 2, arm, w)};
    static NSString *const kArrows[4] = {@"▲", @"▶", @"▼", @"◀"};
    for (int i = 0; i < 4; ++i) {
        _dpadArms[i] = [self shape:[UIBezierPath bezierPathWithRoundedRect:arms[i] cornerRadius:6 * u]];
        [self label:kArrows[i] at:CGPointMake(CGRectGetMidX(arms[i]), CGRectGetMidY(arms[i])) size:13 * u color:[UIColor colorWithWhite:1.0 alpha:0.7]];
    }
    // the stick: a ring and a knob
    CAShapeLayer *ring = [self shape:[UIBezierPath bezierPathWithArcCenter:_stickC radius:_stickR startAngle:0 endAngle:2 * M_PI clockwise:YES]];
    ring.fillColor = [UIColor colorWithWhite:1.0 alpha:0.05].CGColor;
    _knob = [self shape:[UIBezierPath bezierPathWithArcCenter:CGPointZero radius:_stickR * 0.42 startAngle:0 endAngle:2 * M_PI clockwise:YES]];
    _knob.position = _stickC;
    [self paint:g_buttons.load()];
}

// the buttons a finger at p holds (the stick aside)
- (std::uint16_t)bitsAt:(CGPoint)p {
    // D-pad: the arm(s) the finger points to, diagonals when it is between two
    const CGFloat dx = p.x - _dpadC.x, dy = p.y - _dpadC.y;
    if (std::hypot(dx, dy) <= _dpadR * 1.3) {
        const CGFloat ax = std::fabs(dx), ay = std::fabs(dy), dead = _dpadR * 0.22;
        std::uint16_t bits = 0;
        if (std::max(ax, ay) < dead) return 0;
        const bool horizontal = ax > ay * 0.45, vertical = ay > ax * 0.45;
        if (horizontal) bits |= dx < 0 ? kLeft : kRight;
        if (vertical) bits |= dy < 0 ? kUp : kDown;
        return bits;
    }
    for (const PadRect &r : _rects)
        if (CGRectContainsPoint(CGRectInset(r.f, -10, -10), p)) return r.bit;
    // face buttons: the nearest one within reach
    int best = -1;
    CGFloat best_d = 0;
    for (int i = 0; i < 4; ++i) {
        const CGFloat d = dist(p, _face[i].c);
        if (d <= _face[i].r * 1.5 && (best < 0 || d < best_d)) best = i, best_d = d;
    }
    return best >= 0 ? _face[best].bit : 0;
}

- (void)paint:(std::uint16_t)bits {
    [CATransaction begin];
    [CATransaction setDisableActions:YES];
    for (NSUInteger i = 0; i < _layers.count; ++i) _layers[i].fillColor = (bits & _bitsOfLayer[i] ? fillOn() : fillOff()).CGColor;
    const std::uint16_t dirs[4] = {kUp, kRight, kDown, kLeft};
    for (int i = 0; i < 4; ++i)
        if (_dpadArms[i]) _dpadArms[i].fillColor = (bits & dirs[i] ? fillOn() : fillOff()).CGColor;
    if (_knob) {
        const CGFloat x = (g_stick_x.load() - 128) / 127.0, y = (g_stick_y.load() - 128) / 127.0;
        _knob.position = CGPointMake(_stickC.x + x * _stickR, _stickC.y + y * _stickR);
        _knob.fillColor = (g_stick_on.load() ? fillOn() : [UIColor colorWithWhite:1.0 alpha:0.22]).CGColor;
    }
    [CATransaction commit];
}

- (void)update:(UIEvent *)event {
    std::uint16_t bits = 0;
    bool stick = false;
    for (UITouch *t in event.allTouches) {
        if (t.view != self) continue;
        const bool gone = t.phase == UITouchPhaseEnded || t.phase == UITouchPhaseCancelled;
        if (gone) {
            if (t == _stickTouch) _stickTouch = nil;
            continue;
        }
        const CGPoint p = [t locationInView:self];
        if (t == _stickTouch || (!_stickTouch && t.phase == UITouchPhaseBegan && dist(p, _stickC) <= _stickR * 1.4)) {
            _stickTouch = t;
            CGFloat x = (p.x - _stickC.x) / _stickR, y = (p.y - _stickC.y) / _stickR;
            const CGFloat len = std::hypot(x, y);
            if (len > 1) x /= len, y /= len;
            g_stick_x.store(std::clamp(static_cast<int>(std::lround(128 + x * 127)), 0, 255));
            g_stick_y.store(std::clamp(static_cast<int>(std::lround(128 + y * 127)), 0, 255));
            stick = true;
            continue;
        }
        bits |= [self bitsAt:p];
    }
    if (!stick) g_stick_x.store(0x80), g_stick_y.store(0x80);
    g_stick_on.store(stick);
    g_buttons.store(bits);
    [self paint:bits];
}

- (void)touchesBegan:(NSSet<UITouch *> *)touches withEvent:(UIEvent *)event { [self update:event]; }
- (void)touchesMoved:(NSSet<UITouch *> *)touches withEvent:(UIEvent *)event { [self update:event]; }
- (void)touchesEnded:(NSSet<UITouch *> *)touches withEvent:(UIEvent *)event { [self update:event]; }
- (void)touchesCancelled:(NSSet<UITouch *> *)touches withEvent:(UIEvent *)event { [self update:event]; }

@end

namespace ios_touch {

namespace {
PS2PadView *g_view = nil;
}

void install(SDL_Window *window) {
    if (g_view) return;
    SDL_SysWMinfo info;
    SDL_VERSION(&info.version);
    if (!SDL_GetWindowWMInfo(window, &info) || info.subsystem != SDL_SYSWM_UIKIT) return;
    UIView *root = info.info.uikit.window.rootViewController.view;
    if (!root) return;
    g_view = [[PS2PadView alloc] initWithFrame:root.bounds];
    [root addSubview:g_view];
    [root bringSubviewToFront:g_view];
}

void set_visible(bool on) {
    if (!g_view || g_view.hidden == !on) return;
    g_view.hidden = !on;
    if (!on) {
        g_buttons.store(0);
        g_stick_on.store(false);
        g_stick_x.store(0x80);
        g_stick_y.store(0x80);
    }
}

void read(std::uint16_t &pressed, std::uint8_t &lx, std::uint8_t &ly) {
    pressed |= g_buttons.load();
    if (g_stick_on.load() && lx == 0x80 && ly == 0x80) {
        lx = static_cast<std::uint8_t>(g_stick_x.load());
        ly = static_cast<std::uint8_t>(g_stick_y.load());
    }
}

}  // namespace ios_touch

namespace ios_touch {
int thermal_state() { return static_cast<int>(NSProcessInfo.processInfo.thermalState); }
}  // namespace ios_touch
