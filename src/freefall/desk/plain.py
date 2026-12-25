"""The panel in an ordinary Tk window, with square or Windows' own round
corners: used where glass.py cannot show it. Also the real text box, which both
of them lay over the drawn one while the user types.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from typing import Any

from PIL import Image, ImageTk

from . import look, win
from .paint import TEXT

FAMILIES = ("Segoe UI Variable Text", "Segoe UI", "Open Sans", "DejaVu Sans")
KEYS = {
    "Tab": "tab", "ISO_Left_Tab": "tab", "Escape": "escape", "Return": "return", "KP_Enter": "return",
    "space": "space", "Up": "up", "Down": "down",
}  # fmt: skip
AWAY = "+-20000+-20000"  # off every screen: a hidden window would lose the keyboard


def hexed(color: look.RGB) -> str:
    return "#%02x%02x%02x" % color


class Box:
    """A real text box, so that the cursor, selecting, pasting, spelling
    corrections and other scripts work as everywhere else."""

    def __init__(self, root: tk.Tk, panel: Any):
        self.root, self.panel = root, panel
        self.top = top = tk.Toplevel(root)
        top.withdraw()
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        self.words = tk.StringVar(top)
        self.entry = tk.Entry(top, bd=0, highlightthickness=0, textvariable=self.words)
        self.entry.pack(fill="both", expand=True)
        self.words.trace_add("write", lambda *_: panel.typed(self.words.get()))
        self.entry.bind("<KeyPress>", self._key)
        self.entry.bind("<KeyRelease>", lambda e: panel.key_up(KEYS.get(e.keysym, "")))
        self.entry.bind("<FocusOut>", lambda e: root.after(40, self._look))
        self.entry.bind("<FocusIn>", lambda e: self._came())
        top.update_idletasks()
        self.hwnd = win.panel_window(top.winfo_id())
        win.keep_out_of_the_way(self.hwnd, rounded=False)
        self.before = 0  # the window that had the keyboard before
        self.open = False
        self._at: str | None = None
        self.colors()

    def colors(self) -> None:
        painter = self.panel.painter
        if painter is None:
            return
        t, have = painter.theme, tkfont.families(self.root)
        family = next((f for f in FAMILIES if f in have), "TkDefaultFont")
        self.entry.configure(
            font=tkfont.Font(self.root, family=family, size=-painter.type.px(TEXT)),
            bg=hexed(t.sunken), fg=hexed(t.ink), insertbackground=hexed(t.ink), insertwidth=max(1, round(painter.scale)),
            selectbackground=hexed(t.button), selectforeground=hexed(t.on_button),
        )  # fmt: skip
        self.top.configure(bg=hexed(t.sunken))

    def _key(self, e: tk.Event) -> str | None:
        name = KEYS.get(e.keysym)
        shift = bool(e.state & 1) or e.keysym == "ISO_Left_Tab"
        if name and self.panel.key(name, shift):
            return "break"
        return None if self.panel.focus == "box" else "break"  # a button has the keyboard, not the text

    def _came(self) -> None:
        if self.open and not self.panel.has_keys:
            self.panel.take_keyboard()

    def _look(self) -> None:
        """The keyboard went elsewhere; to our own window it may come right back."""
        here = win.foreground() == self.hwnd if win.WIN else self.root.focus_get() is not None
        if self.open and not here:
            self._close()
            self.panel.lost_keyboard()

    def take(self) -> None:
        front = win.foreground()
        if front and win.window_pid(front) != win.window_pid(self.hwnd):
            self.before = front
        if self.words.get() != self.panel.text:
            self.words.set(self.panel.text)
        if not self.open:
            self.open, self._at = True, None
            self.top.geometry(AWAY)
            self.top.deiconify()
        self.top.lift()
        win.bring_forward(self.hwnd)
        self.entry.focus_force()
        self.entry.icursor("end")

    def give_back(self) -> None:
        if self.open and self.before:
            win.bring_forward(self.before)
        self._close()

    def _close(self) -> None:
        self.open = False
        self.top.withdraw()

    def empty(self) -> None:
        self.words.set("")

    def place(self, box: tuple[int, int, int, int] | None, shown: bool) -> None:
        if not self.open:
            return
        at = f"{box[2] - box[0]}x{box[3] - box[1]}+{box[0]}+{box[1]}" if box and shown else AWAY
        if at != self._at:
            self._at = at
            self.top.geometry(at)


class Plain:
    """What the panel needs from a window. Everything here runs on Tk's thread."""

    def __init__(self, root: tk.Tk, panel: Any):
        self.root, self.panel = root, panel
        self.top = top = tk.Toplevel(root)
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        self.label = tk.Label(top, bd=0, highlightthickness=0)
        self.label.pack()
        self.photo: ImageTk.PhotoImage | None = None
        self.label.bind("<Motion>", lambda e: panel.point(e.x_root, e.y_root))
        self.label.bind("<Leave>", lambda e: panel.left())
        self.label.bind("<ButtonPress-1>", lambda e: panel.press(e.x_root, e.y_root))
        self.label.bind("<ButtonRelease-1>", lambda e: panel.release(e.x_root, e.y_root))
        top.update_idletasks()
        hwnd = win.panel_window(top.winfo_id())
        win.keep_out_of_the_way(hwnd)
        self.scale = win.zoom(hwnd) if win.WIN else max(1.0, root.winfo_fpixels("1i") / 96)
        self.dark, self.calm = win.dark_mode(), win.calm_mode()
        self.box = Box(root, panel)

    def work(self, at: tuple[int, int] | None = None) -> tuple[int, int, int, int]:
        return win.work_area(at) or (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight() - 48)

    def show(self, stage: Any, x: int, y: int, redraw: bool) -> None:
        w, h = stage.size
        if redraw:
            self._paint(stage)
        self.top.geometry(f"{w}x{h}+{x}+{y}")

    def patch(self, stage: Any, boxes: list) -> None:
        self._paint(stage)

    def _paint(self, stage: Any) -> None:
        w, h = stage.size
        color, strength = stage.scene.edge
        picture = stage.picture.copy()
        edge = look.outline(w, h, 0, max(1, round(self.scale))) if w > 4 and h > 4 else Image.new("L", (w, h))
        picture.paste(color, (0, 0), edge.point([round(i * strength) for i in range(256)]))
        if self.photo is None or (self.photo.width(), self.photo.height()) != (w, h):
            self.photo = ImageTk.PhotoImage(picture, master=self.root)
            self.label.configure(image=self.photo)
        else:
            self.photo.paste(picture)

    def aim(self, x: float, y: float) -> None:
        """Without see-through windows there is no marker: it would cover the place."""

    def place_box(self, box: tuple[int, int, int, int] | None, shown: bool) -> None:
        self.box.place(box, shown)

    def take_keyboard(self) -> None:
        self.box.take()

    def give_keyboard_back(self) -> None:
        self.box.give_back()

    def empty_box(self) -> None:
        self.box.empty()

    def opened(self) -> None:
        self.box.colors()

    def close(self) -> None:
        self.top.destroy()
