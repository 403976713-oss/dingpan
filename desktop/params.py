# -*- coding: utf-8 -*-
"""盘前参数：按同花顺公式，从 K 线序列算全套 19 项 ×（日K / 周K / 月K）。

公式来源：同花顺副图公式（「股票实时监控」项目沿用多年、用户逐项核对过的那一版），
本模块是它的**逐字移植** —— 数值必须一格不差，移植后是用同一个真实日K 逐格比对过的
（比对工具见 tools/paramcheck.py）。

    N均 :=（C0 + 前1..前(N-2)根收盘之和）/ (N-1)        （同花顺原名「极限N均」）
    N明 :=（C0 + 前1..前(N-3)根收盘之和）/ (N-2)        （同花顺原名「极限N明」）
    5后 :=（前2日收盘 + 前1日收盘）/ 2   ← 2026-11-24 用户新增
      ↑ 原公式里写成 REF(SUM(CLOSE,k),1) − REF(CLOSE,k)，那是「前1..前(k-1)之和」
        的等价写法（历史包袱），化简后就是上面这两行。

  上轨 / 下轨        = MA20 ± 2·STD(CLOSE,20)，STD 取**总体**标准差（分母 n）
  极上轨 / 极下轨 = 布林碰线价（同花顺原名「极限上轨/极限下轨」）：第 20 天收盘要涨/跌到哪才刚好顶到/踩到布林轨
                      M19 = 前 1..19 根收盘均值
                      Q   = 前 1..19 根的离差平方和
                      UP  = M19 + 20·√(Q / 1334.75)     ← 1334.75 ⇔ 样本标准差
                      DN  = M19 − 20·√(Q / 1334.75)
  做T利润（偏离率）   = 100·(5明 − C0) / C0

两处标准差口径**故意不同**（用户 2026-10-01 定的，别顺手"统一"了）：
轨道用总体、碰线价用样本。1334.75 与 1425 是换算桥接常数，见上。
所有输出按同花顺 ROUND(x*100)/100 保留 2 位小数。

**正在走的那根周期K不参与计算**（用户规定）：定型前不算，定型后立刻算。
23/5 制（2026-12-06 上线）下日K在美东 20:00 换日时定型，会话归属日按
「21:00–午夜成交计入次日」推（见 us_session）——北京午夜后的盘中K照样剔、
换日窗一过定型K立刻进参数。周K/月K 同理 —— 周期没走完一直用上一根走完的。
见 drop_running()。
"""
import datetime
import math

# 19 项参数名（2026-11-24 加「5后」；2026-11-25 用户定名去「极限」——
# 极限上轨→极上轨、极限下轨→极下轨，其余极限N明/均/后→N明/均/后）。
# 顺序 = 界面上从上到下的排列（从高到低）。
# 极上轨/上轨/下轨/极下轨 是轨道；N明/N均 是「极限均价」家族（同花顺公式原名）。
PARAM_NAMES = [
    "极上轨", "上轨", "5明", "5均", "5后", "10明", "10均",
    "20明", "20均", "30明", "30均",
    "60明", "60均", "120明", "120均",
    "250明", "250均",
    "下轨", "极下轨",
]

PERIODS = ["日K", "周K", "月K"]

# 全套参数所需的最少根数：250均要回溯到前 248 根 → 共 249 根。
# （日K 给足；周K 约 430 根够 250 但要 249 也就够；月K 只有约 99 根 →
#   120/250 四项必然缺，这是数据长度决定的，不是 bug。）
NEED_BARS = 249

# 布林碰线价的桥接系数：20·√(Q/DENOM) 把「前 19 根的离差平方和」换成
# 「新 20 根窗口的标准差」。1334.75 ⇔ 样本标准差（分母 n−1，同花顺 BOLL 默认）；
# 1425 ⇔ 总体标准差。**别改成 1425** —— 用户挑定的是这一版。
TOUCH_DENOM = 1334.75


# ----------------------------------------------------------------------
# 小工具
# ----------------------------------------------------------------------
def round2(x):
    """同花顺 ROUND(x*100)/100：四舍五入到 2 位小数（远离零方向）。"""
    x = float(x)
    return (math.floor(abs(x) * 100 + 0.5) / 100.0) * (1 if x >= 0 else -1)


def _mean(v):
    return sum(v) / len(v)


def _pstd(v):
    """总体标准差（分母 n）—— 与同花顺 STD 一致，**只给上轨/下轨用**。"""
    n = len(v)
    m = _mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / n)


def closes(bars):
    """取收盘价序列（跳过缺收盘的行）。"""
    return [b["close"] for b in (bars or []) if b.get("close") is not None]


