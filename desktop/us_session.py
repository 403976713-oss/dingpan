# -*- coding: utf-8 -*-
"""三市场交易时段时钟（2026-12-04 用户定调：美股回归传统常规时段）。

只认**盘中**——盘前 / 盘后 / 夜盘没有日K，不参与参数计算。三地盘中时段：

  · A股  sh/sz   北京 09:30–15:00（交易日 = 北京日历日）
  · 港股  hk      北京 09:30–16:00（交易日 = 北京日历日）
  · 美股  us      美东 09:30–16:00（交易日 = 美东日历日）
                    → 北京：夏令 21:30–次日 04:00、冬令 22:30–次日 05:00
                    夏令：3 月第 2 个周日 07:00 UTC ~ 11 月第 1 个周日 06:00 UTC

日K定型点 = 各自收盘：A股 15:00、港股 16:00（北京）；美股 16:00 美东。
2026-11-26 曾按纳斯达克 23/5 新制（美东 20:00 换日）改过口径，**现已按用户
要求撤销**：新制多出的是夜盘/盘前/盘后，日K仍只反映常规盘中，不能用它定型。

时间口径：入参/返回全是北京本地时间（naive datetime/date，与 app 一致），
美股内部经 UTC 换算美东；夏令时手工推算，不依赖系统时区库。

供 params.drop_running（剔运行中周期K）、kline.cache_fresh（缓存新鲜度）、
autofetch.needs_fetch（每日定点重拉）共用——按 market 分派，一处定义三处同口径。
"""
import datetime

_BJ_OFFSET = datetime.timedelta(hours=8)

# 各市场盘中时段（美股用美东墙钟，A股/港股用北京墙钟）
_OPEN = {"cn": datetime.time(9, 30), "hk": datetime.time(9, 30),
         "us": datetime.time(9, 30)}
_CLOSE = {"cn": datetime.time(15, 0), "hk": datetime.time(16, 0),
          "us": datetime.time(16, 0)}


def market_of(code):
    """股票代码 → 市场标识 cn / hk / us。识别不了按美股兜底（最保守）。"""
    c = str(code or "").strip().lower()
    if c.startswith("hk"):
        return "hk"
    if c.startswith(("sh", "sz")):
        return "cn"
    return "us"


def norm_market(market):
    """外部可能传中文/带前缀，归一到 cn/hk/us。"""
    m = str(market or "").strip().lower()
    if m.startswith("hk") or "港" in m:
        return "hk"
    if m.startswith(("cn", "sh", "sz")) or "a股" in m or "沪" in m or "深" in m:
        return "cn"
    return "us"


# ---------------------------------------------------------------- 时区换算（美股）
def _nth_weekday(year, month, weekday, n):
    """某月第 n 个星期 weekday（0=周一…6=周日）。"""
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(weekday - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def _dst_on(utc):
    """美东夏令时是否生效：3 月第二个周日 07:00 UTC ~ 11 月第一个周日 06:00 UTC。"""
    y = utc.year
    start = datetime.datetime.combine(_nth_weekday(y, 3, 6, 2),
                                      datetime.time(7, 0))
    end = datetime.datetime.combine(_nth_weekday(y, 11, 6, 1),
                                    datetime.time(6, 0))
    return start <= utc < end


def _to_et(bj):
    """北京 naive → 美东 naive（经 UTC 折，夏令时按当日推算）。"""
    if bj is None:
        bj = datetime.datetime.now()
    utc = bj - _BJ_OFFSET
    return utc + datetime.timedelta(hours=-4 if _dst_on(utc) else -5)


def _et_to_bj(et):
    """美东 naive → 北京 naive。偏移只有 -5/-4 两种，取往返自洽的那个；
    夏令切换空档（2:00–3:00 不存在的墙钟）按冬令兜底。"""
    for off in (-5, -4):
        utc = et - datetime.timedelta(hours=off)
        if (-4 if _dst_on(utc) else -5) == off:
            return utc + _BJ_OFFSET
    return (et + datetime.timedelta(hours=5)) + _BJ_OFFSET


def et_date(now=None):
    """此刻美东的日历日（美股日K 的日期口径）。"""
    return _to_et(now).date()


# ---------------------------------------------------------------- 通用窗口
def _wall_now(now, market):
    """该市场墙钟的当前 naive datetime（美股→美东；A股/港股→北京）。"""
    if now is None:
        now = datetime.datetime.now()
    return _to_et(now) if market == "us" else now


def _biz(d):
    return d.weekday() < 5


def _window(d, market):
    """交易日 d 的盘中墙钟窗 (start, end)。"""
    return (datetime.datetime.combine(d, _OPEN[market]),
            datetime.datetime.combine(d, _CLOSE[market]))


def _to_bj(wall, market):
    """该市场墙钟时刻 → 北京 naive（美股需换时区，其余本来就是北京）。"""
    return _et_to_bj(wall) if market == "us" else wall


# ---------------------------------------------------------------- 会话判定
def session_date(now=None, market="us"):
    """正在进行的交易日的**该市场墙钟日期**；没有盘中会话 → None。

    美股按美东日历日（日K 日期口径），A股/港股按北京日历日。
    盘前 / 盘后 / 夜盘 / 周末一律返回 None（没有日K在跑）。
    """
    m = norm_market(market)
    wall = _wall_now(now, m)
    d = wall.date()
    if not _biz(d):
        return None
    s, e = _window(d, m)
    return d if s <= wall < e else None


def next_session_date(now=None, market="us"):
    """下一场尚未开始的交易日的该市场墙钟日期（含正在进行的这场）。"""
    m = norm_market(market)
    cur = session_date(now, m)
    if cur:
        return cur
    wall = _wall_now(now, m)
    for k in range(0, 8):
        d = wall.date() + datetime.timedelta(days=k)
        if not _biz(d):
            continue
        s, _e = _window(d, m)
        if wall < s:
            return d
    return None


def anchor_date(now=None, market="us"):
    """「还在跑 / 即将跑」的交易日 = 剔运行中周期K 的锚点。

    盘中 → 会话日；盘后/周末 → 下一会话日（日K剔不到，但周K/月K要继续剔
    没走完的周期）。
    """
    return session_date(now, market) or next_session_date(now, market)


def is_open(now=None, market="us"):
    return session_date(now, market) is not None


def last_bar_close(now=None, market="us"):
    """最近一次「日K定型」时刻（北京 naive）—— 缓存/自动拉取的分界点。

    A股 = 最近交易日 15:00、港股 = 16:00（北京）；美股 = 最近交易日
    16:00 美东（北京夏令 04:00 / 冬令 05:00）。
    """
    m = norm_market(market)
    wall = _wall_now(now, m)
    for k in range(0, 7):
        d = wall.date() - datetime.timedelta(days=k)
        if not _biz(d):
            continue
        _s, e = _window(d, m)
        if e <= wall:
            return _to_bj(e, m)
    # 退化：24 小时前，宁旧勿错（理论上到不了）
    base = now if now is not None else datetime.datetime.now()
    return base - datetime.timedelta(days=1)
