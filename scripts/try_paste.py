"""Tries pasting and typing against a real edit field, on Windows or Wine.

    python scripts/try_paste.py [texts]

Opens a window of its own with an edit field, puts made-up texts into it and
reads them back. It uses the keyboard and the clipboard for some seconds: do
not type meanwhile. Prints counts and times only, never a text."""

from __future__ import annotations

import ctypes
import random
import subprocess
import sys
import threading
import time
from ctypes import wintypes

from freefall.act import paste_win as P
from freefall.act import windows as W
from freefall.act.events import OSEvent
from freefall.desk import win

TITLE = "Freefall paste check"
u = ctypes.WinDLL("user32", use_last_error=True)
u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p]
u.SendMessageW.restype = ctypes.c_ssize_t
u.FindWindowW.restype = u.FindWindowExW.restype = u.CreateWindowExW.restype = wintypes.HWND
u.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]


def field() -> None:
    """The other program: one window with an edit field of many lines."""
    style = 0x10CF0000 | 0x00200000
    top = u.CreateWindowExW(0, "#32770", TITLE, style, 50, 50, 700, 400, None, None, None, None)
    edit = u.CreateWindowExW(0, "EDIT", "", 0x50001044, 0, 0, 680, 360, wintypes.HWND(top), None, None, None)
    u.SetForegroundWindow(wintypes.HWND(top))
    u.SetFocus(wintypes.HWND(edit))
    msg = wintypes.MSG()
    while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        u.TranslateMessage(ctypes.byref(msg))
        u.DispatchMessageW(ctypes.byref(msg))


def held(edit: int) -> str:
    n = u.SendMessageW(edit, 0x000E, 0, None)
    buf = ctypes.create_unicode_buffer(n + 1)
    u.SendMessageW(edit, 0x000D, n + 1, buf)
    return buf.value.replace("\r\n", "\n")


def empty(edit: int) -> None:
    u.SendMessageW(edit, 0x000C, 0, ctypes.create_unicode_buffer(""))


def arrived(edit: int, text: str, seconds: float) -> float | None:
    start = time.perf_counter()
    while held(edit) != text:
        if time.perf_counter() - start > seconds:
            return None
        time.sleep(0.001)
    return time.perf_counter()


def texts(n: int) -> list[str]:
    rnd = random.Random(7)
    words = "Größe façade Łódź mañana naïve crème 東京 Ωmega order 12/24/2026 $1,240.50 😀 👩‍💻 🇩🇪 it's (ok) #42 über Straße".split()
    out = []
    for i in range(n):
        size = rnd.choice((3, 5, 9, 20, 60))
        parts = [rnd.choice(words) for _ in range(size)]
        out.append(
            "".join(p + rnd.choice((" ", " ", " ", "\t", "\n" if i % 3 == 0 else " ")) for p in parts) + f"end{i}"
        )
    return out


def copy(p: P.Paster, items: list[tuple[int, bytes]]) -> None:
    """As another program would: from a window that is not the paster's."""
    while not p.u.OpenClipboard(None):
        time.sleep(0.005)
    p.u.EmptyClipboard()
    for number, data in items:
        p._set(number, data)
    p.u.CloseClipboard()


def copied(p: P.Paster, number: int = P.CF_UNICODETEXT) -> bytes:
    while not p.u.OpenClipboard(None):
        time.sleep(0.005)
    try:
        block = p.u.GetClipboardData(number)
        if not block:
            return b""
        data = ctypes.string_at(p.k.GlobalLock(block), p.k.GlobalSize(block))
        p.k.GlobalUnlock(block)
        return data
    finally:
        p.u.CloseClipboard()


