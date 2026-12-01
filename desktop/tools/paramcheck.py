# -*- coding: utf-8 -*-
"""参数对照：本项目的 params.py ↔ 「股票实时监控」的 param_calc.py 逐格比对。

为什么要这个工具：params.py 是那个模块的移植版，**数值必须一格不差** ——
用户在监控里看到的支撑/压力位和这里勾成目标价的，得是同一个数；
差 0.01 都说明有人"优化"过公式。

它做两件事：
  1. 拿**真实日K**（走本项目的 kline.py，与前程同一套端点）跑两边的 compute_period，
     逐项比对 3 周期 × 18 项；
  2. 拿**合成K线**（固定种子的随机游走 + 边界长度 3/4/19/20/249）跑同样比对 ——
     真实数据只覆盖到实际长度，边界情况得自己造（历史上就是在这种地方出过
     差一根/多一根的错）。

跑法：.venv\\Scripts\\python.exe tools\\paramcheck.py
源项目不在本机时自动跳过（只做合成K线那一半）。
"""
import os
import random
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)

import kline as kl                                             # noqa: E402
import params as pm                                            # noqa: E402

SRC = r"E:\2026-09-17-10-52-00\2026-09-17-10-52-00\stock-monitor"


def synth(n, seed=20261016, start=26.0):
    """造 n 根日K：随机游走，日期从 2018-07-09 起按工作日推进。"""
    import datetime
    rnd = random.Random(seed)
    out, px, d = [], start, datetime.date(2018, 7, 9)
    while len(out) < n:
        if d.weekday() < 5:
            px = max(1.0, px * (1 + rnd.uniform(-0.04, 0.04)))
            hi = px * (1 + rnd.uniform(0, 0.02))
            lo = px * (1 - rnd.uniform(0, 0.02))
            out.append({"date": d.isoformat(), "open": round(lo, 3),
                        "high": round(hi, 3), "low": round(lo, 3),
                        "close": round(px, 3), "volume": 1e7})
        d += datetime.timedelta(days=1)
    return out


def compare(bars, today, ref, tag):
    """两边各算一遍，逐格比。返回不一致的条数。"""
    bad = []
    for p in pm.PERIODS:
        mine = pm.compute_period(bars, p, today)
        theirs = ref.compute_period(bars, p, today)
        if (mine["n"], mine["raw_n"], mine["dropped"]) != \
           (theirs["n"], theirs["raw_n"], theirs["dropped"]):
            bad.append(f"{tag}/{p} 根数不一致：本 {mine['n']}/{mine['raw_n']}/"
                       f"剔{mine['dropped']} vs 原 {theirs['n']}/{theirs['raw_n']}/"
                       f"剔{theirs['dropped']}")
        if mine["missing"] != theirs["missing"]:
            bad.append(f"{tag}/{p} 缺项不一致：{mine['missing']} vs {theirs['missing']}")
        for k in pm.PARAM_NAMES:
            a, b = mine["params"].get(k), theirs["params"].get(k)
            if a != b:
                bad.append(f"{tag}/{p}/{k}：本 {a} vs 原 {b}")
        if mine.get("t_profit") != theirs.get("t_profit"):
            bad.append(f"{tag}/{p}/做T利润：本 {mine.get('t_profit')} "
                       f"vs 原 {theirs.get('t_profit')}")
    return bad


def main():
    if SRC not in sys.path:
        sys.path.insert(0, SRC)
    try:
        import param_calc as ref
        print(f"参照实现：{os.path.join(SRC, 'param_calc.py')}")
    except Exception as e:
        ref = None
        print(f"!! 找不到参照实现（{type(e).__name__}: {e}）—— 只跑合成K线")

    total_bad = 0

    print("\n[1] 合成K线（边界长度 3 / 4 / 19 / 20 / 21 / 249 / 250 / 600）")
    import datetime
    today = datetime.date(2026, 10, 16)
    for n in (3, 4, 19, 20, 21, 249, 250, 600):
        bars = synth(n)
        if ref:
            bad = compare(bars, today, ref, f"合成{n}")
            total_bad += len(bad)
            print(f"  {n:4d} 根：{'一致' if not bad else '★不一致 ' + str(len(bad))}")
            for b in bad[:6]:
                print("      ", b)
        else:
            r = pm.compute_all(bars, today)
            print(f"  {n:4d} 根：本实现 日K缺项 {len(r['missing']['日K'])} 项")
    # 合成K线不覆盖「正在跑的那根」：上面今天=2026-10-16 早于这段合成数据，
    # 所以 dropped 应为 0 —— 顺带确认没有乱剔
    for p in pm.PERIODS:
        r = pm.compute_period(synth(300), today, p)
        assert r["dropped"] == 0, f"历史数据被误剔（{p} 剔了 {r['dropped']} 根）"
    print("  历史数据不被误剔（dropped=0）：通过")

    print("\n[2] 真实日K（小米 hk01810，走 kline.py）")
    ok, bars, err, src = kl.daily("hk01810")
    assert ok, f"日K 取不到：{err}"
    print(f"  {len(bars)} 根  {bars[0]['date']} ~ {bars[-1]['date']}  源={src}")
    real_today = datetime.date.fromisoformat(bars[-1]["date"])
    if ref:
        bad = compare(bars, real_today, ref, "真实")
        total_bad += len(bad)
        print(f"  {'一致（3 周期 × 18 项全等）' if not bad else '★不一致 ' + str(len(bad))}")
        for b in bad[:20]:
            print("      ", b)
    r = pm.compute_all(bars, real_today)
    print(f"  本实现：日K {r['periods']['日K']['n']} 根（剔 {r['periods']['日K']['dropped']}）"
          f" · 周K {r['periods']['周K']['raw_n']} → {r['periods']['周K']['n']}"
          f" · 月K {r['periods']['月K']['raw_n']} → {r['periods']['月K']['n']}")
    print("  日K：", {k: r["periods"]["日K"]["params"][k] for k in pm.PARAM_NAMES[:6]})
    print("  缺项：", r["missing"])

    if ref:
        assert total_bad == 0, f"与本项目参照实现有 {total_bad} 处不一致"
        print("\n全部一致：params.py 与 param_calc.py 逐格相同")
    print("完成")


if __name__ == "__main__":
    main()
