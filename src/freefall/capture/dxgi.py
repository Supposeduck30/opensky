"""One Windows display through DXGI Desktop Duplication, with ctypes only.

Windows keeps the finished desktop picture on the graphics card and tells us
whether it changed since we last asked. Asking costs next to nothing; the
picture is copied only when there is a new one. Windows excluded from capture
(SetWindowDisplayAffinity) are left out by Windows itself, and the mouse
pointer is not part of the picture, both as with mss.

The numbers in _call are places in each interface's method table, from the
Windows SDK headers. backends.DXGIBackend decides when to use this and falls
back to mss on any error raised here.
"""

from __future__ import annotations

import ctypes
import uuid
from ctypes import wintypes

from PIL import Image

WAIT_TIMEOUT = 0x887A0027  # nothing new
BGRA = 87  # DXGI_FORMAT_B8G8R8A8_UNORM
HDR = 12  # DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020
UPRIGHT = (0, 1)  # DXGI_MODE_ROTATION unspecified, identity


class DXGIError(RuntimeError):
    pass


class _OutputDesc(ctypes.Structure):
    _fields_ = [
        ("DeviceName", ctypes.c_uint16 * 32),
        ("Desktop", wintypes.RECT),
        ("Attached", wintypes.BOOL),
        ("Rotation", ctypes.c_uint32),
        ("Monitor", ctypes.c_void_p),
    ]


class _OutputDesc1(ctypes.Structure):
    _fields_ = [*_OutputDesc._fields_, ("Bits", ctypes.c_uint32), ("ColorSpace", ctypes.c_uint32)] + [
        ("Rest", ctypes.c_float * 11)
    ]


class _FrameInfo(ctypes.Structure):
    _fields_ = [
        ("LastPresentTime", ctypes.c_int64),
        ("LastMouseUpdateTime", ctypes.c_int64),
        ("AccumulatedFrames", ctypes.c_uint32),
        ("RectsCoalesced", wintypes.BOOL),
        ("ProtectedContentMaskedOut", wintypes.BOOL),
        ("Pointer", ctypes.c_int32 * 3),
        ("TotalMetadataBufferSize", ctypes.c_uint32),
        ("PointerShapeBufferSize", ctypes.c_uint32),
    ]


class _TextureDesc(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_uint32)
        for name in (
            "Width Height MipLevels ArraySize Format SampleCount SampleQuality Usage BindFlags CPUAccess Misc".split()
        )
    ]


class _Mapped(ctypes.Structure):
    _fields_ = [("pData", ctypes.c_void_p), ("RowPitch", ctypes.c_uint32), ("DepthPitch", ctypes.c_uint32)]


def _guid(text: str):
    return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)


FACTORY1 = "770aae78-f26f-4dba-a829-253c83d1b387"
OUTPUT1 = "00cddea8-939b-4b83-a340-a685226666cc"
OUTPUT6 = "068346e8-aaec-4b84-add7-137f513f77a1"
TEXTURE2D = "6f15aaf2-d208-4e89-9ab4-489535d34f9c"

_P, _U = ctypes.c_void_p, ctypes.c_uint32


def _call(obj, place: int, types: tuple, *args, result=ctypes.c_int32):
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(result, _P, *types)(table[place])(obj, *args)


def _ok(code: int, what: str) -> None:
    if code < 0:
        raise DXGIError(f"{what}: 0x{code & 0xFFFFFFFF:08X}")


def _release(obj) -> None:
    if obj:
        _call(obj, 2, (), result=_U)


def _as(obj, guid: str):
    """The same object as another interface (its own reference), or None."""
    out = _P()
    return out if _call(obj, 0, (_P, _P), _guid(guid), ctypes.byref(out)) >= 0 else None


def _create_device(adapter):
    """(device, context) on this adapter (None: the default one)."""
    make = ctypes.WinDLL("d3d11").D3D11CreateDevice
    make.argtypes = [_P, _U, _P, _U, _P, _U, _U, _P, _P, _P]
    make.restype = ctypes.c_int32
    device, context = _P(), _P()
    kind = 0 if adapter else 1  # UNKNOWN goes with a named adapter, HARDWARE without
    _ok(make(adapter, kind, None, 0x20, None, 0, 7, ctypes.byref(device), None, ctypes.byref(context)), "device")
    return device, context


