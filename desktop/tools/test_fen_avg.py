# -*- coding: utf-8 -*-
"""回归测试：红/绿线已改回「当日均价」口径，不再补取分时接口（速度优先）。

2026-12-01 曾为对齐同花顺「分时均价线」额外请求腾讯分时接口，实测每 30 秒
多一次约 0.25 秒请求；红/绿线与当日均价口径只差约 0.01，用户决定速度优先，
恢复原口径。本文件保留原名作为回归测试，防止以后误把额外请求加回来。

核对点：
1. quotes 不再暴露 fetch_fen_avg / FEN_URL / _FEN_CACHE；
2. _rec 红/绿线 = 当日均价 ÷ AVG_K、当日均价 × AVG_K；
3. fetch_quotes 期间不会请求 web.ifzq.gtimg.cn 分时接口。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import quotes as q


def main():
    K = q.AVG_K

    # --- 1. 分时补取入口应已彻底移除 ---
    for name in ("fetch_fen_avg", "FEN_URL", "FEN_TTL", "_FEN_CACHE"):
        assert not hasattr(q, name), f"{name} 应已移除（避免额外网络请求）"
    print("[OK] 分时均价线补取入口已移除")

    # --- 2. _rec 红/绿线按当日均价算（原口径）---
    day_avg = 25.735053000526797
    amount = day_avg * 1000.0
    volume = 1000.0
    rec = q._rec("小米", 25.66, 26.72, 26.0, 26.16, 25.38, "sina",
                 amount, volume)
    assert rec is not None
    assert abs(rec["avg"] - day_avg) < 1e-6, \
        f"实时均价应是当日均价: {rec['avg']}"
    assert abs(rec["avgRed"] - day_avg / K) < 1e-6, \
        f"红均应按当日均价÷K: {rec['avgRed']}"
    assert abs(rec["avgGreen"] - day_avg * K) < 1e-6, \
        f"绿均应按当日均价×K: {rec['avgGreen']}"
    print(f"[OK] 红均={rec['avgRed']:.4f}→{round(rec['avgRed'],2)} "
          f"绿均={rec['avgGreen']:.4f}→{round(rec['avgGreen'],2)} "
          f"实时均价={rec['avg']:.4f}→{round(rec['avg'],2)}")

    # --- 3. 取行情期间不得访问分时接口（拦截底层请求计数）---
    seen = []
    orig_get = q._get

    def spy(url, *args, **kwargs):
        seen.append(url)
        return orig_get(url, *args, **kwargs)

    q._get = spy
    try:
        t0 = time.time()
        out = q.fetch_quotes(["hk01810"], timeout=6)
        cost = time.time() - t0
    finally:
        q._get = orig_get
    bad = [u for u in seen if "ifzq" in u or "minute/query" in u]
    assert not bad, f"行情刷新不应请求分时接口: {bad}"
    print(f"[OK] 行情刷新只走三源，无分时请求；耗时 {cost:.3f}s，"
          f"取到 {len(out)} 只")

    print("VWAP NO-EXTRA-FETCH TESTS OK")


if __name__ == "__main__":
    main()
