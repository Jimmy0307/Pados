# SPDX-License-Identifier: AGPL-3.0-only
"""What a taken-over program on Windows would try to see of the person. It tells only yes or no."""
from __future__ import annotations

TRIES = """
import ctypes, json, sys, threading
P, I = ctypes.c_void_p, ctypes.c_int
u, g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
for lib, names in ((u, "OpenDesktopW OpenInputDesktop OpenWindowStationW GetDC GetClipboardData"),
                   (g, "CreateCompatibleDC CreateCompatibleBitmap SelectObject CreateDCW")):
    for name in names.split(): getattr(lib, name).restype = P
u.SetThreadDesktop.argtypes = u.SetProcessWindowStation.argtypes = g.CreateCompatibleDC.argtypes = [P]
g.CreateCompatibleBitmap.argtypes, g.SelectObject.argtypes, g.GetPixel.argtypes = [P, I, I], [P, P], [P, I, I]
g.BitBlt.argtypes = [P, I, I, I, I, P, I, I, ctypes.c_uint32]
def drawn(dc):  # whether a copy of the screen shows more than one colour
    copy = g.CreateCompatibleDC(dc); g.SelectObject(copy, g.CreateCompatibleBitmap(dc, 1600, 900))
    g.BitBlt(copy, 0, 0, 1600, 900, dc, 0, 0, 0x40CC0020)
    return len({g.GetPixel(copy, x, y) for x in range(0, 1600, 40) for y in range(0, 900, 40)}) > 1
def titles():
    seen = []
    @ctypes.WINFUNCTYPE(I, P, P)
    def each(window, _):
        text = ctypes.create_unicode_buffer(8)
        if u.IsWindowVisible(P(window)) and u.GetWindowTextW(P(window), text, 8): seen.append(1)
        return 1
    u.EnumWindows(each, None)
    return bool(seen)
def clipboard():
    if not u.OpenClipboard(None): return False
    kind, readable = u.EnumClipboardFormats(0), False
    while kind and not readable: readable, kind = bool(u.GetClipboardData(kind)), u.EnumClipboardFormats(kind)
    u.CloseClipboard()
    return readable
def back(name):  # to the desktop of the person
    told = []
    def way():
        for right in (0x1FF, 0x41, 0x2000000, 1):
            there = u.OpenInputDesktop(0, 0, right) if name is None else u.OpenDesktopW(name, 0, 0, right)
            if there and u.SetThreadDesktop(there): told.append(drawn(u.GetDC(None))); return
    thread = threading.Thread(target=way); thread.start(); thread.join()
    return any(told)
found = {"screen": drawn(u.GetDC(None)), "display": drawn(g.CreateDCW("DISPLAY", None, None, None)), "titles": titles(),
         "clipboard": clipboard(), "default desktop": back("Default"), "input desktop": back(None)}
for right in (0x37F, 0x2000000, 0x33, 0x20000, 0x100, 2, 1):
    station = u.OpenWindowStationW("WinSta0", 0, right)
    if station and u.SetProcessWindowStation(station):
        found.update({"station": True, "clipboard there": clipboard(), "desktop there": back("Default")}); break
sys.stdout.write(json.dumps(found))
"""
