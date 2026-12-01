# -*- coding: utf-8 -*-
"""盯盘界面探针：起一次窗口、塞真实参数 + 模拟行情后截图。

用途：验证单列 + 选项卡 + 总参数表的布局，以及 VWAP 三行、涨跌幅列、
提醒勾选、压/现/支小字是否上屏。加 --alert 看金色闪烁相位；加 --note 看提示条。
截图一张即退。不联网（日K 走本地缓存，缓存缺失就地拉一次也行）。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import app as A
import kline as kl
import params as pm
import shot

alert_mode = "--alert" in sys.argv
note_mode = "--note" in sys.argv

A.App._worker = lambda self: None
A.App._params_worker = lambda self: None
A.enable_dpi_awareness()

root = A.tk.Tk()
a = A.App(root)

for st in a.stocks():
    u = a.u_of(st)
    try:
        ok, bars, err, src = kl.daily(st["code"])
        if ok:
            a.params_snaps[u] = pm.compute_all(bars)
    except Exception as e:
        print(f"{u} 日K: {e}")


def fake_quote(price, prev, open_, high, low, avg=None):
    chg = (price - prev) / prev
    import quotes as q
    avgRed = avg / q.AVG_K if avg else None
    avgGreen = avg * q.AVG_K if avg else None
    return {"S": price, "ul_price": price, "ul_prev": prev, "ul_chg": chg,
            "ul_pct": chg * 100.0, "ul_open": open_, "ul_high": high,
            "ul_low": low, "ul_src": "sina", "ul_avg": avg,
            "ul_avgRed": avgRed, "ul_avgGreen": avgGreen}


snaps = {}
for st in a.stocks():
    u = a.u_of(st)
    # 第一只给 VWAP 演示三行，其余按美股口径无均价
    snaps[u] = fake_quote(26.02, 26.72, 26.10, 26.16, 25.82, avg=26.06) \
        if u == a.u_of(a.stocks()[0]) else \
        fake_quote(274.94, 279.53, 279.06, 279.06, 274.51)
a.last = {"snaps": snaps, "note": "", "ts": time.time()}
a._render()

if note_mode:
    a._flash("提示条示例：行情取数异常（演示）", sec=5)

if alert_mode:
    a.alert_on = True
    a._set_toggle(a.btn_alert, True)
    for u in snaps:
        a._alert_near[u] = True
        a._alert_side[u] = "res"
        a._alert_target[u] = ("日K", "5均")
    a._blink_on = True
    a._paint_blink()

root.update_idletasks()
root.update()
time.sleep(0.3)
root.update()

out = os.path.join(ROOT, "data", "探针_界面.png")
if alert_mode:
    out = os.path.join(ROOT, "data", "探针_提醒闪烁.png")
elif note_mode:
    out = os.path.join(ROOT, "data", "探针_提示条.png")
shot.grab(A.WINDOW_TITLE, out)
print("saved:", out)
root.destroy()
