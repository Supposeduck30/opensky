"""Longer text on Windows goes in through the clipboard, in one step.

Typing sends one character every 15 ms (windows.py TYPE_GAP_S), because apps
lost characters when they came faster. A paste is one key press, however long
the text is. What was on the clipboard is put back afterwards.

The text is only promised to the clipboard (delayed rendering): Windows asks
for it when an app reads it. So Freefall knows when the app has it, and gives
it to nobody before that. The clipboard history, other devices and clipboard
tools are told to leave it alone; a tool that does not listen could read it in
the moment between the app's read and the old content's return.

Nothing in here is logged or written down, and what was on the clipboard is
kept in memory only until it is put back.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from collections.abc import Callable, Iterable
from ctypes import wintypes

from .._win32 import OUR_TAG

MIN_CHARS = 12  # shorter text is typed about as fast
READ_S = 1.0  # how long the app may take to read the text
# Some apps read twice, first to see what there is. What was there before must
# not come back between the two, or it would be pasted.
QUIET_S = 0.4
# An app that did not read in time may still get to its Ctrl+V. It finds
# nothing there: the text is being typed by then.
LATE_S = 3.0
OPEN_S = 0.25  # another program can have the clipboard open for a moment
MAX_KEPT = 4_000_000  # bytes of old content worth holding on to

TEXT_FIELDS = frozenset({"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"})  # never AXSecureTextField
MANY_LINES = frozenset({"AXTextArea"})

# By program file name and window class. In a terminal a pasted line can run;
# a remote desktop has a clipboard of its own, which gets the text late or
# never; a password manager shows secrets in ordinary fields.
KEEP_OUT = frozenset(
    # terminals
    "cmd conhost openconsole windowsterminal windowsterminalpreview wt powershell pwsh powershell_ise wsl wslhost bash "
    "ubuntu debian mintty alacritty wezterm wezterm-gui kitty ghostty rio warp hyper tabby terminus conemu conemu64 "
    "conemuc conemuc64 cmder putty puttytel superputty kitty_portable plink mobaxterm xshell securecrt termius "
    "solarputty bitvise bvssh bvterm fluentterminal waveterm teraterm ttermpro "
    # remote desktops and virtual machines
    "mstsc msrdc msrdcw windows365 rdcman mremoteng royalts remotedesktopmanager anydesk teamviewer rustdesk parsec "
    "parsecd vncviewer tvnviewer uvnc_viewer realvnc nxplayer nxclient splashtop srmanager strwinclt dwrcc "
    "screenconnect.windowsclient logmein wfica32 cdviewer selfservice vmware-view vmware-remotemks horizon-client vmware "
    "vmplayer vmconnect virtualbox virtualboxvm qemu-system-x86_64 moonlight "
    # password managers and Windows' own password window
    "keepass keepassxc keeperpasswordmanager pwsafe 1password bitwarden dashlane lastpass protonpass enpass nordpass roboform credentialuibroker "
    "consent".split()
)
KEEP_OUT_CLASSES = frozenset(
    c.casefold()
    for c in (
        "ConsoleWindowClass",
        "PseudoConsoleWindow",
        "CASCADIA_HOSTING_WINDOW_CLASS",
        "VirtualConsoleClass",
        "mintty",
        "PuTTY",
        "KiTTY",
        "org.wezfurlong.wezterm",
        "TscShellContainerClass",
        "TscShellAxHostClass",
        "IHWindowClass",
        "Transparent Windows Client",
        "TV_CClientWindowClass",
        "vncviewer",
        "TvnWindowClass",
        "Credential Dialog Xaml Host",
    )
)


def may_paste(window_class: str, program: str | None, role: str | None) -> bool:
    """Whether text may go into this place through the clipboard: only a field
    that is known to be an ordinary one, in a program that is known by name
    (Windows does not name one that runs as administrator)."""
    name = (program or "").casefold().removesuffix(".exe")
    if not name or not window_class or role not in TEXT_FIELDS:
        return False
    return name not in KEEP_OUT and window_class.casefold() not in KEEP_OUT_CLASSES


def split(text: str, role: str | None) -> tuple[str, str]:
    """(what may be pasted, what is typed after it). Return and Tab at the end
    are keys that send or move on, so they stay keys; in a field of one line
    every one of them is."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if role in MANY_LINES:
        body = text.rstrip("\n\t")
    else:
        body = text[: min((i for i in (text.find("\n"), text.find("\t")) if i >= 0), default=len(text))]
    # Other control characters are nothing a paste should carry.
    if len(body) < MIN_CHARS or any(ord(c) < 32 and c not in "\n\t" or c == "\x7f" for c in body):
        return "", text
    return body, text[len(body) :]