# ----------------------------------------------------------------------
# 剔除「正在运行中」的那根周期 K 线
# ----------------------------------------------------------------------
def _as_date(v):
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def covers(d, period, today):
    """起始日为 d 的那根周期K，是不是把 today 包在里面（= 还在跑）。

    日期口径必须与 kline.resample 一致：周K 的 d 是那周周一、月K 的 d 是 1 号。
    解析不了日期时返回 False —— 宁可留着那根，也不要瞎剔。
    """
    dt, td = _as_date(d), _as_date(today)
    if dt is None or td is None:
        return False
    if period == "周K":
        return dt <= td <= dt + datetime.timedelta(days=6)
    if period == "月K":
        return (dt.year, dt.month) == (td.year, td.month)
    return dt == td


def drop_running(series, period, today=None, now=None):
    """去掉最后一根「还在跑」的周期K，返回新列表。

    today 钉住「会话归属日」（测试/旧口径用）：覆盖 today 的那根剔掉。
    today=None 按 23/5 时钟实时判定（us_session，now 可注入测试）：
      · 日K —— 只剔**会话还在跑**的那根：21:00–午夜成交计入次日，会话
        归属日的那根从北京上午就开始跑（旧口径按北京日期剔，午夜后会漏，
        2026-11-26 对抗审查挖出）；换日窗/周末一过，定型的那根立刻进参数。
      · 周K/月K —— 剔「包含当前（或下一会话）日」的那个周期：周期没走完
        一直不算它；周末上一根周K已定型，不再误剔（旧口径周六也剔）。
    只在「最后一根确实还在跑」时才丢，不会误伤历史数据。从末尾**连续**剔：
    万一日K里出现重复日期，只剔一根会漏掉一根「还在跑」的，参数就不再是
    定型口径了。判不出宁可留着，不要瞎剔。
    """
    seq = list(series or [])
    if not seq:
        return seq
    pinned = today is not None
    if pinned:
        anchor = _as_date(today)
    else:
        import us_session as us
        anchor = us.anchor_date(now)
        if anchor is None:                # 时钟判不出 → 回退旧口径
            anchor = _as_date(datetime.date.today())
            pinned = True
    if anchor is None:
        return seq
    i = len(seq)
    if not pinned and period == "日K":
        import us_session as us
        if not us.is_open(now):
            return seq                    # 会话已收：最后一根已定型
        # 主口径：会话归属日的那根在跑（23/5 换日规则）
        while i > 0 and _as_date(seq[i - 1].get("date")) == anchor:
            i -= 1
        # 兜底：上游若按「打印日」把 21:00–午夜的成交并进当天那根
        if (i == len(seq) and seq
                and _as_date(seq[-1].get("date")) == us.et_date(now)):
            i -= 1
        return seq[:i]
    while i > 0 and covers(seq[i - 1].get("date"), period, anchor):
        i -= 1
    return seq[:i]


# ----------------------------------------------------------------------
# 主计算
# ----------------------------------------------------------------------
def compute(bars):
    """从 K 线序列算全套参数。bars 按日期升序，每根含 close。

    返回 {"ok","n","need","date","close","params","missing","t_profit"}；
    算不出来的项留 None 并收进 missing（项不够长是正常情况，不是错）。
    """
    bars = list(bars or [])
    cs = closes(bars)
    n = len(cs)
    params = {k: None for k in PARAM_NAMES}
    res = {"ok": False, "n": n, "need": NEED_BARS,
           "date": (bars[-1].get("date") if bars else None), "close": None,
           "params": params, "missing": list(PARAM_NAMES), "t_profit": None}
    if n < 3:                       # 连最短的「5明」都算不出
        return res

    c0 = cs[-1]
    res["close"] = round2(c0)

    def ref(k):
        """REF(C0,k)：往前第 k 根的收盘（调用方负责保证 k < n）。"""
        return cs[-1 - k]

    def past(k):
        """前 1..前 k 根收盘之和（k=0 → 0）。"""
        return sum(ref(i) for i in range(1, k + 1))

    # --- 上轨 / 下轨：MA20 ± 2·STD(CLOSE,20)，总体口径 ---
    if n >= 20:
        win = cs[-20:]
        m20, s20 = _mean(win), _pstd(win)
        params["上轨"] = round2(m20 + 2 * s20)
        params["下轨"] = round2(m20 - 2 * s20)

    # --- N 均价 / N 明均价（极限均价家族）---
    for N in (5, 10, 20, 30, 60, 120, 250):
        if n >= N - 1:                                     # 要 REF 到前 N-2 根
            params["%d均" % N] = round2((c0 + past(N - 2)) / (N - 1))
        if n >= N - 2:                                     # 要 REF 到前 N-3 根
            params["%d明" % N] = round2((c0 + past(N - 3)) / (N - 2))

    # --- 5后：前 2 日与前 1 日收盘的均价（用户 2026-11-24 给的公式）---
    # REF(C0,2)+REF(C0,1)：用的是**已经走完**的前两根，不含 C0 自己；
    # 至少要 3 根日K才算得出（同「5明」的门槛）。
    if n >= 3:
        params["5后"] = round2((ref(2) + ref(1)) / 2.0)

    # --- 极上轨 / 极下轨：布林碰线价（样本标准差口径）---
    if n >= 20:
        s19 = past(19)
        m19 = s19 / 19.0
        q = sum(ref(i) ** 2 for i in range(1, 20)) - s19 * s19 / 19.0
        d = 20.0 * math.sqrt(max(q, 0.0) / TOUCH_DENOM)
        params["极上轨"] = round2(m19 + d)
        params["极下轨"] = round2(m19 - d)

    # --- 做T利润（偏离率）---
    lim5ming = params.get("5明")
    if lim5ming is not None and c0:
        res["t_profit"] = round2(100 * (lim5ming - c0) / c0)

    res["missing"] = [k for k in PARAM_NAMES if params.get(k) is None]
    res["ok"] = not res["missing"]
    return res


