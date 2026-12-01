# -*- coding: utf-8 -*-
"""验证参数表回中是「空闲计时 + 交互重置」（2026-12-01 用户要求）。

需求：滚动、点提醒勾选框时，每次都把回中倒计时重置为 5 秒；
只要还在操作就不回中，停止操作满 5 秒才回中。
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
        assert panel.CENTER_MS == 5000, f"回中间隔应为 5 秒: {panel.CENTER_MS}"

        # 离屏测试不写配置文件：断开落盘回调
        panel.on_alert_change = None

        # 捕获 after_cancel，确认旧计时器确实被取消
        cancels = []
        orig_cancel = panel.after_cancel
        panel.after_cancel = lambda jid: (cancels.append(jid), orig_cancel(jid))[1]

        def job():
            return panel._center_job

        j0 = job()
        assert j0 is not None, "初始化应安排回中倒计时"
        cancels.clear()

        # 滚轮：上滚 / 下滚 / B4 / B5 都应重置
        class E:
            def __init__(self, delta):
                self.delta = delta

        for label, fn in (
            ("上滚", lambda: panel._on_wheel(E(+120))),
            ("下滚", lambda: panel._on_wheel(E(-120))),
            ("B4", lambda: panel._on_wheel(None, up=1)),
            ("B5", lambda: panel._on_wheel(None, up=-1)),
        ):
            before = job()
            fn()
            assert job() != before, f"{label} 应重置回中倒计时"
            assert before in cancels, f"{label} 应取消旧计时器"
        print("[OK] 滚轮上/下、B4/B5 均重置回中倒计时")

        # 点单个提醒勾选框：重置倒计时
        before = job()
        panel._on_alert_click()
        assert job() != before, "点提醒勾选框应重置回中倒计时"
        assert before in cancels, "点勾选框应取消旧计时器"
        print("[OK] 点提醒勾选框重置回中倒计时")

        # 点全选/全不选：重置倒计时
        before = job()
        panel._toggle_all()
        assert job() != before, "点全选应重置回中倒计时"
        assert before in cancels, "点全选应取消旧计时器"
        print("[OK] 点全选/全不选重置回中倒计时")

        # 倒计时到点：回中一次，且不自动续接
        fired = []
        panel._center_live_price = lambda *a, **k: fired.append(1)
        panel._center_fire()
        assert job() is None, "回中触发后不应自动续接（避免反复拉回）"
        assert len(fired) == 1, f"回中应执行一次，实际 {len(fired)}"
        print("[OK] 回中到点执行一次且不自动续接")

        print("CENTER TIMER ALL TESTS OK")
    finally:
        a.on_close()


if __name__ == "__main__":
    main()