def main() -> None:
    many = texts(int(sys.argv[1]) if len(sys.argv) > 1 else 50)
    other = subprocess.Popen([sys.executable, __file__, "--field"], stdin=subprocess.DEVNULL)
    try:
        top = edit = 0
        for _ in range(200):
            top = u.FindWindowW(None, TITLE) or 0
            if top and (edit := u.FindWindowExW(top, None, "EDIT", None) or 0):
                break
            time.sleep(0.05)
        time.sleep(0.5)
        win.bring_forward(top)
        assert edit and u.GetForegroundWindow() == top, "the check's own window is not in front"
        print("program", win.app_name(top), "class", win.window_class(top))

        P._paster = p = P.Paster()
        mine = P._wide("what the user had copied: ä 😀")
        copy(p, [(P.CF_UNICODETEXT, mine)])
        right = given = 0
        spent, calls = 0.0, []
        for text in many:
            empty(edit)
            t = time.perf_counter()
            if not P.paste_text(text):
                continue
            given += 1
            calls.append(time.perf_counter() - t)
            end = arrived(edit, text, 1.0)
            if end is not None:
                right += 1
                spent += end - t
        chars = sum(map(len, many))
        print(
            f"pasted {given} of {len(many)}, {right} arrived whole: {chars} characters, {chars / max(spent, 1e-9):.0f} a second"
        )
        print(
            f"paste_text took {1000 * sum(calls) / max(1, len(calls)):.0f} ms on average, {1000 * max(calls, default=0):.0f} at most"
        )
        t = time.perf_counter()
        p.settle()
        print(f"old content back after {time.perf_counter() - t:.2f} s: {copied(p) == mine}")

        for name, items in (
            ("a picture", [(8, b"\0" * 64)]),
            ("files", [(15, b"\0" * 32)]),
            ("a marked password", [(P.CF_UNICODETEXT, mine), (p._formats[P.EXCLUDE], b"\0" * 4)]),
        ):
            copy(p, items)
            empty(edit)
            ok = P.paste_text(many[0])
            print(
                f"{name} on the clipboard: typed instead {not ok}, untouched {copied(p, items[0][0])[:32] == items[0][1][:32]}"
            )

        # Another program that reads the clipboard all the time.
        copy(p, [(P.CF_UNICODETEXT, mine)])
        seen, end = set(), [False]

        def spy() -> None:
            here = u.CreateWindowExW(0, "STATIC", "", 0, 0, 0, 0, 0, None, None, None, None)
            while not end[0]:
                if p.u.OpenClipboard(here):
                    block = p.u.GetClipboardData(P.CF_UNICODETEXT)
                    if block and p.k.GlobalLock(block):
                        seen.add(ctypes.string_at(p.k.GlobalLock(block), p.k.GlobalSize(block)))
                        p.k.GlobalUnlock(block)
                    p.u.CloseClipboard()
                time.sleep(0.01)

        thread = threading.Thread(target=spy)
        thread.start()
        right = typed = 0
        b = W.WindowsBackend()
        for text in many[:10]:
            empty(edit)
            if not P.paste_text(text):
                typed += 1
                b.post(OSEvent("unicode", text=text))
            right += arrived(edit, text, 2.0) is not None
        end[0] = True
        thread.join()
        p.settle()
        print(
            f"with a program reading the clipboard: {right} of 10 whole, {typed} typed, old content back {copied(p) == mine}"
        )
        print(f"texts it was given: {len(seen - {mine, b''})}")

        for gap in (0.015, 0.005, 0.0):
            W.TYPE_GAP_S, right, spent = gap, 0, 0.0
            some = [t[:60] for t in many[:15]]
            for text in some:
                empty(edit)
                t = time.perf_counter()
                b.post(OSEvent("unicode", text=text))
                end_t = arrived(edit, text, 1.0)
                right += end_t is not None
                spent += (end_t or time.perf_counter()) - t
            print(
                f"typed {gap * 1000:.0f} ms apart: {right} of {len(some)} whole, {sum(map(len, some)) / spent:.0f} characters a second"
            )
    finally:
        other.kill()


if __name__ == "__main__":
    field() if "--field" in sys.argv else main()
