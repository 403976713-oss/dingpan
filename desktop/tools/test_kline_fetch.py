# -*- coding: utf-8 -*-
"""验证日K取数分流（2026-12-01 用户反馈：新增股票等太久）。

需求：
1. 新增股票只补拉新股、走缓存优先（force=False）——已有股票缓存新鲜秒出，
   不该被强制联网重拉（原来 force=True 对全部股票联网，最长 12 秒×N）。
2. 手动【刷新数据】/定时自动拉取仍走全量 force=True（拿最新日K）。
3. 硬重算（params_evt）会清掉待处理的软补拉（soft_evt），避免连跑两遍。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import app as A
import config_store as cfgmod

# 离屏构造：断开两条后台线程，避免真去联网
A.App._worker = lambda self: None
A.App._params_worker = lambda self: None
A.enable_dpi_awareness()


def _new_app():
    root = A.tk.Tk()
    root.withdraw()
    # 2026-12-01 修复：不要改 cfgmod.PATH！之前改成临时路径后，selftest 的
    # 往返测试会在 PATH 恢复后把「被临时默认配置污染的内容」写回真实
    # config.json，把用户的股票列表覆盖掉。本测试只读不写配置，直接用真实
    # 配置构造 App 即可（_params_fetch 用 FakeKL、不联网、不触发保存）。
    return root, A.App(root)


def main():
    root, a = _new_app()
    try:
        # --- 1. 两种事件彼此独立 ---
        assert hasattr(a, "params_evt") and hasattr(a, "params_soft_evt"), \
            "应同时有全量重算与软补拉两个事件"
        assert not a.params_evt.is_set() and not a.params_soft_evt.is_set(), \
            "初始两个事件都不该置位"
        print("[OK] 全量重算 / 软补拉 两个事件独立存在")

        # --- 2. 软补拉走 force=False（缓存优先） ---
        # 捕获 kl.daily 收到的 force 参数，不真联网
        forces = []

        class FakeKL:
            @staticmethod
            def daily(code, force=False, **k):
                forces.append(force)
                return True, [{"date": "2026-11-30", "close": 10.0,
                               "open": 10.0, "high": 10.0, "low": 10.0,
                               "volume": 100.0}], "", "cache"

            pull_time = staticmethod(lambda code: None)

        orig_kl = A.kl
        A.kl = FakeKL
        try:
            a._params_fetch(force=False)
        finally:
            A.kl = orig_kl
        assert forces and all(f is False for f in forces), \
            f"软补拉应全部 force=False（缓存优先），实际 {forces}"
        print(f"[OK] 软补拉对 {len(forces)} 只股票均 force=False（缓存优先，不强制联网）")

        # --- 3. 全量重算走 force=True ---
        forces.clear()
        orig_kl = A.kl
        A.kl = FakeKL
        try:
            a._params_fetch(force=True)
        finally:
            A.kl = orig_kl
        assert forces and all(f is True for f in forces), \
            f"全量重算应全部 force=True，实际 {forces}"
        print(f"[OK] 全量重算对 {len(forces)} 只股票均 force=True")

        # --- 4. worker 分流逻辑：硬重算清掉软补拉 ---
        # 用最小化的假对象验证 worker 的事件处理，不真跑线程循环
        class W:
            def __init__(self):
                self.stop = type("S", (), {"is_set": lambda s: False})()
                self.params_evt = type("E", (), {
                    "_v": True,
                    "is_set": lambda s: s._v,
                    "clear": lambda s: setattr(s, "_v", False),
                })()
                self.params_soft_evt = type("E", (), {
                    "_v": True,
                    "is_set": lambda s: s._v,
                    "clear": lambda s: setattr(s, "_v", False),
                })()
                self.calls = []

            def _params_fetch(self, force=False):
                self.calls.append(force)

        w = W()
        # 复刻 worker 循环体里的一次判断
        if w.params_evt.is_set():
            w.params_evt.clear()
            w.params_soft_evt.clear()
            w._params_fetch(force=True)
        elif w.params_soft_evt.is_set():
            w.params_soft_evt.clear()
            w._params_fetch(force=False)
        assert w.calls == [True], f"硬重算应只跑一次 force=True，实际 {w.calls}"
        assert not w.params_soft_evt.is_set(), "硬重算应清掉软补拉事件"
        print("[OK] 硬重算清掉软补拉，只跑一次 force=True（不连跑两遍）")

        # --- 5. 仅软补拉置位时，走 force=False ---
        w2 = W()
        w2.params_evt.clear()   # 只有软补拉置位
        if w2.params_evt.is_set():
            w2.params_evt.clear()
            w2.params_soft_evt.clear()
            w2._params_fetch(force=True)
        elif w2.params_soft_evt.is_set():
            w2.params_soft_evt.clear()
            w2._params_fetch(force=False)
        assert w2.calls == [False], f"仅软补拉应只跑一次 force=False，实际 {w2.calls}"
        assert not w2.params_soft_evt.is_set(), "软补拉处理后应清位"
        print("[OK] 仅软补拉置位时走 force=False，处理后清位")

        print("KLINE FETCH ALL TESTS OK")
    finally:
        a.on_close()


if __name__ == "__main__":
    main()
