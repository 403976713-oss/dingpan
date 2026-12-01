# -*- coding: utf-8 -*-
"""验证「所有提示/错误显示到参数表下方」（2026-12-01）。

离屏起主窗口，核对：
  1. 提示条 frm_note 位于 root 的 row=3（参数表主区 main 在 row=2），不再重叠；
  2. ui_notify()/log() 的错误经消息队列进入提示条，且带持续时间不被行情冲掉；
  3. 配置模块 config_store 的 _log 也注入了通知钩子；
  4. 长文本被截断（不撑高提示条）。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import app as A

A.App._worker = lambda self: None
A.App._params_worker = lambda self: None
A.enable_dpi_awareness()


def grid_row(w):
    info = w.grid_info()
    return info.get("row")


def main():
    root = A.tk.Tk()
    root.withdraw()
    a = A.App(root)
    try:
        # ---- 1. 提示条位置：独立 row=3，主区 main 在 row=2 ----
        assert a.main_area.grid_info()["row"] == 2, "主区应在 row=2"
        # 先让提示条显示出来再读它的 grid 位置
        a._flash("位置测试", 2)
        root.update()
        row_note = grid_row(a.frm_note)
        assert row_note == 3, f"提示条应在 row=3（参数表下方），实际 {row_note}"
        assert row_note != a.main_area.grid_info()["row"], "提示条不能与主区重叠"
        print("[1] 提示条在参数表下方 row=3：通过")

        # ---- 2. ui_notify 错误进提示条（走消息队列 -> _drain -> _flash）----
        a._flash_text = None
        a.frm_note.grid_remove()
        root.update()
        A.ui_notify("参数计算失败：测试错误", 8)
        # 手动泵一次队列（离屏没有 after 循环在跑）
        a._drain()
        root.update()
        txt = a.lbl_note.cget("text")
        assert "参数计算失败" in txt, f"错误未显示到提示条: {txt!r}"
        # 离屏窗口未映射，winfo_ismapped 恒 False；改查 grid 布局是否存在
        assert a.frm_note.grid_info(), "有错误时提示条应 grid 出来显示"
        assert a._flash_text and a._flash_until > time.time(), "错误提示应带持续时间"
        print("[2] ui_notify 错误入提示条 + 带持续时间：通过")

        # ---- 3. log() 的错误同样进提示条 ----
        a._flash_text = None
        root.update()
        A.log("取数异常：TestError 模拟")
        a._drain()
        root.update()
        assert "取数异常" in a.lbl_note.cget("text"), "log() 错误未进提示条"
        print("[3] log() 错误同步进提示条：通过")

        # ---- 4. config_store 注入了通知钩子 ----
        assert A.cfgmod.UI_NOTIFY is A.ui_notify, "配置模块未注入通知钩子"
        A.cfgmod._log("配置保存失败：测试")
        a._drain()
        root.update()
        assert "配置保存失败" in a.lbl_note.cget("text"), "配置错误未进提示条"
        print("[4] config_store 错误进提示条：通过")

        # ---- 5. 长文本截断 ----
        a._flash_text = None
        root.update()
        A.ui_notify("X" * 500)
        a._drain()
        root.update()
        txt = a.lbl_note.cget("text")
        assert len(txt) < 220 and "run.log" in txt, f"长文本未截断: {len(txt)}"
        print("[5] 长错误文本截断：通过")

        print("NOTICE ALL TESTS OK")
    finally:
        a.on_close()


if __name__ == "__main__":
    main()
