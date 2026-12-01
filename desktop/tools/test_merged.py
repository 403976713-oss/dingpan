# -*- coding: utf-8 -*-
"""盯盘（多股票单列版）UI 集成测试（2026-12-01 对齐安卓版）。

跑法：python tools\\test_merged.py

离屏起一次主窗口（不联网：后台线程停掉、行情用合成帧），核对：
  1. 单列布局、选项卡切换、只有当前股票显示；
  2. 参数表行数（57 参数 + 7 实时 = 64）按数值降序；价格变 → 名次变；
  3. VWAP 三行：有值时显示配色、无值（美股）时隐藏；
  4. 忘记相位换色不换字；
  5. 增删股票后 block 与选项卡同步。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import app as A
import quotes as qs
import config_store as cs
import shutil

A.App._worker = lambda self: None
A.App._params_worker = lambda self: None
A.enable_dpi_awareness()

# 2026-12-01 修复：本测试第5项会 _cfg_remove/_cfg_add（内部 cfgmod.save 落盘）。
# 把配置路径改到临时副本，所有增删只写临时文件，绝不碰用户真实 config.json。
_REAL_CFG = cs.PATH
_TMP_CFG = os.path.join(ROOT, "data", "_test_merged_config.json")


def packed(w):
    try:
        w.pack_info()
        return True
    except Exception:
        return False


def fq(price, prev, open_, high, low, avg=None):
    chg = (price - prev) / prev
    avgRed = avg / qs.AVG_K if avg else None
    avgGreen = avg * qs.AVG_K if avg else None
    return {"S": price, "ul_price": price, "ul_prev": prev, "ul_chg": chg,
            "ul_pct": chg * 100.0, "ul_open": open_, "ul_high": high,
            "ul_low": low, "ul_src": "sina", "ul_avg": avg,
            "ul_avgRed": avgRed, "ul_avgGreen": avgGreen}


def main():
    shutil.copyfile(_REAL_CFG, _TMP_CFG)   # 复制真实配置到临时副本
    cs.PATH = _TMP_CFG                     # App 构造前就切到临时文件
    root = A.tk.Tk()
    root.withdraw()
    a = A.App(root)
    try:
        ss = a.stocks()
        u0 = a.u_of(ss[0])
        # 第一只给 VWAP（港股口径），模拟有均价
        snap0 = fq(274.94, 279.53, 279.06, 280.06, 274.51, avg=277.0)
        a.params_snaps[u0] = {}
        a.last = {"snaps": {u0: snap0}, "note": "", "ts": time.time()}
        a._render()
        root.update()

        # ---- 1. 单列：只有当前一只显示，表头=1股票+◀▶+计数（宽度固定）----
        assert len(a.blocks) == len(ss) >= 2
        shown = [i for i, b in enumerate(a.blocks) if packed(b["col"])]
        assert shown == [a.current], f"应只显示当前一块：{shown} cur={a.current}"
        # 表头单行：◀▶/计数 + 压/现/支 + 参数名（高低、现价涨跌已删）
        assert a.btn_prev.cget("text") == "◀" and a.btn_next.cget("text") == "▶", \
            "表头应有左右切换键"
        assert hasattr(a, "head_res") and hasattr(a, "head_mid") \
            and hasattr(a, "head_sup"), "表头压/现/支标签应齐全"
        assert a.lbl_stock_no.cget("text") == f"{a.current + 1}/{len(ss)}"
        # 切票后表头文字跟着变（只改文字不重建控件）
        nxt = (a.current + 1) % len(ss)
        a.select_stock(nxt)
        assert a.lbl_stock_tab.cget("text") == \
            a._fit_name(ss[nxt].get("name") or a.u_of(ss[nxt]))
        a.select_stock(a.current - 1)  # 切回
        print("[1] 单列布局 + 单股票表头/左右键：通过")

        # ---- 2. 参数表降序、价格变名次变 ----
        panel = a.blocks[a.current]["panel"]
        assert len(panel.items) == 64, f"参数表行数 {len(panel.items)} 应为 64"
        order = panel._sorted_items()
        vals = [it["value"] for it in order if it["value"] is not None]
        assert vals == sorted(vals, reverse=True), "没按数值降序"
        assert a.blocks[a.current]["px"].cget("text") == "274.94"
        a.last = {"snaps": {u0: fq(999.0, 279.53, 279.06, 998.0, 997.0,
                                   avg=996.0)}, "note": "", "ts": time.time()}
        a._render()
        labels_now = [it["label"] for it in panel._sorted_items()]
        assert labels_now.index("实时价格") < 3, \
            f"现价 999 应升到前列：{labels_now[:5]}"
        assert a.blocks[a.current]["px"].cget("text") == "999.00"
        a.last = {"snaps": {u0: snap0}, "note": "", "ts": time.time()}
        a._render()
        print("[2] 64 行降序 + 价格变名次变：通过")

        # ---- 3. VWAP 三行：有值显示、无值隐藏 ----
        labels = [it["label"] for it in panel._sorted_items()]
        assert "实时均价" in labels and "红均" in labels and "绿均" in labels, \
            f"有 VWAP 时应显示三行：{labels}"
        a.last = {"snaps": {u0: fq(274.94, 279.53, 279.06, 280.06, 274.51)},
                  "note": "", "ts": time.time()}   # 无 avg
        a._render()
        labels2 = [it["label"] for it in panel._sorted_items()]
        assert all(x not in labels2 for x in ("实时均价", "红均", "绿均")), \
            f"无 VWAP 应隐藏三行：{labels2}"
        a.last = {"snaps": {u0: snap0}, "note": "", "ts": time.time()}
        a._render()
        print("[3] VWAP 三行显示/隐藏：通过")

        # ---- 4. 提醒金色相位换色不换字 ----
        ptxt = panel.cells["实时价格"]["数值"].cget("text")
        panel.set_alert_flash(True, {("日K", "上轨")})
        root.update_idletasks()
        panel.set_alert_flash(False, set())
        root.update_idletasks()
        assert panel.cells["实时价格"]["数值"].cget("text") == ptxt
        print("[4] 提醒相位换色不换字：通过")

        # ---- 5. 左右键切票 + 增删同步 ----
        a.select_stock(1)
        root.update()
        assert a.current == 1 and packed(a.blocks[1]["col"]) \
            and not packed(a.blocks[0]["col"]), "切换到第二只失败"
        # 满额(10/10)时 add 会被拒；先删一只腾出空位再测增删同步
        victim = a.stocks()[-1]["code"]
        a._cfg_remove(victim)
        a._after_config_change()
        root.update()
        n = len(a.blocks)
        a._cfg_add("sh600519", "贵州茅台")
        a._after_config_change()
        root.update()
        assert len(a.blocks) == n + 1, "新增后 block 没同步"
        assert a.lbl_stock_no.cget("text") == f"{a.current + 1}/{n + 1}", \
            "新增后表头计数没同步"
        a._cfg_remove("sh600519")
        a._after_config_change()
        root.update()
        assert len(a.blocks) == n, "删除后没同步"
        assert a.lbl_stock_no.cget("text") == f"{a.current + 1}/{n}"
        print("[5] 切换 + 增删同步：通过")

        print("MERGED ALL TESTS OK")
    finally:
        a.on_close()
        cs.PATH = _REAL_CFG                 # 恢复真实路径（只读，不 save）
        try:
            if os.path.exists(_TMP_CFG):
                os.remove(_TMP_CFG)          # 清掉临时配置，别在 data/ 留测试残留
        except OSError:
            pass


if __name__ == "__main__":
    main()
