# -*- coding: utf-8 -*-
"""纳斯达克 23/5 交易时段时钟（2026-12-06 上线，SEC 已批）。

规则（美东时间，纳斯达克官网 2026-11 公示）：
  · 交易周：周日 21:00 → 周五 20:00
  · 每日 20:00–21:00 休市：系统维护/清算/公司行为处理，并**完成交易日切换**
  · 21:00–午夜的成交计入**次日**交易日
  → 交易日 D 的会话窗 = [D-1 21:00, D 20:00)（D 为周一~周五）
  → 日K在 20:00 换日时定型（官方收盘价仍由 16:00 收盘竞价决定，但
    16:00–20:00 的成交仍可能改高低价，故定型点取 20:00）
  · 上线前（< 2026-12-06）维持旧制：会话窗 = [D 4:00, D 16:00)（盘前起
    有成交、收盘竞价定型）—— 新旧制度并存 10 天，参数口径不能跳到错的一侧。

时间口径：入参/返回全是**北京本地时间**（naive datetime/date，与 app 一致），
内部经 UTC 换算美东。美东夏令时（3 月第二个周日 2:00 – 11 月第一个周日 2:00）
手工推算，不依赖系统时区库——判不出宁可回退旧口径，绝不瞎猜。

供 params.drop_running（剔运行中周期K）与 kline.daily（缓存新鲜度）、
autofetch（自动拉取判据）共用；一处定义，三处口径必然一致。
"""
import datetime

LAUNCH = datetime.date(2026, 12, 6)   # 纳斯达克 23/5 上线日（美东）

# 北京 = UTC+8 固定；美东 = UTC-5（冬令 EST）/ -4（夏令 EDT）
_BJ_OFFSET = datetime.timedelta(hours=8)


# ---------------------------------------------------------------- 时区换算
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
    """此刻美东的日历日。"""
    return _to_et(now).date()


# ---------------------------------------------------------------- 会话窗
def _window(d):
    """交易日 d 的会话窗（美东 naive）。23/5：[d-1 21:00, d 20:00)；
    上线前：[d 4:00, d 16:00)。"""
    if d >= LAUNCH:
        return (datetime.datetime.combine(d - datetime.timedelta(days=1),
                                          datetime.time(21, 0)),
                datetime.datetime.combine(d, datetime.time(20, 0)))
    return (datetime.datetime.combine(d, datetime.time(4, 0)),
            datetime.datetime.combine(d, datetime.time(16, 0)))


def _is_biz(d):
    return d.weekday() < 5


def session_date(now=None):
    """正在进行的会话归属哪个交易日；没有会话在跑 → None。

    23/5 口径：美东 21:00–午夜的成交计入**次日**——所以此刻 22:00 的会话
    归属明天。换日窗（20:00–21:00）/ 周末返回 None：最后一根日K已定型。
    """
    net = _to_et(now)
    for k in (-1, 0, 1, 2):
        d = net.date() + datetime.timedelta(days=k)
        if not _is_biz(d):
            continue
        s, e = _window(d)
        if s <= net < e:
            return d
    return None


def next_session_date(now=None):
    """下一场会话归属的交易日（含正在进行的这场）。"""
    cur = session_date(now)
    if cur:
        return cur
    net = _to_et(now)
    for k in range(0, 7):
        d = net.date() + datetime.timedelta(days=k)
        if not _is_biz(d):
            continue
        s, _e = _window(d)
        if net < s:
            return d
    return None


def anchor_date(now=None):
    """「还在跑 / 即将跑」的交易日 = 剔运行中周期K 的锚点。

    有会话在跑 → 会话归属日（剔那根）；换日窗/周末 → 下一会话日
    （日K剔不到东西，但周K/月K要继续剔没走完的周期）。
    """
    return session_date(now) or next_session_date(now)


def is_open(now=None):
    return session_date(now) is not None


def last_bar_close(now=None):
    """最近一次「日K定型」时刻（北京 naive）——23/5 = 美东 20:00 收盘换日；
    上线前 = 16:00 收盘竞价。缓存/拉取新旧都拿它当分界。"""
    net = _to_et(now)
    for k in range(0, 5):
        d = net.date() - datetime.timedelta(days=k)
        if not _is_biz(d):
            continue
        _s, e = _window(d)
        if e <= net:
            return _et_to_bj(e)
    # 理论上到不了（往前 5 天必有交易日）：退化成 24 小时前，宁旧勿错
    return datetime.datetime.now() - datetime.timedelta(days=1)
