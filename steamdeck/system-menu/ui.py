"""SDL3 drawing and input for the CoinOPS Steam Deck System Menu.

The look follows Inigo's CoinOPS system menu: the same colours, background, logo, gold focus
frame, row and button styles, sized for a 1280x720 screen (the Steam Deck panel) and scaled to
any other size. The drawing helpers are adapted from his ui/preview.py; none of his first-boot
setup screens are used. SDL3, SDL3_ttf and SDL3_image are loaded with ctypes, so no Python
packages are needed beyond the standard library.
"""
import ctypes as C
import ctypes.util
import os
import time

GOLD, TEXT, MUTED = (238, 177, 75), (243, 240, 233), (183, 185, 191)
PANEL, LINE, DISABLED = (21, 24, 29), (65, 68, 74), (90, 95, 102)
FOCUS_FILL, PRIMARY_FILL, ERROR = (39, 33, 24), (48, 38, 23), (255, 187, 171)
WIDTH, HEIGHT = 1280, 720

# SDL3 event types and gamepad buttons
EV_QUIT, EV_KEY_DOWN, EV_KEY_UP = 0x100, 0x300, 0x301
EV_PAD_AXIS, EV_PAD_DOWN, EV_PAD_UP, EV_PAD_ADDED, EV_PAD_REMOVED = 0x650, 0x651, 0x652, 0x653, 0x654
PAD_A, PAD_B, PAD_X, PAD_Y = 0, 1, 2, 3
PAD_UP, PAD_DOWN, PAD_LEFT, PAD_RIGHT = 11, 12, 13, 14
PAD_L1, PAD_R1 = 9, 10
KEY_RETURN, KEY_ESCAPE, KEY_BACKSPACE, KEY_TAB, KEY_SPACE = 13, 27, 8, 9, 32
KEY_RIGHT, KEY_LEFT, KEY_DOWN, KEY_UP = 1073741903, 1073741904, 1073741905, 1073741906
KEY_PAGEUP, KEY_PAGEDOWN = 1073741899, 1073741902

# Logical inputs the menu understands
UP, DOWN, LEFT, RIGHT, SELECT, BACK, PAGE_UP, PAGE_DOWN, QUIT = (
    "up", "down", "left", "right", "select", "back", "page_up", "page_down", "quit")
BUTTON_X, BUTTON_Y, START = "button_x", "button_y", "start"   # on-screen keyboard (Wi-Fi password)
PAD_START = 6
REDRAW = "redraw"    # not a press: the window was shown or changed size (menu ignores it, just redraws)

# Window events that need a redraw: EXPOSED, RESIZED, PIXEL_SIZE_CHANGED. On a fixed-size screen
# (Anbernic, Wayland fullscreen) the first frame can be drawn before the final size arrives.
EV_WINDOW_REDRAW = (0x204, 0x206, 0x207)

# Confirm/back buttons. SDL3 buttons are positional (0 = bottom, 1 = right face button). Xbox-style
# pads (Steam Deck) confirm with the bottom button; Nintendo-style pads (Anbernic) with the right one.
# COINOPS_PAD_LAYOUT=nintendo swaps them (PixelFreak, 2026-12-24).
if os.environ.get("COINOPS_PAD_LAYOUT", "").lower() == "nintendo":
    PAD_CONFIRM, PAD_CANCEL = PAD_B, PAD_A
else:
    PAD_CONFIRM, PAD_CANCEL = PAD_A, PAD_B


class Rect(C.Structure):
    _fields_ = [(x, C.c_float) for x in ("x", "y", "w", "h")]


class Color(C.Structure):
    _fields_ = [(x, C.c_uint8) for x in ("r", "g", "b", "a")]


class Key(C.Structure):
    _fields_ = [("type", C.c_uint32), ("reserved", C.c_uint32), ("timestamp", C.c_uint64),
                ("window", C.c_uint32), ("which", C.c_uint32), ("scancode", C.c_uint32),
                ("key", C.c_uint32), ("mod", C.c_uint16), ("raw", C.c_uint16),
                ("down", C.c_bool), ("repeat", C.c_bool)]


class PadButton(C.Structure):
    _fields_ = [("type", C.c_uint32), ("reserved", C.c_uint32), ("timestamp", C.c_uint64),
                ("which", C.c_uint32), ("button", C.c_uint8), ("down", C.c_bool)]


