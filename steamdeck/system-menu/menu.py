"""CoinOPS Steam Deck System Menu.

Shown when you quit RetroFE (the launcher loop starts it). Same look as Inigo's CoinOPS system
menu, with Steam Deck choices. Nothing is changed until you choose Apply.

Exit codes (read by the launcher loop):
  10  RETURN: start RetroFE again
  30  EXIT TO STEAM: close CoinOPS
"""
import argparse
import json
import os
import shutil
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import engine as eng                                    # noqa: E402
import sysinfo                                          # noqa: E402
import ui                                               # noqa: E402
import wifi                                             # noqa: E402  (Anbernic only, task 5.12)
from ui import GOLD, TEXT, MUTED, PANEL, LINE, ERROR    # noqa: E402

RETURN, EXIT, REBOOT = 10, 30, 40      # handheld: 30 = power off, 40 = restart (coinops-frontend)
HANDHELD = wifi.available()
MENU_VERSION = "SD menu 0.1"
FOOTER_Y = 646


class Item:
    """One focusable thing on a screen."""

    def __init__(self, kind, rect, action=None, **extra):
        self.kind, self.rect, self.action = kind, rect, action
        self.__dict__.update(extra)


class Menu:
    def __init__(self, args):
        self.args = args
        self.root = Path(args.root).resolve()
        self.assets = Path(args.assets)
        self.scr = ui.Screen(args.font, windowed=args.windowed, width=args.width, height=args.height)
        self.result = RETURN
        self.running = True
        self.screen = "home"
        self.focus = {"home": 2}               # per-screen focus index (home starts on EXIT)
        self.scroll = {}
        self.stack = []
        self.state = {}
        self.pending = {}                     # option id -> choice index
        self.current = None                    # option id -> detected index (None = Inconsistent)
        self.engine = None
        self.loaded = False                    # options load finished (even if it failed)
        self.error = ""
        self.notice = ""
        self.confirm = None                    # dict(title, text, buttons=[(label, fn)], focus)
        self.busy = None                       # progress text while applying
        self.busy_note = "Please wait."         # second line of the "Please wait" box
        self._worker = None
        self.items = []
        self.wifi = None                       # Wi-Fi screen data: on, status, nets, scanning
        self.label = self._release_label()
        threading.Thread(target=self._load, daemon=True).start()

    # --- data ----------------------------------------------------------------------------
    def _release_label(self):
        name = self.root.name
        version = os.environ.get("COINOPS_SD_VERSION", "")
        return f"{name} · {version}" if version else name

    def _load(self):
        try:
            e = eng.Engine(self.root)
            cur = {o["id"]: e.current(o) for s in e.sections for o in s["options"]}
            self.engine, self.current = e, cur
        except Exception as exc:                                  # shown on the Config screen
            self.error = f"Could not read the menu options: {exc}"
            self.current = {}
        finally:
            self.loaded = True

    def dirty(self):
        return any(self.current.get(k) != v for k, v in self.pending.items()) if self.current is not None else False

    def value_index(self, option):
        return self.pending.get(option["id"], self.current.get(option["id"]))

    # --- navigation ----------------------------------------------------------------------
    def go(self, screen, **state):
        self.stack.append((self.screen, dict(self.state) if hasattr(self, "state") else {}))
        self.screen = screen
        self.state = state
        self.focus[screen] = state.get("focus", 0)
        self.scroll[screen] = 0
        self.error = ""
        self.notice = ""

    def back(self):
        if self.confirm:
            self.confirm = None
            return
        if self.screen == "home":
            return
        if self.screen == "config":
            if self.dirty():
                # PixelFreak, 2026-12-08: never leave CONFIG with unapplied changes without asking.
                self.ask("Apply your changes?", "You have changes that are not applied yet.",
                         [("Stay", None),
                          ("Discard", lambda: (self.discard(), self._leave_config())),
                          ("Apply", lambda: self.apply(then=self._leave_config))], focus=2)
                return
            self._leave_config()
            return
        self.screen, self.state = self.stack.pop() if self.stack else ("home", {})
        self.error = self.notice = ""

    def _leave_config(self):
        self.screen, self.state = "home", {}
        self.stack.clear()

    def finish(self, result):
        if self.dirty():
            self.ask("Apply your changes?", "Choose what to do with your pending settings.",
                     [("Stay", None), ("Discard", lambda: (self.discard(), self.finish(result))),
                      ("Apply", lambda: self.apply(then=lambda: self.finish(result)))], focus=2)
            return
        # No "Exit to Steam?" box (PixelFreak, 2026-12-01): EXIT closes straight away.
        self._stop(result)

    def ask_power(self):
        """Handheld EXIT: there is no other way to switch off (no EmulationStation), so ask first."""
        self.ask("Turn off the device?", "Power off, or restart the device.",
                 [("Cancel", None), ("Restart", lambda: self.finish(REBOOT)),
                  ("Power off", lambda: self.finish(EXIT))], focus=2)

    def _stop(self, result):
        self.result = result
        self.running = False

    def ask(self, title, text, buttons, focus=0):
        self.confirm = {"title": title, "text": text, "buttons": buttons, "focus": focus}

    # --- changes -------------------------------------------------------------------------
    def change(self, option, delta):
        n = len(option["choices"])
        cur = self.value_index(option)
        new = (0 if delta > 0 else n - 1) if cur is None else (cur + delta) % n
        self.set_choice(option, new)

    def set_choice(self, option, index):
        if index == self.current.get(option["id"]):
            self.pending.pop(option["id"], None)
        else:
            self.pending[option["id"]] = index
        self.notice = ""

    def discard(self):
        self.pending.clear()
        self.notice = "Changes discarded."

    def apply(self, then=None):
        if not self.dirty() or self.busy:
            return
        changes = {k: v for k, v in self.pending.items() if self.current.get(k) != v}

        def work():
            try:
                self.engine.apply(changes, progress=self._progress)
                for k, v in changes.items():
                    self.current[k] = v
                self.pending.clear()
                self.notice = "Settings saved. They are used when you return to CoinOPS."
                self.error = ""
                self._after = then
            except Exception as exc:
                traceback.print_exc()
                self.error = f"Could not apply: {exc}"
                self._after = None
            finally:
                self.busy = None

        # Only bezel changes copy/link many files; say "can take a minute" only then.
        heavy = any(op and op[0] in ("linkdir", "copydir", "fixlay")
                    for k, v in changes.items()
                    for op in self.engine.option(k)["choices"][v].get("ops", []))
        self.busy_note = ("Please wait. Large bezel sets can take a minute." if heavy
                          else "Please wait.")
        self._after = None
        self._start("Applying…", work)

    def _progress(self, text):
        if self._worker is threading.current_thread():
            self.busy = text

    def _start(self, text, work, note=None):
        """Run work() in the background; the "Please wait" box shows only while it runs."""
        if note is not None:
            self.busy_note = note
        self.busy = text
        self._worker = threading.Thread(target=work, daemon=True)
        self._worker.start()

    def _check_worker(self):
        if self.busy and self._worker is not None and not self._worker.is_alive():
            self.busy = None          # safety net: never leave "Please wait" up after the job ended

    def run_action(self, action):
        def go():
            def work():
                try:
                    self.engine.run_action(action["id"])
                    self.notice = action["label"] + ": done."
                except Exception as exc:
                    traceback.print_exc()
                    self.error = f"{action['label']} failed: {exc}"
                finally:
                    self.busy = None
            self._start("Working…", work, note="Please wait.")
        self.ask(action["label"] + "?", action.get("confirm", ""), [("Cancel", None), ("Yes", go)], focus=0)

    # --- drawing -------------------------------------------------------------------------
    def header(self, title, subtitle):
        s = self.scr
        s.image_cover(self.assets / "background.png")
        s.draw_image(self.assets / "logo.png", 72, 35, 245, 55)
        s.text("SYSTEM MENU", 1010, 38, 14, MUTED)
        s.text_fit(self.label, 1010, 61, 260, 16, GOLD)
        # Moved up 2026-12-08: the status line at y=200 overlapped the first CONFIG row (y=214).
        s.text(title, 260, 110, 34)
        s.text(subtitle, 260, 156, 18, MUTED)
        message = self.error or self.notice or ("Changes pending" if self.dirty() else "")
        if message:
            s.text_fit(message, 260, 184, 760, 16, ERROR if self.error else GOLD)

    def footer(self, apply_buttons=True):
        s = self.scr
        s.line(260, FOOTER_Y - 10, 1020, FOOTER_Y - 10, LINE)
        self.button("Back", 260, 130, self.back)
        if apply_buttons:
            self.button("Discard", 705, 135, self.discard, enabled=self.dirty())
            self.button("Apply", 870, 150, self.apply, enabled=self.dirty(), primary=True)
        s.text("D-pad / stick: move   Left/right: change   A: select   B: back", 72, FOOTER_Y + 53, 14, MUTED)

    def button(self, label, x, w, action, enabled=True, primary=False):
        rect = (x, FOOTER_Y, w, 46)
        if not enabled:
            self.scr.row(*rect, label, enabled=False, centered=True)
            return
        n = len(self.items)
        self.items.append(Item("button", rect, action))
        self.scr.row(*rect, label, focused=self.focused(n), centered=True, primary=primary)

    def focused(self, n):
        return not self.confirm and not self.busy and self.focus.get(self.screen, 0) == n

    def draw(self, screenshot=None):
        s = self.scr
        self.items = []
        if self.screen == "home":
            s.begin((0, 0, 0))
            self.draw_home()
        else:
            s.begin()
            getattr(self, "draw_" + self.screen)()
        if self.busy:
            s.rect_full((0, 0, 0), 150)
            s.rect(230, 290, 820, 150, PANEL)
            s.frame(230, 290, 820, 150, GOLD, 3)
            s.text_fit(self.busy, 280, 330, 720, 26, GOLD)
            s.text(self.busy_note, 280, 380, 18, MUTED)
        elif self.confirm:
            self.draw_confirm()
        s.end(screenshot)

    def draw_home(self):
        s = self.scr
        # Order and default (PixelFreak, 2026-12-01): CONFIG / RETURN / EXIT, with EXIT highlighted first.
        entries = [("config.png", "CONFIG", lambda: self.go("config", focus=0)),
                   ("return.png", "RETURN", lambda: self.finish(RETURN)),
                   ("exit.png", "EXIT", self.ask_power if HANDHELD else lambda: self.finish(EXIT))]
        if not hasattr(self, "_bounds"):
            try:
                self._bounds = json.loads((self.assets / "wordmark-bounds.json").read_text())
            except (OSError, ValueError):
                self._bounds = {}
        bounds = self._bounds
        # One scale for all three words, so the letters are the same height (the longest word
        # decides; it must fit 800 px wide and 128 px tall).
        boxes = [bounds[f] for f, _, _ in entries if f in bounds]
        common = min((min(128 / b[3], 800 / b[2]) for b in boxes), default=None)
        for n, (filename, label, action) in enumerate(entries):
            y = 85 + n * 190
            self.items.append(Item("button", (150, y, 980, 150), action))
            active = self.focused(n) or (self.confirm is not None and self.focus["home"] == n)
            path = self.assets / filename
            tex, (iw, ih) = s.image(path)
            if tex:
                box = bounds.get(filename, [0, 0, iw, ih])
                scale = (common or min(128 / box[3], 800 / box[2])) * (1.08 if active else 0.94)
                w, h = box[2] * scale, box[3] * scale
                s.draw_image(path, (ui.WIDTH - w) / 2, y + (150 - h) / 2, w, h,
                             alpha=255 if active else 145, src=box, fit=False)
            else:
                tw, th = s.measure(label, 64)
                s.text(label, (ui.WIDTH - tw) / 2, y + (150 - th) / 2, 64, GOLD if active else MUTED)
            if active:
                s.frame(150, y, 980, 150, GOLD, 3)
        s.text_center(self.label, ui.WIDTH / 2, 620, 16, MUTED)
        if self.dirty():
            s.rect(150, 644, 980, 36, (20, 23, 27))
            s.text_center("Changes pending: open CONFIG to review.", ui.WIDTH / 2, 652, 16, GOLD)
        s.text("D-pad / stick: move   A: select   B: back", 72, 699, 14, MUTED)

    def draw_config(self):
        self.header("Make CoinOPS your own", "Changes stay pending until you choose Apply.")
        s = self.scr
        if self.engine is None and not self.loaded:
            s.text("Reading your settings…", 260, 240, 20, MUTED)
            self.footer(apply_buttons=False)
            return
        # No options file (Anbernic demo): still offer Wi-Fi and System info (PixelFreak, 2026-12-27).
        top_level = [sec for sec in self.engine.sections if not sec.get("parent")] if self.engine else []
        rows = [(sec["title"], sec.get("summary", ""), lambda sec=sec: self.open_section(sec), sec.get("id"))
                for sec in top_level]
        if wifi.available():
            rows.append(("Wi-Fi", "Choose a network and enter its password", self.open_wifi, None))
        rows.append(("System info", "Hardware, storage and video decoding", lambda: self.go("info"), None))
        # Row sizes as in Inigo's menu: 8 sections 44/47, more than 8 compact 38/42 without the
        # second line, otherwise 48/52.
        compact = len(rows) > 8
        height, step = (38, 42) if compact else (44, 46) if len(rows) == 8 else (48, 52)
        if self.scr.handheld and len(rows) < 7:     # 640x480: more room between rows
            height, step = 56, 68
        y = first = 214 if len(rows) >= 8 else 218        # Restart must end above the footer line
        for n, (label, summary, action, sid) in enumerate(rows):
            self.items.append(Item("row", (260, y, 760, height), action))
            pend = sid is not None and any(o["id"] in self.pending for sec in self.engine.sections
                                           if sid in (sec.get("id"), sec.get("parent")) for o in sec["options"])
            secondary = "Changed, not applied yet" if pend else ("" if compact else summary)
            s.row(260, y, 760, height, label, focused=self.focused(n), secondary=secondary,
                  secondary_color=GOLD if pend else MUTED, label_size=18, secondary_size=14)
            y += step
        n = len(self.items)
        restart_y = first + (len(rows) - 1) * step + height + 6
        self.items.append(Item("row", (260, restart_y, 760, 38), lambda: self.finish(RETURN)))
        s.row(260, restart_y, 760, 38, "Restart CoinOPS", focused=self.focused(n), centered=True, label_size=18)
        self.footer()

    def open_section(self, section):
        if section.get("kind") == "themes":
            option = section["options"][0] if section["options"] else None
            idx = self.value_index(option) if option else 0
            self.go("themes", section=section, focus=idx or 0)
            self.scroll["themes"] = max(0, (idx or 0) - 4)
        else:
            self.go("section", section=section)

    def draw_section(self):
        section = self.state["section"]
        self.header(section.get("screen_title", section["title"]), section.get("subtitle", ""))
        s = self.scr
        rows = [("option", o) for o in section["options"]]
        # Sub-screens (e.g. Inigo's "Bezel views and controls" under Game visuals) come right after
        # the options, as a plain row that opens the child section.
        rows += [("child", c) for c in self.engine.sections if c.get("parent") == section.get("id")]
        rows += [("action", self.engine.actions[a]) for a in section.get("actions", []) if a in self.engine.actions]
        top, step, height, visible = (222, 68, 56, 6) if self.scr.handheld else (222, 50, 44, 8)
        focus = self.focus.get("section", 0)
        first = self.scroll.get("section", 0)
        if focus < len(rows):
            first = min(max(first, focus - visible + 1), focus)
        first = max(0, min(first, max(0, len(rows) - visible)))
        self.scroll["section"] = first
        for n, (kind, obj) in enumerate(rows):
            if not first <= n < first + visible:
                self.items.append(Item("hidden", None))
                continue
            y = top + (n - first) * step
            if kind == "option":
                idx = self.value_index(obj)
                value = obj["choices"][idx]["label"] if idx is not None else "Inconsistent (pick one)"
                changed = obj["id"] in self.pending
                # Left/right only: A/B buttons never change a multi-choice setting (PixelFreak, 2026-12-01).
                self.items.append(Item("option", (260, y, 760, height), None, option=obj))
                s.row(260, y, 760, height, obj["label"], focused=self.focused(n), value=value, arrows=True,
                      secondary="Changed, not applied yet" if changed else "", secondary_color=GOLD,
                      label_size=18, secondary_size=13)
            elif kind == "child":
                pend = any(o["id"] in self.pending for o in obj["options"])
                self.items.append(Item("row", (260, y, 760, height), lambda c=obj: self.open_section(c)))
                s.row(260, y, 760, height, obj["title"], focused=self.focused(n),
                      secondary="Changed, not applied yet" if pend else "", secondary_color=GOLD,
                      label_size=18, secondary_size=13)
            else:
                self.items.append(Item("row", (260, y, 760, height), lambda a=obj: self.run_action(a)))
                s.row(260, y, 760, height, obj["label"], focused=self.focused(n), centered=True)
        if len(rows) > visible:
            s.text(f"{first + 1}-{min(len(rows), first + visible)} of {len(rows)}", 1030, top + 4, 14, MUTED)
        self.footer()

    def draw_themes(self):
        section = self.state["section"]
        self.header(section.get("screen_title", section["title"]), section.get("subtitle", ""))
        s = self.scr
        option = section["options"][0] if section["options"] else None
        if not option:
            s.text("No themes found.", 260, 240, 20, MUTED)
            self.footer()
            return
        choices = option["choices"]
        top, step, height, visible = 222, 42, 38, 9
        focus = self.focus.get("themes", 0)
        first = self.scroll.get("themes", 0)
        if focus < len(choices):
            first = min(max(first, focus - visible + 1), focus)
        first = max(0, min(first, max(0, len(choices) - visible)))
        self.scroll["themes"] = first
        chosen = self.value_index(option)
        for n, choice in enumerate(choices):
            if not first <= n < first + visible:
                self.items.append(Item("hidden", None))
                continue
            y = top + (n - first) * step
            self.items.append(Item("row", (260, y, 400, height), lambda n=n: self.set_choice(option, n),
                                   theme=choice.get("name", choice["label"])))
            s.row(260, y, 400, height, choice["label"], focused=self.focused(n), selected=(n == chosen),
                  label_size=18)
        s.text(f"{first + 1}-{min(len(choices), first + visible)} of {len(choices)}   L1/R1: page",
               260, top + visible * step + 2, 14, MUTED)
        shown = choices[min(focus, len(choices) - 1)] if focus < len(choices) else choices[chosen or 0]
        # The label is the playlist title (e.g. "Quick Spin AEON"); artwork uses the item name ("qsAeon").
        name, title = shown.get("name", shown["label"]), shown["label"]
        # Preview: the theme's own video, as in Inigo's menu. His themes/<id>/preview.mp4 is the same
        # file as FW27's collections/Themes/medium_artwork/videoSD/<theme>.mp4 (800x450, silent here).
        art = self.root / "collections/Themes/medium_artwork"
        movie = art / "videoSD" / (name + ".mp4")
        px, py, pw, ph = 690, top, 330, 186
        s.rect(px, py, pw, ph, (0, 0, 0))
        video = self.theme_video()
        has_movie = movie.is_file()
        if video is not None:
            video.request(movie if has_movie and not (self.confirm or self.busy) else None)
        if video is not None and video.has_frame and video.texture:
            s._tex_draw(s.renderer, video.texture, None, ui.C.byref(s._r(px, py, pw, ph)))
        elif has_movie and video is not None:
            pass   # black while the video loads; no poster flash before it (PixelFreak, 2026-12-08)
        elif not s.draw_image(art / "poster" / (name + ".png"), px, py, pw, ph):
            s.text_center(title, px + pw / 2, py + ph / 2 - 10, 20, MUTED)
        s.frame(px, py, pw, ph, LINE)
        s.text_fit(title, px, py + ph + 12, pw, 20, TEXT)
        if chosen is not None:
            s.text_fit("Selected: " + choices[chosen]["label"], px, py + ph + 42, pw, 15, GOLD)
        self.footer()

    def theme_video(self):
        """Inigo's FFmpeg preview player (theme_video.py + theme_video_native.so), created once."""
        if not hasattr(self, "_video"):
            self._video = None
            try:
                from theme_video import ThemeVideo
                self._video = ThemeVideo(self.scr.sdl, self.scr.renderer, 480, 270)
            except Exception as exc:
                print(f"Theme preview unavailable: {exc}", file=sys.stderr, flush=True)
        return self._video

    def load_info(self, refresh=False):
        """Hardware rows and video decoding (Inigo's System info), read in the background."""
        if getattr(self, "_info_thread", None) is not None and self._info_thread.is_alive():
            return
        self.hw_rows, self.decoding = None, {}

        def work():
            try:
                self.hw_rows = sysinfo.overview()
            except Exception as exc:                         # never break the menu over info
                print(f"System info: {exc}", file=sys.stderr, flush=True)
                self.hw_rows = []
            try:
                self.decoding = sysinfo.video_decoding(refresh)
            except Exception as exc:
                print(f"Video decoding check: {exc}", file=sys.stderr, flush=True)
                self.decoding = {"h264": "Unavailable", "h265": "Unavailable"}
        self._info_thread = threading.Thread(target=work, daemon=True)
        self._info_thread.start()

    def info_loading(self):
        return self.screen == "info" and (getattr(self, "hw_rows", None) is None or len(self.decoding) < 2)

    def draw_info(self):
        self.header("System information", "Hardware, storage and video decoding available to CoinOPS.")
        s = self.scr
        if getattr(self, "hw_rows", None) is None and getattr(self, "_info_thread", None) is None:
            self.load_info()
        model = eng.deck_model()
        device = {"Galileo": "Steam Deck OLED (90 Hz)", "Jupiter": "Steam Deck LCD (60 Hz)"}.get(model, model or "Unknown")
        try:
            du = shutil.disk_usage(self.root)
            free = f"{du.free / 1e9:.0f} GB free of {du.total / 1e9:.0f} GB"
        except OSError:
            free = "?"
        waiting = "Checking…"
        hw = dict(self.hw_rows) if getattr(self, "hw_rows", None) else {}
        dec = getattr(self, "decoding", {})
        rows = [("Device", device),
                ("Processor", hw.get("Processor", waiting)), ("Memory", hw.get("Memory", waiting)),
                ("Graphics", hw.get("Graphics", waiting)), ("Kernel", hw.get("Kernel", waiting)),
                ("Storage", free),
                ("H.264 decoding", dec.get("h264", waiting)), ("H.265 decoding", dec.get("h265", waiting)),
                ("CoinOPS folder", str(self.root)),
                ("Runtime", os.environ.get("FLATPAK_ID", "not in a Flatpak") + "  " + os.environ.get("COINOPS_SD_VERSION", "")),
                ("Menu", MENU_VERSION)]
        for n, (k, v) in enumerate(rows):
            s.text(k, 260, 236 + n * 31, 16, MUTED)
            s.text_fit(v, 455, 236 + n * 31, 565, 16)
        y = 584
        self.items.append(Item("row", (260, y, 300, 44), lambda: self.load_info(refresh=True)))
        s.row(260, y, 300, 44, "Refresh details", focused=self.focused(0), centered=True, label_size=18)
        if self.engine is not None:
            self.items.append(Item("row", (580, y, 440, 44), self.ask_reapply))
            s.row(580, y, 440, 44, "Re-apply all settings", focused=self.focused(1), centered=True, label_size=18)
        self.footer(apply_buttons=False)

    def ask_reapply(self):
        if self.dirty():
            self.notice = "Apply or discard your pending changes first."
            return

        def go():
            def work():
                try:
                    n = self.engine.reapply(progress=self._progress)
                    self.current = {o["id"]: self.engine.current(o)
                                    for sec in self.engine.sections for o in sec["options"]}
                    self.notice = f"Re-applied {n} settings."
                except Exception as exc:
                    traceback.print_exc()
                    self.error = f"Could not re-apply: {exc}"
                finally:
                    self.busy = None
            self._start("Re-applying settings…", work, note="Please wait. Large bezel sets can take a minute.")
        self.ask("Re-apply all settings?",
                 "Writes every current setting again (Inconsistent ones are skipped).",
                 [("Cancel", None), ("Re-apply", go)], focus=0)

    # --- Wi-Fi (Anbernic handhelds, task 5.12: replaces EmulationStation's Wi-Fi screen) --------
    KB_PAGES = (("1234567890", "qwertyuiop", "asdfghjkl-", "zxcvbnm_.@"),
                ("!@#$%^&*()", "QWERTYUIOP", "ASDFGHJKL+", "ZXCVBNM=,?"),
                ("1234567890", "~`|\\{}[]<>", "\"';:/?!+=*", "#$%^&()_,@"))
    KB_X, KB_W, KB_TOP, KB_STEP, KB_H = 140, 1000, 300, 68, 58

    def open_wifi(self):
        self.go("wifi", focus=0)
        self.wifi_refresh(rescan=True)

    def wifi_refresh(self, rescan=False):
        if getattr(self, "_wifi_thread", None) is not None and self._wifi_thread.is_alive():
            return
        old = dict(self.wifi or {})
        self.wifi = dict(old, scanning=True)

        def work():
            try:
                on = wifi.radio_on()
                status = wifi.status()
                nets = wifi.scan(rescan) if on else []
                self.wifi = dict(on=on, status=status, nets=nets, scanning=False)
            except Exception as exc:
                traceback.print_exc()
                self.wifi = dict(old, scanning=False)
                self.error = f"Wi-Fi: {exc}"
        self._wifi_thread = threading.Thread(target=work, daemon=True)
        self._wifi_thread.start()

    def draw_wifi(self):
        w = self.wifi or {}
        on = w.get("on", True)
        state, name, ip = w.get("status") or ("", "", "")
        if not on:
            sub = "Wi-Fi is off."
        elif w.get("status") is None:
            sub = "Checking…"
        elif state == "connected":
            sub = f"Connected to {name}" + (f"  ·  {ip}" if ip else "")
        else:
            sub = (state or "not connected").capitalize() + "."
        self.header("Wi-Fi", sub)
        s = self.scr
        rows = [("toggle", None)]
        if on:
            rows.append(("scan", None))
            rows += [("net", n) for n in w.get("nets", [])]
        top, step, height, visible = (222, 68, 56, 6) if self.scr.handheld else (222, 50, 44, 8)
        focus = self.focus.get("wifi", 0)
        first = self.scroll.get("wifi", 0)
        if focus < len(rows):
            first = min(max(first, focus - visible + 1), focus)
        first = max(0, min(first, max(0, len(rows) - visible)))
        self.scroll["wifi"] = first
        for n, (kind, net) in enumerate(rows):
            if not first <= n < first + visible:
                self.items.append(Item("hidden", None))
                continue
            y = top + (n - first) * step
            rect = (260, y, 760, height)
            if kind == "toggle":
                self.items.append(Item("row", rect, self.wifi_toggle))
                s.row(*rect, "Wi-Fi", focused=self.focused(n), value="On" if on else "Off", label_size=20)
            elif kind == "scan":
                self.items.append(Item("row", rect, lambda: self.wifi_refresh(rescan=True)))
                s.row(*rect, "Searching…" if w.get("scanning") else "Search again", focused=self.focused(n),
                      centered=True, label_size=18)
            else:
                self.items.append(Item("row", rect, lambda net=net: self.wifi_select(net)))
                note = ("Connected" if net["connected"] else "Saved" if net["saved"] else
                        "Not supported here" if net["unsupported"] else
                        "Needs a password" if net["key"] else "Open network")
                s.row(*rect, net["ssid"], focused=self.focused(n), value=f"{net['signal']}%",
                      secondary=note, secondary_color=GOLD if net["connected"] else MUTED,
                      label_size=18, secondary_size=13)
        if on and not w.get("nets") and not w.get("scanning") and w.get("status") is not None:
            s.text("No networks found. Choose Search again.", 260, top + 2 * step + 8, 18, MUTED)
        if len(rows) > visible:
            s.text(f"{first + 1}-{min(len(rows), first + visible)} of {len(rows)}", 1030, top + 4, 14, MUTED)
        self.footer(apply_buttons=False)

    def wifi_toggle(self):
        on = not (self.wifi or {}).get("on", True)

        def work():
            try:
                wifi.set_radio(on)
                if on:
                    time.sleep(3)                 # give the radio a moment before searching
                self.notice = "Wi-Fi is on." if on else "Wi-Fi is off."
                self.error = ""
                self._after = lambda: self.wifi_refresh(rescan=on)
            except Exception as exc:
                traceback.print_exc()
                self.error = f"Wi-Fi: {exc}"
            finally:
                self.busy = None
        self._start("Switching Wi-Fi on…" if on else "Switching Wi-Fi off…", work, note="Please wait.")

    def wifi_job(self, text, fn):
        def work():
            try:
                self.notice = fn() or ""
                self.error = ""
            except Exception as exc:
                traceback.print_exc()
                self.error = f"Wi-Fi: {exc}"
            finally:
                self._after = lambda: self.wifi_refresh(rescan=False)
                self.busy = None
        self._start(text, work, note="Please wait.")

    def wifi_select(self, net):
        ssid = net["ssid"]
        if net["unsupported"]:
            self.error = f"{ssid} uses enterprise or WEP security, which this menu cannot set up."
            return
        forget = ("Forget", lambda: self.wifi_job("Forgetting " + ssid + "…",
                                                  lambda: (wifi.forget(net), f"Forgot {ssid}.")[1]))
        if net["connected"]:
            buttons = [("Cancel", None), ("Disconnect", lambda: self.wifi_job(
                "Disconnecting…", lambda: (wifi.disconnect(), f"Disconnected from {ssid}.")[1]))]
            if net["saved"]:
                buttons.insert(1, forget)
            self.ask(ssid, "You are connected to this network.", buttons, focus=0)
        elif net["saved"]:
            self.ask(ssid, "This network is saved.", [("Cancel", None), forget,
                     ("Connect", lambda: self.wifi_connect(net, None))], focus=2)
        elif not net["key"]:
            self.wifi_connect(net, None)
        else:
            self.open_keyboard(net)

    def wifi_connect(self, net, password):
        def work():
            try:
                self.notice = wifi.connect(net, password)
                self.error = ""
                self._after = self._keyboard_done
            except Exception as exc:
                traceback.print_exc()
                self.notice = ""
                if password is None and net["key"]:          # saved password no longer works
                    self._after = lambda: self.open_keyboard(net, f"Could not connect: {exc}")
                elif password is None:
                    self.error = f"Could not connect: {exc}"
                    self._after = lambda: self.wifi_refresh(rescan=False)
                else:                                         # stay on the keyboard, keep the text
                    self.error = f"Could not connect: {exc}"
            finally:
                self.busy = None
        self._start(f"Connecting to {net['ssid']}…", work, note="Please wait. This can take up to a minute.")

    def _keyboard_done(self):
        if self.screen == "keyboard":                 # back to the list, keeping the "Connected" note
            self.screen, self.state = self.stack.pop() if self.stack else ("wifi", {})
        self.wifi_refresh(rescan=False)

    def open_keyboard(self, net, error=""):
        self.go("keyboard", net=net, text="", page=0, show=False, r=1, c=0)
        self.error = error

    def _kb_special(self):
        """Bottom row of the keyboard: (label, width, action name) with x positions."""
        st = self.state
        keys = [("abc" if st["page"] == 1 else "ABC", 150, "shift"),
                ("abc" if st["page"] == 2 else "#+=", 150, "sym"),
                ("Space", 220, "space"), ("Delete", 150, "delete"),
                ("Hide" if st["show"] else "Show", 130, "show"), ("Connect", 160, "connect")]
        gap = (self.KB_W - sum(k[1] for k in keys)) / (len(keys) - 1)
        out, x = [], self.KB_X
        for label, width, name in keys:
            out.append((label, x, width, name))
            x += width + gap
        return out

    def draw_keyboard(self):
        st = self.state
        self.header("Password for " + st["net"]["ssid"], "A: type   B: delete   Y: ABC   X: #+=   Start: connect")
        s = self.scr
        page = self.KB_PAGES[st["page"]]
        # Password field
        s.rect(self.KB_X, 214, self.KB_W, 60, PANEL)
        s.frame(self.KB_X, 214, self.KB_W, 60, GOLD, 2)
        shown = st["text"] if st["show"] else "•" * len(st["text"])
        while shown and s.measure(shown + "_", 28)[0] > self.KB_W - 80:
            shown = shown[1:]                          # long password: show its end
        s.text(shown + "_", self.KB_X + 18, 226, 28, TEXT)
        s.text_right(f"{len(st['text'])}", self.KB_X + self.KB_W - 14, 234, 16, MUTED)
        kw = (self.KB_W - 9 * 8) / 10
        for r, chars in enumerate(page):
            y = self.KB_TOP + r * self.KB_STEP
            for c, ch in enumerate(chars):
                x = self.KB_X + c * (kw + 8)
                focused = st["r"] == r and st["c"] == c and not self.busy and not self.confirm
                s.row(x, y, kw, self.KB_H, ch, focused=focused, centered=True, label_size=26)
        y = self.KB_TOP + len(page) * self.KB_STEP
        for n, (label, x, width, name) in enumerate(self._kb_special()):
            focused = st["r"] == len(page) and st["c"] == n and not self.busy and not self.confirm
            active = (name == "shift" and st["page"] == 1) or (name == "sym" and st["page"] == 2)
            s.row(x, y, width, self.KB_H, label, focused=focused, centered=True, label_size=20,
                  primary=name == "connect", selected=active)
        s.text("D-pad: move   B with an empty password: back", 140, FOOTER_Y + 50, 14, MUTED)

    def kb_key(self, key):
        st = self.state
        page = self.KB_PAGES[st["page"]]
        special = self._kb_special()
        nrows = len(page) + 1
        r, c = st["r"], st["c"]
        kw = (self.KB_W - 9 * 8) / 10

        def centre(row, col):
            if row == len(page):
                _, x, width, _ = special[col]
                return x + width / 2
            return self.KB_X + col * (kw + 8) + kw / 2

        def nearest(row, cx):
            if row == len(page):
                return min(range(len(special)), key=lambda i: abs(special[i][1] + special[i][2] / 2 - cx))
            return max(0, min(len(page[row]) - 1, int((cx - self.KB_X) // (kw + 8))))

        if key in (ui.UP, ui.DOWN):
            cx = centre(r, c)
            r = (r + (-1 if key == ui.UP else 1)) % nrows
            c = nearest(r, cx)
        elif key in (ui.LEFT, ui.RIGHT):
            size = len(special) if r == len(page) else len(page[r])
            c = (c + (-1 if key == ui.LEFT else 1)) % size
        elif key == ui.SELECT:
            if r < len(page):
                self.kb_type(page[r][c])
            else:
                self.kb_action(special[c][3])
        elif key == ui.BACK:
            if st["text"]:
                st["text"] = st["text"][:-1]
            else:
                self.back()
                return
        elif key == ui.BUTTON_Y:
            self.kb_action("shift")
        elif key == ui.BUTTON_X:
            self.kb_action("sym")
        elif key == ui.START:
            self.kb_action("connect")
        st["r"], st["c"] = r, c

    def kb_type(self, ch):
        st = self.state
        if len(st["text"]) < 63:
            st["text"] += ch
            self.error = ""

    def kb_action(self, name):
        st = self.state
        if name == "shift":
            st["page"] = 0 if st["page"] == 1 else 1
        elif name == "sym":
            st["page"] = 0 if st["page"] == 2 else 2
        elif name == "space":
            self.kb_type(" ")
        elif name == "delete":
            st["text"] = st["text"][:-1]
        elif name == "show":
            st["show"] = not st["show"]
        elif name == "connect":
            if len(st["text"]) < 8:
                self.error = "Wi-Fi passwords have at least 8 characters."
            else:
                self.wifi_connect(st["net"], st["text"])

    def draw_confirm(self):
        s, c = self.scr, self.confirm
        s.rect_full((0, 0, 0), 120)
        width = 740 if len(c["buttons"]) > 2 else 560
        left, top = (ui.WIDTH - width) / 2, 250
        s.rect(left, top, width, 220, PANEL)
        s.frame(left, top, width, 220, GOLD, 3)
        s.text_fit(c["title"], left + 32, top + 28, width - 64, 30)
        s.text_fit(c["text"], left + 32, top + 81, width - 64, 18, MUTED)
        bw, gap = 180, 24
        bl = 640 - (len(c["buttons"]) * bw + (len(c["buttons"]) - 1) * gap) / 2
        for n, (label, _) in enumerate(c["buttons"]):
            r = (bl + n * (bw + gap), top + 136, bw, 52)
            s.row(*r, label, focused=False, centered=True, primary=n == c["focus"])
            if n == c["focus"]:
                s.frame(r[0] - 4, r[1] - 4, r[2] + 8, r[3] + 8, GOLD, 3)

    # --- input ---------------------------------------------------------------------------
    def handle(self, key):
        if key == ui.QUIT:
            self._stop(RETURN)
            return
        if self.busy:
            return
        if self.confirm:
            c = self.confirm
            if key in (ui.LEFT, ui.UP):
                c["focus"] = (c["focus"] - 1) % len(c["buttons"])
            elif key in (ui.RIGHT, ui.DOWN):
                c["focus"] = (c["focus"] + 1) % len(c["buttons"])
            elif key == ui.BACK:
                self.confirm = None
            elif key == ui.SELECT:
                fn = c["buttons"][c["focus"]][1]
                self.confirm = None
                if fn:
                    fn()
            return
        if self.screen == "keyboard":
            self.kb_key(key)
            return
        items = self.items
        if not items:
            if key == ui.BACK:
                self.back()
            return
        f = self.focus.get(self.screen, 0)
        f = min(f, len(items) - 1)
        item = items[f]
        buttons = [n for n, it in enumerate(items) if it.kind == "button"]
        if key == ui.BACK:
            self.back()
        elif key in (ui.UP, ui.DOWN):
            step = -1 if key == ui.UP else 1
            if item.kind == "button" and self.screen != "home":
                if step < 0:
                    rows = [n for n, it in enumerate(items) if it.kind not in ("button",)]
                    f = rows[-1] if rows else f
            else:
                f = (f + step) % len(items) if self.screen == "home" else max(0, min(len(items) - 1, f + step))
            self.focus[self.screen] = f
        elif key in (ui.LEFT, ui.RIGHT):
            d = -1 if key == ui.LEFT else 1
            if item.kind == "option":
                self.change(item.option, d)
            elif item.kind == "button" and buttons:
                i = buttons.index(f) if f in buttons else 0
                self.focus[self.screen] = buttons[max(0, min(len(buttons) - 1, i + d))]
        elif key in (ui.PAGE_UP, ui.PAGE_DOWN):
            rows = [n for n, it in enumerate(items) if it.kind != "button"]
            if rows:
                f = max(rows[0], min(rows[-1], f + (-10 if key == ui.PAGE_UP else 10)))
                self.focus[self.screen] = f
        elif key == ui.SELECT and item.action:
            item.action()

    def _signature(self):
        """What background work can change on screen; redraw only when it changes."""
        return (self.busy, self.engine is None, self.error, self.notice,
                str(getattr(self, "hw_rows", None)), str(getattr(self, "decoding", None)), str(self.wifi))

    def run(self):
        dirty = True
        seen = None
        repaint = 0      # extra redraws after a background change (Gaming Mode can drop a lone frame)
        while self.running:
            if dirty or repaint:
                self.draw()
                seen = self._signature()
                dirty = False
                repaint = max(0, repaint - 1)
            fast = (self.busy or self.engine is None or self.info_loading() or repaint
                    or (self.wifi or {}).get("scanning"))
            keys = self.scr.wait_inputs(100 if fast else 1000)
            self._check_worker()
            video = getattr(self, "_video", None)
            if video is not None:
                if self.screen != "themes":
                    video.request(None)
                elif video.tick():                 # a new video frame arrived
                    dirty = True
            after = getattr(self, "_after", None)
            if after and not self.busy:
                self._after = None
                self.scr.drain()
                after()
                dirty = True
            for n, key in enumerate(keys):
                if n:
                    self.draw()      # several presses at once: refresh the focus/scroll between them
                self.handle(key)
                dirty = True
                if not self.running:
                    break
            if self._signature() != seen:
                dirty = True
                repaint = 3
        return self.result

    def close(self):
        if getattr(self, "_video", None) is not None:
            self._video.close()
        self.scr.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", default=os.environ.get("RETROFE_PATH", "."), help="CoinOPS content folder")
    p.add_argument("--assets", default=str(HERE / "assets"))
    p.add_argument("--font", default=str(HERE / "assets/DejaVuSans.ttf"))
    p.add_argument("--windowed", action="store_true")
    p.add_argument("--width", type=int, default=ui.WIDTH)
    p.add_argument("--height", type=int, default=ui.HEIGHT)
    p.add_argument("--screenshots", help="render every screen to this folder and quit (testing)")
    args = p.parse_args()
    menu = Menu(args)
    try:
        if args.screenshots:
            return screenshots(menu, Path(args.screenshots))
        return menu.run()
    finally:
        menu.close()


def screenshots(menu, out):
    """Test helper: draw each screen once (offscreen) and save PNGs."""
    out.mkdir(parents=True, exist_ok=True)
    while menu.engine is None and not menu.error:
        time.sleep(0.05)
    menu.draw(out / "1-home.png")
    menu.go("config", focus=0)
    menu.draw(out / "2-config.png")
    menu.notice = "Settings saved. They are used when you return to CoinOPS."
    menu.draw(out / "2b-config-notice.png")
    menu.notice = ""
    for n, sec in enumerate(menu.engine.sections):
        menu.screen, menu.stack = "config", []
        menu.open_section(sec)
        if sec.get("kind") == "themes":
            menu.draw()                              # starts the preview video
            for _ in range(60):
                time.sleep(0.05)
                if menu._video is not None and menu._video.tick():
                    break
        menu.draw(out / f"3-{n}-{sec['id']}.png")
    menu.screen = "section"
    menu.state = {"section": menu.engine.sections[2]}
    menu.focus["section"] = 1
    menu.change(menu.engine.sections[2]["options"][1], 1)
    menu.draw(out / "4-pending.png")
    menu.screen, menu.stack = "config", []
    menu.back()
    menu.draw(out / "4b-leave-config.png")
    menu.confirm = None
    menu.finish(RETURN)
    menu.draw(out / "5-confirm.png")
    menu.confirm = None
    menu.load_info()
    menu._info_thread.join(15)
    menu.go("info")
    menu.draw(out / "6-info.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