def paste_first(
    text: str, window_class: str, program: str | None, role: str | None, stop: Callable[[], bool] | None = None
) -> str:
    """Paste as much of `text` as may be pasted here; what comes back is still
    to be typed ("" when all of it is in)."""
    body, rest = split(text, role)
    if body and may_paste(window_class, program, role) and paste_text(body, stop):
        return rest
    return text


# ------------------------------------------------------------- what was there
CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT, CF_LOCALE = 1, 7, 13, 16
WITH_TEXT = frozenset({CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT, CF_LOCALE})
KEPT = frozenset({"html format", "rich text format", "csv"})
# Notes that programs leave next to a copied text; nothing is lost without them.
NOT_MISSED = frozenset(
    {
        "chromium internal source rfh token",
        "chromium internal source url",
        "chromium web custom mime data format",
        "text/html",
        "text/x-moz-url-priv",
        "text/_moz_htmlcontext",
        "text/_moz_htmlinfo",
        "rich text format without objects",
        "rtf as text",
        "dataobject",
        "ole private data",
    }
)
OURS = "Freefall"
EXCLUDE, HISTORY, CLOUD = (
    "ExcludeClipboardContentFromMonitorProcessing",
    "CanIncludeInClipboardHistory",
    "CanUploadToCloudClipboard",
)
MARKS = frozenset(m.casefold() for m in (OURS, EXCLUDE, HISTORY, CLOUD))


def keepable(formats: Iterable[tuple[int, str]]) -> list[int] | None:
    """The formats (number, name) to hold on to so the old content can be put
    back, or None when it cannot: pictures, files, anything not known, and
    what a program asked others to leave alone, such as a copied password."""
    kept, marked, ours = [], False, False
    for number, name in formats:
        low = name.casefold()
        if low in MARKS:
            marked, ours = True, ours or low == OURS.casefold()
        elif number in (CF_UNICODETEXT, CF_LOCALE) or low in KEPT:
            kept.append(number)
        elif number not in WITH_TEXT and low not in NOT_MISSED:
            return None
    return None if marked and not ours else kept


# ------------------------------------------------------------------- Windows
WM_RENDERFORMAT, WM_RENDERALLFORMATS, WM_APP = 0x0305, 0x0306, 0x8000
VK_CONTROL, VK_V = 0x11, 0x56
MODIFIERS = (0x10, 0x11, 0x12, 0x5B, 0x5C)  # Shift, Ctrl, Alt, both Windows keys


class _Paste:
    """One paste, between the thread that asks and the one that has the window."""

    def __init__(self, text: str, stop: Callable[[], bool] | None):
        self.text = text
        self.stop = stop
        self.done = threading.Event()
        self.ok = False
        self._lock = threading.Lock()
        self._given_up = self._started = False

    def start(self) -> bool:
        """Just before Ctrl+V: whether anybody still waits for it."""
        with self._lock:
            self._started = not self._given_up
            return self._started

    def give_up(self) -> bool:
        """Whether that came before Ctrl+V."""
        with self._lock:
            self._given_up = not self._started
            return self._given_up

    def end(self, ok: bool) -> None:
        self.ok = ok
        self.done.set()


