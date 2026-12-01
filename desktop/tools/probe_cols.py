# -*- coding: utf-8 -*-
"""临时探测：参数表四列实际像素宽、窗口宽高、列请求宽。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import app as A

A.App._worker = lambda self: None
A.App._params_worker = lambda self: None
A.enable_dpi_awareness()


def main():
    r = A.tk.Tk()
    a = A.App(r)
    r.update_idletasks()
    r.deiconify()
    r.update()
    r.update_idletasks()
    p = a.blocks[a.current]["panel"]
    import tkinter.font as tkfont
    font = tkfont.Font(root=r, font=p.fontfn(8))
    print("COL_W =", p.COL_W)
    print("font '0' px =", font.measure("0"))
    print("panel width =", p.winfo_width(), "req =", p.winfo_reqwidth())
    print("col3_px =", p._col3_px, "pad =", p._pad)
    print("window geometry =", r.geometry())
    print("header col widths =", [p.grid_bbox(ci, 1)[2] for ci in range(4)])
    labels = []
    for it in p.items:
        w = font.measure(it["label"])
        labels.append((w, it["label"]))
    labels.sort(reverse=True)
    print("longest labels px:", labels[:5])
    a.on_close()


if __name__ == "__main__":
    main()