def _find_output(want: tuple[int, int, int, int]):
    """(adapter, output) of the display at (x, y, w, h) in desktop pixels."""
    make = ctypes.WinDLL("dxgi").CreateDXGIFactory1
    make.argtypes, make.restype = [_P, _P], ctypes.c_int32
    factory = _P()
    _ok(make(_guid(FACTORY1), ctypes.byref(factory)), "factory")
    try:
        for a in range(16):
            adapter = _P()
            if _call(factory, 12, (_U, _P), a, ctypes.byref(adapter)) < 0:
                break
            for o in range(16):
                output, desc = _P(), _OutputDesc()
                if _call(adapter, 7, (_U, _P), o, ctypes.byref(output)) < 0:
                    break
                r = desc.Desktop
                if _call(output, 7, (_P,), ctypes.byref(desc)) >= 0 and desc.Attached:
                    if (r.left, r.top, r.right - r.left, r.bottom - r.top) == want:
                        return adapter, output
                _release(output)
            _release(adapter)
    finally:
        _release(factory)
    raise DXGIError("no graphics card shows this display")


class Duplication:
    """The display at (x, y, w, h). Not safe for two threads at once."""

    def __init__(self, x: int, y: int, w: int, h: int):
        self.size = (w, h)
        self._device = self._context = self._dup = self._copy = None
        adapter, output = _find_output((x, y, w, h))
        try:
            self._refuse_unusual(output)
            output1 = _as(output, OUTPUT1)
            if output1 is None:
                raise DXGIError("Windows is too old")
            try:
                self._device, self._context = _create_device(adapter)
                dup = _P()
                _ok(_call(output1, 22, (_P, _P), self._device, ctypes.byref(dup)), "duplicate")
                self._dup = dup
            finally:
                _release(output1)
        except Exception:
            self.close()
            raise
        finally:
            _release(output)
            _release(adapter)

    @staticmethod
    def _refuse_unusual(output) -> None:
        """A turned display comes unturned and an HDR one in other colors:
        mss gives the picture people see."""
        desc = _OutputDesc()
        _ok(_call(output, 7, (_P,), ctypes.byref(desc)), "display")
        if desc.Rotation not in UPRIGHT:
            raise DXGIError("the display is turned")
        if (output6 := _as(output, OUTPUT6)) is not None:
            more = _OutputDesc1()
            code = _call(output6, 27, (_P,), ctypes.byref(more))
            _release(output6)
            if code >= 0 and more.ColorSpace == HDR:
                raise DXGIError("the display is in HDR mode")

    def next_frame(self) -> bool:
        """Take the newest picture if there is one since the last call. Raises
        when Windows ended the duplication (display mode, lock screen, UAC)."""
        info, resource = _FrameInfo(), _P()
        code = _call(self._dup, 8, (_U, _P, _P), 0, ctypes.byref(info), ctypes.byref(resource))
        if code & 0xFFFFFFFF == WAIT_TIMEOUT:
            return False
        _ok(code, "frame")
        try:
            if info.LastPresentTime == 0:  # only the mouse pointer moved
                return False
            texture = _as(resource, TEXTURE2D)
            if texture is None:
                raise DXGIError("the frame is no picture")
            try:
                self._keep(texture)
            finally:
                _release(texture)
            return True
        finally:
            _release(resource)
            _call(self._dup, 14, ())

    def _keep(self, texture) -> None:
        """Copy the picture to memory the processor can read."""
        if self._copy is None:
            desc = _TextureDesc()
            _call(texture, 10, (_P,), ctypes.byref(desc), result=None)
            if (desc.Width, desc.Height) != self.size or desc.Format != BGRA:
                raise DXGIError(f"unexpected picture {desc.Width}x{desc.Height}, format {desc.Format}")
            self._copy = _readable(self._device, *self.size)
        _call(self._context, 47, (_P, _P), self._copy, texture, result=None)

    def read(self, x: int, y: int, w: int, h: int) -> Image.Image:
        """Part of the newest picture, in pixels of this display."""
        if self._copy is None:
            raise DXGIError("no picture yet")
        return _read(self._context, self._copy, x, y, w, h)

    def close(self) -> None:
        for name in ("_dup", "_copy", "_context", "_device"):
            obj = getattr(self, name)
            setattr(self, name, None)
            _release(obj)


def _readable(device, w: int, h: int):
    out = _P()
    desc = _TextureDesc(w, h, 1, 1, BGRA, 1, 0, 3, 0, 0x20000, 0)  # USAGE_STAGING, CPU_ACCESS_READ
    _ok(_call(device, 5, (_P, _P, _P), ctypes.byref(desc), None, ctypes.byref(out)), "memory")
    return out


def _read(context, texture, x: int, y: int, w: int, h: int) -> Image.Image:
    mapped = _Mapped()
    _ok(_call(context, 14, (_P, _U, _U, _U, _P), texture, 0, 1, 0, ctypes.byref(mapped)), "read")
    try:
        pitch = mapped.RowPitch
        # The picture's own rows, without a copy in between.
        rows = (ctypes.c_ubyte * (pitch * (h - 1) + w * 4)).from_address(mapped.pData + y * pitch + x * 4)
        return Image.frombytes("RGB", (w, h), rows, "raw", "BGRX", pitch)
    finally:
        _call(context, 15, (_P, _U), texture, 0, result=None)