def compute_period(bars, period, today=None):
    """先按周期聚合（日K 原样、周K/月K 按自然周/自然月），剔掉还在跑的那根，再算。

    这是参数表实际走的入口，比 compute() 多两个键：
        raw_n    聚合后、剔除前的根数
        dropped  剔掉了几根（0 或 1）—— 界面上用它说明「今天这根没算进去」
    """
    import kline as kl
    series = kl.resample(bars, period)
    raw_n = len(series)
    series = drop_running(series, period, today)
    res = compute(series)
    res["period"] = period
    res["raw_n"] = raw_n
    res["dropped"] = raw_n - len(series)
    return res


def compute_all(bars, today=None):
    """三个周期一次全算（参数表要的就是这份）。

    返回 {"ok","today","date","close","bars","periods","missing","t_profit",
          "raw_date","raw_close"}；
    date/close 取的是**算参数用的最后一根**（公式里的 C0 基准，界面顶上显示的就是它），
    raw_date/raw_close 是拉回来的**最后一根日K**（可能正是今天那根没算进去的）——
    界面拿这两组说清「今天这根没算」。
    """
    d = (_as_date(today) if today is not None
         else (_as_date(datetime.date.today())))
    try:
        if today is None:
            import us_session as us
            d = us.anchor_date() or d     # 显示用：正在跑/将跑的会话日
    except Exception:
        pass
    periods = {p: compute_period(bars, p, today) for p in PERIODS}
    day = periods["日K"]
    last = (bars or [{}])[-1] if bars else {}
    ok = all(periods[p]["n"] >= 20 for p in PERIODS)
    return {"ok": ok, "today": _as_date(d).isoformat(), "date": day["date"],
            "close": day["close"], "bars": len(bars or []), "periods": periods,
            "raw_date": last.get("date"), "raw_close": last.get("close"),
            "missing": {p: periods[p]["missing"] for p in PERIODS},
            "t_profit": day.get("t_profit")}


def pick_value(snap, period, name):
    """从快照里取某一格的数值（拿不到返回 None）。界面勾选/填目标价都走它。"""
    try:
        return (snap or {})["periods"][period]["params"].get(name)
    except Exception:
        return None


def nearest_levels(snap, price, periods=None):
    """按「现价 vs 参数表」挑出压力位/支撑位（正股头那三个数字用）。

    口径与「股票实时监控」主窗口一致：
      · 压力位 = 高于现价、且最接近的档位值；
      · 支撑位 = 低于或等于现价、且最接近的档位值（现价正好压在某档上时，
        这一档算支撑位）；
      · 参与挑选的档位 = 参数表全部档位（18 项 × 日K/周K/月K；periods 可
        限定只看某一周期），空值和 ≤0 的不参与。
    返回 (above, below)，每项 {"value","period","param"}；price 为 None
    或一个档位都没有时对应位置为 None。现价一动，两档跟着重选——
    上穿一档时原来的支撑位会“翻”成压力位，反之亦然。
    """
    if price is None:
        return None, None
    above = below = None
    for p in (periods or PERIODS):
        try:
            table = (snap or {})["periods"][p]["params"]
        except Exception:
            continue
        for name, v in (table or {}).items():
            if v is None:
                continue
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if v <= 0:
                continue
            if v > price:
                if above is None or v < above["value"]:
                    above = {"value": v, "period": p, "param": name}
            else:
                if below is None or v > below["value"]:
                    below = {"value": v, "period": p, "param": name}
    return above, below
