# -*- coding: utf-8 -*-
"""验证参数表滚轮方向（2026-12-01 用户反馈「上下滚反了」）。

yview_scroll(number) 的 number：负数=往顶部看、正数=往底部看。
离屏窗口未映射时 canvas 实际高度只有 1px、yview 范围失真，无法用真实
yview 变化判断；改为捕获 _on_wheel 传给 yview_scroll 的 number 符号：
  · 上滚（delta>0 / Button-4）→ number<0（往顶部走）；
  · 下滚（delta<0 / Button-5）→ number>0（往底部走）。
"""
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
    root = A.tk.Tk()
    root.withdraw()
    a = A.App(root)
    try:
        panel = a.blocks[a.current]["panel"]

        # 捕获 yview_scroll 收到的 number（不改真实滚动，纯测方向计算）
        seen = []
        panel.canvas.yview_scroll = lambda n, what: seen.append((n, what))

        class E:
            def __init__(self, delta):
                self.delta = delta

        def direction(fn):
            seen.clear()
            fn()
            assert len(seen) == 1 and seen[0][1] == "units", f"调用异常: {seen}"
            return seen[0][0]

        # Windows：delta>0 上滚 → 负；delta<0 下滚 → 正
        up_n = direction(lambda: panel._on_wheel(E(+120)))
        assert up_n < 0, f"上滚(delta>0)应往顶部(number<0)，实际 {up_n}"
        dn_n = direction(lambda: panel._on_wheel(E(-120)))
        assert dn_n > 0, f"下滚(delta<0)应往底部(number>0)，实际 {dn_n}"

        # X11：Button-4=上滚(up=1)→负；Button-5=下滚(up=-1)→正
        b4_n = direction(lambda: panel._on_wheel(None, up=1))
        assert b4_n < 0, f"Button-4 上滚应往顶部(number<0)，实际 {b4_n}"
        b5_n = direction(lambda: panel._on_wheel(None, up=-1))
        assert b5_n > 0, f"Button-5 下滚应往底部(number>0)，实际 {b5_n}"

        print(f"[OK] 上滚 number={up_n} / 下滚 number={dn_n} "
              f"/ B4={b4_n} / B5={b5_n}")
        print("WHEEL ALL TESTS OK")
    finally:
        a.on_close()


if __name__ == "__main__":
    main()
