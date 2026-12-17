"""Draw Vox ribbon snapshots on Windows without activating a window."""

import ctypes as c
from ctypes import wintypes as w
import json
import queue
import sys
import threading
import time


user = c.WinDLL("user32", use_last_error=True)
gdi = c.WinDLL("gdi32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)
LRESULT = c.c_ssize_t
WNDPROC = c.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WindowClass(c.Structure):
    _fields_ = [
        ("style", w.UINT), ("proc", WNDPROC), ("class_extra", c.c_int),
        ("window_extra", c.c_int), ("instance", w.HINSTANCE), ("icon", w.HICON),
        ("cursor", w.HANDLE), ("background", w.HBRUSH), ("menu", w.LPCWSTR), ("name", w.LPCWSTR),
    ]


class Paint(c.Structure):
    _fields_ = [
        ("dc", w.HDC), ("erase", w.BOOL), ("rect", w.RECT), ("restore", w.BOOL),
        ("incremental", w.BOOL), ("reserved", c.c_byte * 32),
    ]


def bind(dll, name, result, *args):
    api = getattr(dll, name)
    api.restype, api.argtypes = result, args
    return api


def rgb(red, green, blue):
    return red | green << 8 | blue << 16


instance = bind(kernel, "GetModuleHandleW", w.HMODULE, w.LPCWSTR)(None)
default = bind(user, "DefWindowProcW", LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
begin = bind(user, "BeginPaint", w.HDC, w.HWND, c.POINTER(Paint))
end = bind(user, "EndPaint", w.BOOL, w.HWND, c.POINTER(Paint))
brush = bind(gdi, "CreateSolidBrush", w.HBRUSH, w.COLORREF)
fill = bind(user, "FillRect", c.c_int, w.HDC, c.POINTER(w.RECT), w.HBRUSH)
transparent = bind(gdi, "SetBkMode", c.c_int, w.HDC, c.c_int)
color = bind(gdi, "SetTextColor", w.COLORREF, w.HDC, w.COLORREF)
font = bind(gdi, "GetStockObject", w.HGDIOBJ, c.c_int)
select_object = bind(gdi, "SelectObject", w.HGDIOBJ, w.HDC, w.HGDIOBJ)
draw = bind(user, "DrawTextW", c.c_int, w.HDC, w.LPCWSTR, c.c_int, c.POINTER(w.RECT), w.UINT)

WIDTH, HEIGHT = 370, 36
COLORS = {
    "Processing": rgb(185, 173, 255), "Draft": rgb(147, 197, 253),
    "Sending": rgb(255, 212, 132), "Cleared": rgb(147, 197, 253),
    "Error": rgb(255, 159, 147),
}
DEFAULT = rgb(104, 229, 196)


def main():
    pending = queue.SimpleQueue()
    mode = label = text = ""
    background = brush(rgb(18, 23, 32))

    @WNDPROC
    def handle(window, event, wp, lp):
        if event == 0x0084:  # WM_NCHITTEST
            return -1
        if event == 0x0021:  # WM_MOUSEACTIVATE
            return 3
        if event == 0x000F:  # WM_PAINT
            paint = Paint()
            dc = begin(window, c.byref(paint))
            fill(dc, c.byref(w.RECT(0, 0, WIDTH, HEIGHT)), background)
            transparent(dc, 1)
            previous = select_object(dc, font(17))
            color(dc, COLORS.get(mode, DEFAULT))
            right = 155 if text else WIDTH - 12
            draw(dc, "\u25cf  " + label, -1, c.byref(w.RECT(12, 0, right, HEIGHT)), 0x8824)
            if text:
                color(dc, rgb(245, 247, 251))
                draw(dc, text, -1, c.byref(w.RECT(165, 0, WIDTH - 12, HEIGHT)), 0x8824)
            select_object(dc, previous)
            end(window, c.byref(paint))
            return 0
        return default(window, event, wp, lp)

    name = "VoxStatusRibbon"
    register = bind(user, "RegisterClassW", w.ATOM, c.POINTER(WindowClass))
    if not register(c.byref(WindowClass(0, handle, 0, 0, instance, None, None, None, None, name))):
        raise c.WinError(c.get_last_error())
    create = bind(user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                  c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
    # NOACTIVATE | LAYERED | TOOLWINDOW | TRANSPARENT, with no APPWINDOW.
    window = create(0x080800A0, name, "Vox status", 0x80000000,
                    0, 0, WIDTH, HEIGHT, None, None, instance, None)
    if not window:
        raise c.WinError(c.get_last_error())
    layer = bind(user, "SetLayeredWindowAttributes", w.BOOL, w.HWND, w.COLORREF, w.BYTE, w.DWORD)
    if not layer(window, 0, 245, 2):
        raise c.WinError(c.get_last_error())
    rounded = bind(gdi, "CreateRoundRectRgn", w.HRGN, *([c.c_int] * 6))
    region = rounded(0, 0, WIDTH, HEIGHT, 16, 16)
    set_region = bind(user, "SetWindowRgn", c.c_int, w.HWND, w.HRGN, w.BOOL)
    delete = bind(gdi, "DeleteObject", w.BOOL, w.HGDIOBJ)
    if not region or not set_region(window, region, False):
        error = c.WinError(c.get_last_error())
        if region:
            delete(region)
        raise error
    foreground = bind(user, "GetForegroundWindow", w.HWND)
    monitor = bind(user, "MonitorFromWindow", w.HANDLE, w.HWND, w.DWORD)

    class Monitor(c.Structure):
        _fields_ = [("size", w.DWORD), ("full", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]

    monitor_info = bind(user, "GetMonitorInfoW", w.BOOL, w.HANDLE, c.POINTER(Monitor))
    position = bind(user, "SetWindowPos", w.BOOL, w.HWND, w.HWND,
                    c.c_int, c.c_int, c.c_int, c.c_int, w.UINT)
    invalidate = bind(user, "InvalidateRect", w.BOOL, w.HWND, c.POINTER(w.RECT), w.BOOL)
    peek = bind(user, "PeekMessageW", w.BOOL, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT)
    dispatch = bind(user, "DispatchMessageW", LRESULT, c.POINTER(w.MSG))
    destroy = bind(user, "DestroyWindow", w.BOOL, w.HWND)

    def read():
        try:
            while line := sys.stdin.buffer.readline(4096):
                view = json.loads(line)
                if not isinstance(view, dict) or not all(
                    isinstance(view.get(key), str) and len(view[key]) <= limit
                    for key, limit in (("mode", 24), ("label", 128), ("text", 768))
                ):
                    raise ValueError("Invalid Vox ribbon snapshot")
                pending.put(view)
        except ValueError as error:
            pending.put(error)
        finally:
            pending.put(None)

    threading.Thread(target=read, daemon=True).start()
    message = w.MSG()
    try:
        while True:
            updated = False
            while not pending.empty():
                view = pending.get()
                if view is None:
                    return
                if isinstance(view, ValueError):
                    raise view
                mode, label, text = view["mode"], view["label"], view["text"]
                updated = True
            if updated:
                info = Monitor(c.sizeof(Monitor))
                if not monitor_info(monitor(foreground(), 2), c.byref(info)):
                    raise c.WinError(c.get_last_error())
                if not position(window, w.HWND(-1), info.work.right - WIDTH - 18,
                                info.work.top + 16, WIDTH, HEIGHT, 0x0050):
                    raise c.WinError(c.get_last_error())
                invalidate(window, None, False)
            while peek(c.byref(message), None, 0, 0, 1):
                dispatch(c.byref(message))
            time.sleep(0.03)
    finally:
        destroy(window)
        delete(background)


if __name__ == "__main__":
    main()
