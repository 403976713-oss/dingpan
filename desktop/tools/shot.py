# -*- coding: utf-8 -*-
"""窗口截图小工具（GDI PrintWindow + 手写 PNG，不依赖 Pillow）

用法：
    .venv\\Scripts\\python.exe tools\\shot.py "只盯一只股 · 小米集团" data\\shot.png

为什么不用 PowerShell 的 Add-Type：本机安全策略禁止运行时编译 .NET 代码。
为什么不用 PrintWindow(…, 1)：0/1 对分层窗口常抓成黑图，2（RENDERFULLCONTENT）
才是「连被遮住的部分一起重绘」的正解。
"""
import ctypes
import os
import struct
import sys
import zlib
from ctypes import wintypes

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def find_window(title):
    hwnd = user32.FindWindowW(None, title)
    if hwnd:
        return hwnd
    found = []

    def cb(h, _l):
        n = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(h, n, 512)
        if title in n.value and user32.IsWindowVisible(h):
            found.append(h)
        return True

    user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND,
                                          wintypes.LPARAM)(cb), 0)
    return found[0] if found else 0


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def write_png(path, w, h, rows):
    raw = b"".join(b"\x00" + r for r in rows)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)))
        f.write(_chunk(b"IDAT", zlib.compress(raw, 6)))
        f.write(_chunk(b"IEND", b""))


def grab(title, out_path):
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    hwnd = find_window(title)
    if not hwnd:
        raise SystemExit(f"找不到窗口：{title}")
    r = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    if w <= 0 or h <= 0:
        raise SystemExit("窗口尺寸异常")
    hdc = user32.GetWindowDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mem, bmp)
    user32.PrintWindow(hwnd, mem, 2)
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = w
    bi.bmiHeader.biHeight = -h            # 负数 = 自上而下
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bi.bmiHeader.biCompression = 0        # BI_RGB
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0)
    data = buf.raw
    # BGRA -> RGB：按行切片，扩展切片赋值一步到位（比逐像素循环快一个量级）
    rows = []
    for row in range(h):
        seg = data[row * w * 4:(row + 1) * w * 4]
        b = bytearray(w * 3)
        b[0::3] = seg[2::4]
        b[1::3] = seg[1::4]
        b[2::3] = seg[0::4]
        rows.append(bytes(b))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    write_png(out_path, w, h, rows)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    return w, h


if __name__ == "__main__":
    t = sys.argv[1] if len(sys.argv) > 1 else "只盯一只股 · 小米集团"
    o = sys.argv[2] if len(sys.argv) > 2 else os.path.join("data", "shot.png")
    w, h = grab(t, o)
    print(f"saved {o}  {w}x{h}")