class PadAxis(C.Structure):
    _fields_ = [("type", C.c_uint32), ("reserved", C.c_uint32), ("timestamp", C.c_uint64),
                ("which", C.c_uint32), ("axis", C.c_uint8), ("p1", C.c_uint8), ("p2", C.c_uint8),
                ("p3", C.c_uint8), ("value", C.c_int16), ("p4", C.c_uint16)]


class PadDevice(C.Structure):
    _fields_ = [("type", C.c_uint32), ("reserved", C.c_uint32), ("timestamp", C.c_uint64),
                ("which", C.c_uint32)]


class Event(C.Union):
    _fields_ = [("type", C.c_uint32), ("key", Key), ("pbutton", PadButton), ("paxis", PadAxis),
                ("pdevice", PadDevice), ("padding", C.c_uint8 * 128)]


def _load(name):
    return C.CDLL(ctypes.util.find_library(name) or "lib" + name + ".so.0")


def _bind(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, list(args)
    return fn


class Screen:
    """Window, renderer, fonts and input. Coordinates are in a 1280x720 logical space."""

    REPEAT_DELAY, REPEAT_RATE, STICK_DEAD = 0.40, 0.11, 16000

    def __init__(self, font_path, windowed=False, width=WIDTH, height=HEIGHT, title=b"CoinOPS System Menu"):
        self.sdl, self.ttf, self.img = _load("SDL3"), _load("SDL3_ttf"), _load("SDL3_image")
        p, f, i, u, b = C.c_void_p, C.c_float, C.c_int, C.c_uint32, C.c_bool
        s = self.sdl
        self._init = _bind(s, "SDL_Init", b, u)
        self._quit = _bind(s, "SDL_Quit", None)
        self.err = _bind(s, "SDL_GetError", C.c_char_p)
        self._hint = _bind(s, "SDL_SetHint", b, C.c_char_p, C.c_char_p)
        self._window_new = _bind(s, "SDL_CreateWindow", p, C.c_char_p, i, i, C.c_uint64)
        self._window_del = _bind(s, "SDL_DestroyWindow", None, p)
        self._renderer_new = _bind(s, "SDL_CreateRenderer", p, p, C.c_char_p)
        self._renderer_del = _bind(s, "SDL_DestroyRenderer", None, p)
        self._color = _bind(s, "SDL_SetRenderDrawColor", b, p, C.c_uint8, C.c_uint8, C.c_uint8, C.c_uint8)
        self._blend = _bind(s, "SDL_SetRenderDrawBlendMode", b, p, u)
        self._clear = _bind(s, "SDL_RenderClear", b, p)
        self._fill = _bind(s, "SDL_RenderFillRect", b, p, C.POINTER(Rect))
        self._outline = _bind(s, "SDL_RenderRect", b, p, C.POINTER(Rect))
        self._line = _bind(s, "SDL_RenderLine", b, p, f, f, f, f)
        self._tex_draw = _bind(s, "SDL_RenderTexture", b, p, p, C.POINTER(Rect), C.POINTER(Rect))
        self._tex_new = _bind(s, "SDL_CreateTextureFromSurface", p, p, p)
        self._tex_del = _bind(s, "SDL_DestroyTexture", None, p)
        self._tex_size = _bind(s, "SDL_GetTextureSize", b, p, C.POINTER(f), C.POINTER(f))
        self._tex_alpha = _bind(s, "SDL_SetTextureAlphaMod", b, p, C.c_uint8)
        self._surface_del = _bind(s, "SDL_DestroySurface", None, p)
        self._present = _bind(s, "SDL_RenderPresent", b, p)
        self._out_size = _bind(s, "SDL_GetRenderOutputSize", b, p, C.POINTER(i), C.POINTER(i))
        self._vsync = _bind(s, "SDL_SetRenderVSync", b, p, i)
        self._poll = _bind(s, "SDL_PollEvent", b, C.POINTER(Event))
        self._wait = _bind(s, "SDL_WaitEventTimeout", b, C.POINTER(Event), i)
        self._read_pixels = _bind(s, "SDL_RenderReadPixels", p, p, p)
        self._pad_open = _bind(s, "SDL_OpenGamepad", p, u)
        self._pad_close = _bind(s, "SDL_CloseGamepad", None, p)
        self._hide_cursor = _bind(s, "SDL_HideCursor", b)
        self._font_init = _bind(self.ttf, "TTF_Init", b)
        self._font_quit = _bind(self.ttf, "TTF_Quit", None)
        self._font_open = _bind(self.ttf, "TTF_OpenFont", p, C.c_char_p, f)
        self._font_close = _bind(self.ttf, "TTF_CloseFont", None, p)
        self._str_size = _bind(self.ttf, "TTF_GetStringSize", b, p, C.c_char_p, C.c_size_t, C.POINTER(i), C.POINTER(i))
        self._render_text = _bind(self.ttf, "TTF_RenderText_Blended", p, p, C.c_char_p, C.c_size_t, Color)
        try:   # light hinting = smoother small text on the Deck (PixelFreak, 2026-12-02: text looked jagged)
            self._font_hinting = _bind(self.ttf, "TTF_SetFontHinting", None, p, C.c_int)
        except AttributeError:
            self._font_hinting = None
        self._img_texture = _bind(self.img, "IMG_LoadTexture", p, p, C.c_char_p)
        self._img_save = _bind(self.img, "IMG_SavePNG", b, p, C.c_char_p)

        self._hint(b"SDL_APP_ID", b"coinops.system-menu")
        self._hint(b"SDL_VIDEO_WAYLAND_ALLOW_LIBDECOR", b"0")
        self._hint(b"SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", b"1")
        if not self._init(0x20 | 0x2000) or not self._font_init():   # VIDEO | GAMEPAD
            raise RuntimeError(self.err().decode())
        flags = 0x20 if windowed else 0x1                            # RESIZABLE or FULLSCREEN
        self.window = self._window_new(title, width, height, flags)
        self.renderer = self._renderer_new(self.window, None) if self.window else None
        if not self.renderer:
            raise RuntimeError(self.err().decode())
        self._vsync(self.renderer, 1)
        self._blend(self.renderer, 1)                                # BLEND, for dimming overlays
        if not windowed:
            self._hide_cursor()
        self.font_path = font_path
        self.fonts, self.texts, self.images, self.pads = {}, {}, {}, {}
        self.scale, self.scale_y, self.ox, self.oy = 1.0, 1.0, 0.0, 0.0
        self.handheld = False        # 4:3 screen (Anbernic): stretched rows, bigger text, inner focus frame
        self._held = None            # (input, next repeat time)
        self._stick = {}             # pad -> current stick direction

    # --- frame ---------------------------------------------------------------------------
    def begin(self, color=(9, 11, 14)):
        w, h = C.c_int(), C.c_int()
        self._out_size(self.renderer, C.byref(w), C.byref(h))
        self.scale = min(w.value / WIDTH, h.value / HEIGHT)
        self.scale_y = self.scale
        self.ox = (w.value - WIDTH * self.scale) / 2
        self.oy = (h.value - HEIGHT * self.scale) / 2
        # 4:3 handhelds (Anbernic 640x480): use the full height instead of a 640x360 band, so rows
        # get more room (PixelFreak 2026-12-27: options were crammed together). Text and images keep
        # their shape; only positions and box heights stretch. 16:9/16:10 screens are unchanged.
        if h.value and w.value / h.value < 1.5:
            self.scale_y = h.value / HEIGHT
            self.oy = 0.0
        self.handheld = self.scale_y != self.scale
        self._color(self.renderer, *color, 255)
        self._clear(self.renderer)

    def end(self, screenshot=None):
        if screenshot:
            surface = self._read_pixels(self.renderer, None)
            if surface:
                self._img_save(surface, os.fsencode(screenshot))
                self._surface_del(surface)
        self._present(self.renderer)

    def _r(self, x, y, w, h):
        return Rect(self.ox + x * self.scale, self.oy + y * self.scale_y, w * self.scale, h * self.scale_y)

    # --- whole screen (not just the 1280x720 design area) ---------------------------------
    # The Deck is 1280x800 (16:10); the design area is 16:9 and centred, so backgrounds and dimming
    # cover the full output instead, leaving no dark strips (PixelFreak, 2026-12-02).
    def _out(self):
        w, h = C.c_int(), C.c_int()
        self._out_size(self.renderer, C.byref(w), C.byref(h))
        return float(w.value), float(h.value)

    def rect_full(self, color, alpha=255):
        w, h = self._out()
        self._color(self.renderer, *color, alpha)
        self._fill(self.renderer, C.byref(Rect(0, 0, w, h)))

    def image_cover(self, path):
        """Draw an image over the whole screen, keeping its shape (edges trimmed if needed)."""
        tex, (iw, ih) = self.image(path)
        if not tex or not iw or not ih:
            return False
        w, h = self._out()
        s = max(w / iw, h / ih)
        sw, sh = w / s, h / s
        src = Rect((iw - sw) / 2, (ih - sh) / 2, sw, sh)
        self._tex_alpha(tex, 255)
        self._tex_draw(self.renderer, tex, C.byref(src), C.byref(Rect(0, 0, w, h)))
        return True

    # --- shapes --------------------------------------------------------------------------
    def rect(self, x, y, w, h, color, alpha=255):
        self._color(self.renderer, *color, alpha)
        self._fill(self.renderer, C.byref(self._r(x, y, w, h)))

    def frame(self, x, y, w, h, color, width=1):
        self._color(self.renderer, *color, 255)
        # Whole screen pixels, lines exactly 1 px apart: with a stretched (4:3) layout, design-unit
        # offsets left a 1 px gap on some rows = "double outline" (PixelFreak 2026-12-27).
        r = self._r(x, y, w, h)
        x0, y0 = round(r.x), round(r.y)
        x1, y1 = round(r.x + r.w), round(r.y + r.h)
        for o in range(max(1, round(width * self.scale))):
            self._outline(self.renderer, C.byref(Rect(x0 + o, y0 + o, x1 - x0 - 2 * o, y1 - y0 - 2 * o)))

    def line(self, x1, y1, x2, y2, color):
        self._color(self.renderer, *color, 255)
        self._line(self.renderer, self.ox + x1 * self.scale, self.oy + y1 * self.scale_y,
                   self.ox + x2 * self.scale, self.oy + y2 * self.scale_y)

    # --- images --------------------------------------------------------------------------
    def image(self, path):
        if path not in self.images:
            tex = self._img_texture(self.renderer, os.fsencode(str(path))) if path and os.path.isfile(path) else None
            size = (0.0, 0.0)
            if tex:
                w, h = C.c_float(), C.c_float()
                self._tex_size(tex, C.byref(w), C.byref(h))
                size = (w.value, h.value)
            self.images[path] = (tex, size)
        return self.images[path]

    def draw_image(self, path, x, y, w, h, alpha=255, src=None, fit=True):
        tex, (iw, ih) = self.image(path)
        if not tex:
            return False
        sw, sh = (src[2], src[3]) if src else (iw, ih)
        if sw and sh and (fit or self.scale_y != self.scale):
            # keep the picture's shape on screen (also when the layout is stretched vertically)
            pw, ph = w * self.scale, h * self.scale_y
            k = min(pw / sw, ph / sh) if fit else pw / sw
            nw, nh = sw * k / self.scale, sh * k / self.scale_y
            x, y, w, h = x + (w - nw) / 2, y + (h - nh) / 2, nw, nh
        self._tex_alpha(tex, alpha)
        srect = Rect(*src) if src else None
        self._tex_draw(self.renderer, tex, C.byref(srect) if srect else None, C.byref(self._r(x, y, w, h)))
        return True

    # --- text ----------------------------------------------------------------------------
    def _px(self, size):
        """Pixel size for a design size. Small text is enlarged for readability on the 7" Deck screen
        (PixelFreak, 2026-12-02): sizes under 20 move half way to 20 (14 -> 17, 16 -> 18, 18 -> 19)."""
        if size < 20:
            size += (20 - size) / 2
        if self.handheld:   # 640x480: a bit bigger for legibility (PixelFreak 2026-12-27)
            return max(14, round(size * self.scale_y * 1.2))
        return max(12, round(size * self.scale))

    def font(self, size):
        px = self._px(size)
        if px not in self.fonts:
            self.fonts[px] = self._font_open(os.fsencode(self.font_path), px)
            if not self.fonts[px]:
                raise RuntimeError("Font: " + self.err().decode())
            if self._font_hinting:
                self._font_hinting(self.fonts[px], 1)                # TTF_HINTING_LIGHT
        return self.fonts[px]

    def measure(self, text, size=20):
        w, h = C.c_int(), C.c_int()
        self._str_size(self.font(size), text.encode(), 0, C.byref(w), C.byref(h))
        return w.value / self.scale, h.value / self.scale_y

    def text(self, text, x, y, size=20, color=TEXT):
        if not text:
            return
        px = self._px(size)
        key = (text, px, color)
        if key not in self.texts:
            if len(self.texts) > 400:
                for tex, _, _ in self.texts.values():
                    self._tex_del(tex)
                self.texts.clear()
            surface = self._render_text(self.font(size), text.encode(), 0, Color(*color, 255))
            if not surface:
                return
            tex = self._tex_new(self.renderer, surface)
            self._surface_del(surface)
            w, h = C.c_float(), C.c_float()
            self._tex_size(tex, C.byref(w), C.byref(h))
            self.texts[key] = (tex, w.value, h.value)
        tex, w, h = self.texts[key]
        # whole-pixel position: text drawn between pixels gets resampled and looks soft/jagged
        r = Rect(round(self.ox + x * self.scale), round(self.oy + y * self.scale_y), w, h)
        self._tex_draw(self.renderer, tex, None, C.byref(r))

    def fit(self, text, width, size=20):
        text = str(text)
        while text and self.measure(text, size)[0] > width:
            text = text[:-2] + "…"
        return text

    def text_fit(self, text, x, y, width, size=20, color=TEXT):
        self.text(self.fit(text, width, size), x, y, size, color)

    def text_right(self, text, right, y, size=20, color=TEXT):
        self.text(text, right - self.measure(text, size)[0], y, size, color)

    def text_center(self, text, cx, y, size=20, color=TEXT):
        self.text(text, cx - self.measure(text, size)[0] / 2, y, size, color)

    # --- Inigo-style widgets -------------------------------------------------------------
    def row(self, x, y, w, h, label, focused=False, secondary="", value="", enabled=True,
            primary=False, centered=False, selected=False, label_size=20, secondary_size=15, arrows=False,
            secondary_color=MUTED):
        """A menu row: dark panel, gold frame when focused, optional value on the right."""
        if not enabled:
            self.rect(x, y, w, h, (20, 23, 27))
            tw, th = self.measure(label, label_size)
            self.text(label, x + (w - tw) / 2 if centered else x + 16, y + (h - th) / 2, label_size, DISABLED)
            return
        fill = GOLD if primary and focused else PRIMARY_FILL if primary else FOCUS_FILL if focused else PANEL
        self.rect(x, y, w, h, fill)
        if (focused and not self.handheld) or selected:   # handheld: only the outer focus frame
            self.frame(x, y, w, h, GOLD)
        right_room = 0
        if value:
            vtext = ("‹  " + value + "  ›") if arrows and focused else value
            vw, vh = self.measure(vtext, 20)
            self.text(vtext, x + w - 30 - vw, y + (h - vh) / 2, 20, GOLD)
            right_room = vw + 40
        elif selected:
            right_room = 44
            self.text("✓", x + w - 40, y + (h - self.measure("✓", 24)[1]) / 2, 24, GOLD)
        label = self.fit(label, w - 32 - right_room, label_size)
        tw, th = self.measure(label, label_size)
        sh = self.measure(secondary, secondary_size)[1] if secondary else 0
        block = th + (2 + sh if secondary else 0)
        pad = 20 if self.handheld else 16    # handheld: text further from the focus frame
        tx = x + (w - tw) / 2 if centered else x + pad
        ty = y + (h - block) / 2
        self.text(label, tx, ty, label_size, (18, 14, 8) if primary and focused else GOLD if primary else TEXT)
        if secondary:
            self.text(self.fit(secondary, w - 2 * pad - right_room, secondary_size), x + pad, ty + th + 2, secondary_size, secondary_color)
        if focused:
            if self.handheld:   # 4 px around the row, into the gap: room around the text (PixelFreak 2026-12-27)
                ox, oy = 4 / self.scale, 4 / self.scale_y
                self.frame(x - ox, y - oy, w + 2 * ox, h + 2 * oy, GOLD, 3)
            else:
                self.frame(x - 4, y - 4, w + 8, h + 8, GOLD, 3)

    # --- input ---------------------------------------------------------------------------
    def _from_event(self, ev):
        t = ev.type
        if t == EV_QUIT:
            return QUIT
        if t in EV_WINDOW_REDRAW:
            return REDRAW
        if t == EV_PAD_ADDED:
            which = ev.pdevice.which
            if which not in self.pads:
                self.pads[which] = self._pad_open(which)
            return None
        if t == EV_PAD_REMOVED:
            pad = self.pads.pop(ev.pdevice.which, None)
            if pad:
                self._pad_close(pad)
            return None
        if t == EV_KEY_DOWN:
            if ev.key.repeat:
                return None
            k = ev.key.key
            return {KEY_UP: UP, KEY_DOWN: DOWN, KEY_LEFT: LEFT, KEY_RIGHT: RIGHT, KEY_RETURN: SELECT,
                    KEY_SPACE: SELECT, KEY_ESCAPE: BACK, KEY_BACKSPACE: BACK, KEY_TAB: DOWN,
                    KEY_PAGEUP: PAGE_UP, KEY_PAGEDOWN: PAGE_DOWN}.get(k)
        if t == EV_KEY_UP:
            k = ev.key.key
            if self._held and self._held[0] == {KEY_UP: UP, KEY_DOWN: DOWN, KEY_LEFT: LEFT, KEY_RIGHT: RIGHT}.get(k):
                self._held = None
            return None
        if t == EV_PAD_DOWN:
            return {PAD_UP: UP, PAD_DOWN: DOWN, PAD_LEFT: LEFT, PAD_RIGHT: RIGHT, PAD_CONFIRM: SELECT,
                    PAD_CANCEL: BACK, PAD_L1: PAGE_UP, PAD_R1: PAGE_DOWN, PAD_X: BUTTON_X,
                    PAD_Y: BUTTON_Y, PAD_START: START}.get(ev.pbutton.button)
        if t == EV_PAD_UP:
            if self._held and self._held[0] == {PAD_UP: UP, PAD_DOWN: DOWN, PAD_LEFT: LEFT, PAD_RIGHT: RIGHT}.get(ev.pbutton.button):
                self._held = None
            return None
        if t == EV_PAD_AXIS and ev.paxis.axis in (0, 1):             # left stick X / Y
            which, v = ev.paxis.which, ev.paxis.value
            x, y = self._stick.get(which, (0, 0))
            if ev.paxis.axis == 0:
                x = v
            else:
                y = v
            self._stick[which] = (x, y)
            if abs(y) >= abs(x) and abs(y) > self.STICK_DEAD:
                d = DOWN if y > 0 else UP
            elif abs(x) > self.STICK_DEAD:
                d = RIGHT if x > 0 else LEFT
            else:
                d = None
            prev = getattr(self, "_stick_dir", {}).get(which)
            self._stick_dir = getattr(self, "_stick_dir", {})
            self._stick_dir[which] = d
            if d != prev:
                if d is None and self._held and self._held[0] == prev:
                    self._held = None
                return d
        return None

    def wait_inputs(self, timeout_ms=1000):
        """Wait for input, then take EVERY queued event at once; return the menu inputs among them.

        The Deck controller sends a constant stream of small stick/sensor events. They must all be
        read before the next redraw, or button presses queue up behind them (laggy, bursty input).
        Held directions auto-repeat.
        """
        out = []
        now = time.monotonic()
        if self._held:
            remaining = self._held[1] - now
            if remaining <= 0:
                self._held = (self._held[0], now + self.REPEAT_RATE)
                out.append(self._held[0])
                timeout_ms = 0
            else:
                timeout_ms = min(timeout_ms, max(1, int(remaining * 1000)))
        ev = Event()
        got = self._wait(C.byref(ev), timeout_ms) if timeout_ms else self._poll(C.byref(ev))
        while got:
            result = self._from_event(ev)
            if result is not None:
                out.append(result)
                if result in (UP, DOWN, LEFT, RIGHT):
                    self._held = (result, time.monotonic() + self.REPEAT_DELAY)
            got = self._poll(C.byref(ev))
        return out

    def drain(self):
        """Throw away queued input (e.g. after a long apply, so presses don't pile up)."""
        ev = Event()
        while self._poll(C.byref(ev)):
            self._from_event(ev)
        self._held = None

    def close(self):
        for pad in self.pads.values():
            if pad:
                self._pad_close(pad)
        for tex, _, _ in self.texts.values():
            self._tex_del(tex)
        for tex, _ in self.images.values():
            if tex:
                self._tex_del(tex)
        for font in self.fonts.values():
            self._font_close(font)
        if self.renderer:
            self._renderer_del(self.renderer)
        if self.window:
            self._window_del(self.window)
        self._font_quit()
        self._quit()