class Paster:
    """Owns the clipboard while a text is on it, on a thread of its own: an
    app that reads waits for this thread's window to answer."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Windows only")
        self._bind()
        self._jobs: list[_Paste] = []
        self._ready = threading.Event()
        self._idle = threading.Event()  # what was there is back
        self._idle.set()
        self._hwnd = 0
        self._text: str | None = None  # given to the app that asks
        self._front_pids: set[int] = set()
        self._sent = False
        self._read_at: float | None = None
        self._old: list[tuple[int, bytes]] | None = None
        self._deaf: set[int] = set()  # windows that did not read a paste: type there
        self._thread = threading.Thread(target=self._run, name="freefall-paste", daemon=True)
        self._thread.start()
        self._ready.wait(2)

    def _bind(self) -> None:
        self.u = u = ctypes.WinDLL("user32", use_last_error=True)
        self.k = k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.a = a = ctypes.WinDLL("advapi32", use_last_error=True)
        W, P = wintypes, ctypes.c_void_p
        self._proc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        self._enum_type = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        for lib, name, result, args in (
            (u, "DefWindowProcW", ctypes.c_ssize_t, [W.HWND, W.UINT, W.WPARAM, W.LPARAM]),
            (
                u,
                "CreateWindowExW",
                W.HWND,
                [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, *[ctypes.c_int] * 4, W.HWND, P, P, P],
            ),
            (u, "PostMessageW", W.BOOL, [W.HWND, W.UINT, W.WPARAM, W.LPARAM]),
            (u, "PeekMessageW", W.BOOL, [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT]),
            (u, "DispatchMessageW", ctypes.c_ssize_t, [ctypes.POINTER(W.MSG)]),
            (u, "MsgWaitForMultipleObjects", W.DWORD, [W.DWORD, P, W.BOOL, W.DWORD, W.DWORD]),
            (u, "OpenClipboard", W.BOOL, [W.HWND]),
            (u, "CloseClipboard", W.BOOL, []),
            (u, "EmptyClipboard", W.BOOL, []),
            (u, "EnumClipboardFormats", W.UINT, [W.UINT]),
            (u, "GetClipboardFormatNameW", ctypes.c_int, [W.UINT, W.LPWSTR, ctypes.c_int]),
            (u, "RegisterClipboardFormatW", W.UINT, [W.LPCWSTR]),
            (u, "GetClipboardData", W.HANDLE, [W.UINT]),
            (u, "SetClipboardData", W.HANDLE, [W.UINT, W.HANDLE]),
            (u, "GetClipboardOwner", W.HWND, []),
            (u, "GetOpenClipboardWindow", W.HWND, []),
            (u, "GetForegroundWindow", W.HWND, []),
            (u, "GetWindowThreadProcessId", W.DWORD, [W.HWND, ctypes.POINTER(W.DWORD)]),
            (u, "EnumChildWindows", W.BOOL, [W.HWND, self._enum_type, W.LPARAM]),
            (u, "GetAsyncKeyState", ctypes.c_short, [ctypes.c_int]),
            (u, "MapVirtualKeyW", W.UINT, [W.UINT, W.UINT]),
            (k, "GlobalAlloc", W.HGLOBAL, [W.UINT, ctypes.c_size_t]),
            (k, "GlobalLock", P, [W.HGLOBAL]),
            (k, "GlobalUnlock", W.BOOL, [W.HGLOBAL]),
            (k, "GlobalSize", ctypes.c_size_t, [W.HGLOBAL]),
            (k, "GlobalFree", W.HGLOBAL, [W.HGLOBAL]),
            (k, "GetModuleHandleW", W.HMODULE, [W.LPCWSTR]),
            (k, "OpenProcess", W.HANDLE, [W.DWORD, W.BOOL, W.DWORD]),
            (k, "GetCurrentProcess", W.HANDLE, []),
            (k, "CloseHandle", W.BOOL, [W.HANDLE]),
            (a, "OpenProcessToken", W.BOOL, [W.HANDLE, W.DWORD, ctypes.POINTER(W.HANDLE)]),
            (a, "GetTokenInformation", W.BOOL, [W.HANDLE, ctypes.c_int, P, W.DWORD, ctypes.POINTER(W.DWORD)]),
            (a, "GetSidSubAuthorityCount", ctypes.POINTER(ctypes.c_ubyte), [P]),
            (a, "GetSidSubAuthority", ctypes.POINTER(W.DWORD), [P, W.DWORD]),
        ):
            f = getattr(lib, name)
            f.restype, f.argtypes = result, args

    # -------------------------------------------------- called by other threads
    def paste(self, text: str, stop: Callable[[], bool] | None = None) -> bool:
        if not self._hwnd or not text:
            return False
        job = _Paste(text, stop)
        self._jobs.append(job)
        self.u.PostMessageW(self._hwnd, WM_APP, 0, 0)
        # A program that takes its time to hand over the old content holds up
        # the other thread, not this one.
        if not job.done.wait(OPEN_S * 2) and job.give_up():
            return False
        job.done.wait(READ_S + 1)
        return job.ok

    def settle(self) -> None:
        """Wait until what was on the clipboard is back, for a step that uses it."""
        if threading.current_thread() is not self._thread:
            self._idle.wait(LATE_S + 1)

    # -------------------------------------------------------- the window's thread
    def _run(self) -> None:
        class WNDCLASS(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("proc", self._proc_type),
                ("a", ctypes.c_int),
                ("b", ctypes.c_int),
                ("instance", wintypes.HINSTANCE),
                ("icon", wintypes.HANDLE),
                ("cursor", wintypes.HANDLE),
                ("back", wintypes.HANDLE),
                ("menu", wintypes.LPCWSTR),
                ("name", wintypes.LPCWSTR),
            ]

        try:
            self._proc = self._proc_type(self._message)  # held: Windows only has its address
            here = self.k.GetModuleHandleW(None)
            wc = WNDCLASS(proc=self._proc, instance=here, name="FreefallPaste")
            self.u.RegisterClassW(ctypes.byref(wc))
            self._formats = {m: self.u.RegisterClipboardFormatW(m) for m in (OURS, EXCLUDE, HISTORY, CLOUD)}
            only_messages = wintypes.HWND(-3)
            self._hwnd = (
                self.u.CreateWindowExW(0, "FreefallPaste", "", 0, 0, 0, 0, 0, only_messages, None, here, None) or 0
            )
        finally:
            self._ready.set()
        while self._hwnd:
            if not self._jobs:
                self._pump(None)
            while self._jobs:
                job = self._jobs.pop(0)
                try:
                    ok = self._do(job)
                except Exception:
                    ok = False
                job.end(ok)
            if self._old is not None:
                # Another paste in the meantime takes over what is held.
                self._pump_until(time.monotonic() + (QUIET_S if self._text else LATE_S), lambda: bool(self._jobs))
                if not self._jobs:
                    self._put_back()

    def _pump(self, seconds: float | None) -> None:
        """Wait for messages, at most this long, and answer them."""
        msg = wintypes.MSG()
        wait = 0xFFFFFFFF if seconds is None else max(0, int(seconds * 1000))
        self.u.MsgWaitForMultipleObjects(0, None, False, wait, 0x04FF)
        while self.u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            self.u.DispatchMessageW(ctypes.byref(msg))

    def _pump_until(self, end: float, done: Callable[[], bool]) -> bool:
        while not done():
            left = end - time.monotonic()
            if left <= 0:
                return False
            self._pump(min(left, 0.05))
        return True

    def _message(self, hwnd, message, wparam, lparam):
        try:
            if message == WM_RENDERFORMAT:
                if self._text is not None and self._sent and self._is_the_app():
                    self._set(CF_UNICODETEXT, _wide(self._text))
                    self._read_at = time.monotonic()
                return 0
            if message == WM_RENDERALLFORMATS:
                return 0  # Freefall is closing: the text goes with it
        except Exception:
            return 0
        return self.u.DefWindowProcW(hwnd, message, wparam, lparam)

    def _is_the_app(self) -> bool:
        """Whether the program reading is the one that was pasted into. Some
        open the clipboard without a window, and then it cannot be told."""
        reader = self.u.GetOpenClipboardWindow()
        return not reader or self._pid(reader) in self._front_pids

    def _pid(self, hwnd: int) -> int:
        pid = wintypes.DWORD()
        self.u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def _pids_in(self, hwnd: int) -> set[int]:
        """A store app's window belongs to another program than what is in it."""
        pids = {self._pid(hwnd)}

        def see(child, _):
            pids.add(self._pid(child))
            return True

        self.u.EnumChildWindows(hwnd, self._enum_type(see), 0)
        return pids

    def _level(self, pid: int | None) -> int | None:
        """How much Windows trusts a program; higher for an administrator's."""
        process = self.k.GetCurrentProcess() if pid is None else self.k.OpenProcess(0x1000, False, pid)
        if not process:
            return None
        token = wintypes.HANDLE()
        try:
            if not self.a.OpenProcessToken(process, 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
                return None
            size = wintypes.DWORD()
            self.a.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))  # TokenIntegrityLevel
            data = ctypes.create_string_buffer(max(16, size.value))
            if not self.a.GetTokenInformation(token, 25, data, len(data), ctypes.byref(size)):
                return None
            sid = ctypes.cast(data, ctypes.POINTER(ctypes.c_void_p))[0]
            return int(self.a.GetSidSubAuthority(sid, self.a.GetSidSubAuthorityCount(sid)[0] - 1)[0])
        finally:
            if token:
                self.k.CloseHandle(token)
            if pid is not None:
                self.k.CloseHandle(process)

    def _open(self, seconds: float = OPEN_S) -> bool:
        end = time.monotonic() + seconds
        while not self.u.OpenClipboard(self._hwnd):
            if time.monotonic() >= end:
                return False
            # An app that has it open may be waiting for this window's answer.
            self._pump(0.005)
        return True

    def _set(self, number: int, data: bytes | None) -> bool:
        if data is None:  # promised
            self.u.SetClipboardData(number, None)
            return True
        block = self.k.GlobalAlloc(0x0002, max(1, len(data)))  # GMEM_MOVEABLE
        at = self.k.GlobalLock(block) if block else None
        if not at:
            return False
        ctypes.memmove(at, data, len(data))
        self.k.GlobalUnlock(block)
        if not self.u.SetClipboardData(number, block):
            self.k.GlobalFree(block)
            return False
        return True

    def _mark(self) -> None:
        """Keep the clipboard history, other devices and clipboard tools out of
        it: the text is on its way into a field, and the old content has been
        through them already."""
        for name in (OURS, EXCLUDE, HISTORY, CLOUD):
            self._set(self._formats[name], b"\0\0\0\0")

    def _keep(self) -> list[tuple[int, bytes]] | None:
        """What is on the (open) clipboard, or None when it cannot be put back."""
        formats, number, name = [], 0, ctypes.create_unicode_buffer(256)
        while number := self.u.EnumClipboardFormats(number):
            known = self.u.GetClipboardFormatNameW(number, name, 256)
            formats.append((number, name.value if known else ""))
        numbers = keepable(formats)
        if numbers is None:
            return None
        out, total = [], 0
        for number in numbers:
            block = self.u.GetClipboardData(number)
            size = self.k.GlobalSize(block) if block else 0
            total += size
            at = self.k.GlobalLock(block) if size and total <= MAX_KEPT else None
            if not at:
                return None
            out.append((number, ctypes.string_at(at, size)))
            self.k.GlobalUnlock(block)
        return out

    def _do(self, job: _Paste) -> bool:
        front = int(self.u.GetForegroundWindow() or 0)
        if not front or front in self._deaf:
            return False
        mine, theirs = self._level(None), self._level(self._pid(front))
        if mine is None or theirs is None or theirs > mine:
            return False  # runs as administrator: Windows keeps input from it
        if any(self.u.GetAsyncKeyState(vk) & 0x8000 for vk in MODIFIERS):
            return False  # it would be another shortcut
        if not self._open():
            return False
        try:
            if self._old is None or self.u.GetClipboardOwner() != self._hwnd:
                old = self._keep()
                if old is None:
                    self._old = None
                    self._idle.set()
                    return False
                self._old = old
            self._idle.clear()
            self._text, self._sent, self._read_at = job.text, False, None
            self._front_pids = self._pids_in(front)
            self.u.EmptyClipboard()
            self._set(CF_UNICODETEXT, None)
            self._mark()
        finally:
            self.u.CloseClipboard()
        self._pump(0)
        if self.u.GetForegroundWindow() != front or job.stop is not None and job.stop() or not job.start():
            self._text = None
            self._put_back()  # nothing was pressed, so nobody will read late
            return False
        self._sent = True
        if not self._press_ctrl_v():
            self._text = None
            self._put_back()
            return False
        if self._pump_until(time.monotonic() + READ_S, lambda: self._read_at is not None):
            return True
        self._text = None  # from here on a late reader gets nothing
        self._deaf.add(front)
        return False

    def _press_ctrl_v(self) -> bool:
        from .windows import INPUT, KEYEVENTF_KEYUP, _key_input

        keys = [
            _key_input(vk=vk, scan=self.u.MapVirtualKeyW(vk, 0) & 0xFF, flags=flags)
            for vk, flags in ((VK_CONTROL, 0), (VK_V, 0), (VK_V, KEYEVENTF_KEYUP), (VK_CONTROL, KEYEVENTF_KEYUP))
        ]
        assert all(k.ki.dwExtraInfo == OUR_TAG for k in keys)
        sent = self.u.SendInput(len(keys), ctypes.byref((INPUT * len(keys))(*keys)), ctypes.sizeof(INPUT))
        if 0 < sent < len(keys):  # never leave Ctrl down
            self.u.SendInput(1, ctypes.byref((INPUT * 1)(keys[-1])), ctypes.sizeof(INPUT))
        return sent == len(keys)

    def _put_back(self) -> None:
        """The old content again, unless somebody has copied something since."""
        old, self._old = self._old, None
        try:
            if old is None or self.u.GetClipboardOwner() != self._hwnd or not self._open(2.0):
                return
            try:
                if self.u.GetClipboardOwner() == self._hwnd:
                    self.u.EmptyClipboard()
                    for number, data in old:
                        self._set(number, data)
                    if old:
                        self._mark()
            finally:
                self.u.CloseClipboard()
        finally:
            self._text = None
            self._idle.set()


def _wide(text: str) -> bytes:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    return (lines + "\0").encode("utf-16-le", "surrogatepass")


_paster: Paster | None = None
_making = threading.Lock()


def paste_text(text: str, stop: Callable[[], bool] | None = None) -> bool:
    """Put `text` into the field with the keyboard through the clipboard.
    False: nothing went in, type it instead. Blocks for a few milliseconds, at
    most about two seconds; `stop` is asked just before the keys go out. Only
    where `may_paste` said yes."""
    global _paster
    if sys.platform != "win32":
        return False
    with _making:
        if _paster is None:
            _paster = Paster()
    return _paster.paste(text, stop)


def settle() -> None:
    """Before a step that uses the clipboard itself: wait for the old content."""
    if _paster is not None:
        _paster.settle()
