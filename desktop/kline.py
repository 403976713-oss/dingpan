# -*- coding: utf-8 -*-
"""日K（前复权）取数 + 聚合 —— 参数表的**数据源**（2026-11-24 起为美股）。

沿用「股票实时监控」那套做法：从腾讯取**前复权日K**、本地缓存一份、
周K/月K **由日K聚合**得出（不单独存）。只有一份数据要维护：参数表要的
3 个周期全从这份日K 推出来。

代码口径：港股 `hk01810` 走 hkfqkline；美股 `usGOOG.OQ`/`usSPCX.OQ` 走
fqkline（2026-11-24 实测两者都回前复权、字段同为 日期,开,收,高,低,量）。

==========================================================================
端点的坑（改这块前务必重读；这几条是那个项目踩出来的，别重踩一遍）
--------------------------------------------------------------------------
  · 港股必须走 **hkfqkline**。走 A 股那个 fqkline，腾讯对港股**只回不复权**
    数据 —— 不报错、照样有数，只是历史价虚高（中国宏桥 HK01378 差出 9%）。
  · 节点名有两种：`qfqday` = 前复权、`day` = 不复权。取的时候**必须 qfqday
    优先** —— 同时给两个节点时取 `day` 就静默打回不复权了。
  · 一页最多 800 根（要 801 得写 800），要更多历史只能**翻页**：把「止日」
    往前挪一页一页退（见 backfill）。跨页的前复权口径是一致的，可以直接拼。
==========================================================================
"""
import datetime
import json
import os
import re
import time
import urllib.parse

import netutil

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")

BASE_KLINE = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
BASE_HK = "https://web.ifzq.gtimg.cn/appstock/app/hkfqkline/get"

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}

PAGE = 800            # 一页的根数（写 800 拿 801 根，按 800 判「翻到底了」）
MAX_BARS = 7500       # 月K 的「250均」要回溯 249 根月K ≈ 5200 交易日，7500 够
MAX_PAGES = 16        # 兜底：翻页次数上限（美股 3~5 页就到底）
EMPTY_ERR = "空节点"  # 翻页靠这个专用串判「到头了」
DL_MAX = 32 * 1024 * 1024     # 单页下载上限（一页 800 根 JSON 远小于此，防异常响应撑爆内存）
JSON_MAX = 64 * 1024 * 1024   # 本地缓存文件上限（正常 1~3MB；坏文件/被塞大东西时拒读）


def _get(url, timeout=12):
    raw = netutil.get(url, headers=UA, timeout=timeout, max_bytes=DL_MAX)
    return raw.decode("utf-8", "replace")


def fetch_page(tcode, end=None, count=PAGE, timeout=12):
    """取一页日K（前复权优先）。返回 (ok, bars, err)。

    end='YYYY-MM-DD' 时接口的口径是「截止那天往前 count 根」（不是从那天开始）
    —— 翻页正是靠这个特性：把 end 设成上一页最早那天减一天，就接着往前拿。
    """
    tcode = str(tcode or "")
    if not re.match(r"^(us|hk|sh|sz)[A-Za-z0-9.]{1,12}$", tcode):
        return False, [], "代码格式非法"
    base = BASE_HK if tcode.lower().startswith("hk") else BASE_KLINE
    url = (f"{base}?param=" + urllib.parse.quote(tcode)
           + f",day,,{end or ''},{int(count)},qfq")
    try:
        raw = _get(url, timeout)
    except Exception as e:
        return False, [], f"网络请求失败：{e}"
    try:
        env = json.loads(raw)
    except Exception:
        return False, [], "返回不是 JSON"
    if env.get("code") not in (0, "0", None):
        return False, [], f"接口返回 {env.get('code')}：{env.get('msg')}"
    node = (env.get("data") or {}).get(tcode)
    if not node:
        return False, [], "没有该代码的日K"
    rows = node.get("qfqday") or node.get("day") or []   # 前复权优先，见模块说明
    if not rows:
        return False, [], EMPTY_ERR
    bars = []
    for row in rows:
        try:
            # 腾讯原始顺序是 日期,开,收,高,低,量（注意是「收」在「高」前面）
            close = _finite(row[2])
            if close is None or not str(row[0] or "")[:10]:
                continue          # 收盘非有限数/日期认不出的行整根丢掉
            bars.append({"date": str(row[0]), "open": _finite(row[1]), "close": close,
                         "high": _finite(row[3]), "low": _finite(row[4]),
                         "volume": _finite(row[5]) if len(row) > 5 else 0.0})
        except (ValueError, IndexError, TypeError):
            continue
    if not bars:
        return False, [], "日K解析失败"
    return True, bars, ""


def _prev_day(d):
    try:
        return (datetime.date.fromisoformat(str(d)[:10])
                - datetime.timedelta(days=1)).isoformat()
    except (TypeError, ValueError):
        return ""


def backfill(tcode, max_bars=MAX_BARS, page=PAGE, timeout=12, max_pages=MAX_PAGES,
             pause=0.12):
    """整段回溯：从最近一页开始按「止日」往前翻，直到凑够 max_bars 或翻到上市前。

    为什么需要：月K 的「250明/均」要回溯 249 根月K，按一个月 21 个交易日算
    是 5200 多根 —— 只取一页 800 根是**永远填不满**的（那就不是「缺项」，是根本
    没有算的资格）。谷歌C 上市早、根数多，翻满 16 页兜底。

    返回 (ok, bars, err, pages)：bars 按日期升序。中途某页失败就用已拿到的那些。
    """
    got, pages, end, err = {}, 0, None, ""
    while len(got) < max_bars and pages < max_pages:
        ok, bars, e = fetch_page(tcode, end=end, count=page, timeout=timeout)
        pages += 1
        if not ok:
            err = e
            break
        fresh = 0
        for b in bars:
            if b["date"] not in got:
                got[b["date"]] = b
                fresh += 1
        if not fresh:
            break                          # 全是重复的 → 别死循环
        if len(bars) < page:
            break                          # 这页没填满 → 已到上市日
        end = _prev_day(min(b["date"] for b in bars))
        if not end:
            break
        if pause:
            time.sleep(pause)
    bars = [got[d] for d in sorted(got)]
    if not bars:
        return False, [], (err or EMPTY_ERR), pages
    if len(bars) > max_bars:
        bars = bars[-max_bars:]
    return True, bars, "", pages


# ----------------------------------------------------------------------
# 本地缓存：同一天拉过一次就不再联网（跨日自动重拉）
# ----------------------------------------------------------------------
def cache_path(tcode):
    """缓存文件路径。tcode 只留字母数字（防路径穿越：万一上游把 'hk/../x'
    之类拼进来，不会写到 data/ 外面去）。"""
    safe = re.sub(r"[^0-9a-zA-Z]", "", str(tcode)).lower() or "unknown"
    return os.path.join(DATA, f"kline_{safe}.json")


def pull_time(tcode):
    """这份日K缓存是什么时候拉的（= 缓存里的 updated）。没有/认不出返回 None。

    界面上「数据 日K 10-20 08:31」和 08:30 自动拉取的「有没有更新」都认这个时刻。
    """
    c = load_cache(tcode)
    if not c:
        return None
    try:
        return datetime.datetime.strptime(
            str(c.get("updated") or "")[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _nan_to_none(name):
    """json 解析阶段把 NaN / Infinity / -Infinity 变成 None（与 config_store
    同源思路，但缓存**不整份作废**：坏值进 _finite 会被丢行，好行照用）。

    NaN 会静默传染进每一个平均值、把轨道值算飞，所以绝不能当有效数；
    但缓存是加速用的，一根坏不值得整份丢掉重拉。
    """
    return None


def _finite(x):
    """float(x) 且必须有限；NaN/Infinity/解析失败一律返回 None。"""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) < 1e15 else None


def load_cache(tcode):
    """读缓存。返回 {"updated": "YYYY-MM-DD HH:MM:SS", "bars": [...]}；没有则 None。

    读坏了一律当没有 —— 缓存是加速用的，绝不能因为它坏了就让程序起不来。
    2026-11-30 对抗审查：额外拦 NaN/Infinity，并把每根 K 线的数值收成有限数
    （坏行丢弃；一根都不剩就当没缓存）。
    """
    p = cache_path(tcode)
    if not os.path.exists(p):
        return None
    try:
        if os.path.getsize(p) > JSON_MAX:     # 坏文件/被塞大东西，拒读
            return None
        with open(p, encoding="utf-8") as f:
            d = json.load(f, parse_constant=_nan_to_none)
        if not isinstance(d.get("bars"), list) or not d["bars"]:
            return None
        bars = []
        for b in d["bars"]:
            if not isinstance(b, dict):
                continue
            c = _finite(b.get("close"))
            if c is None or not str(b.get("date") or "")[:10]:
                continue
            bars.append({"date": str(b["date"]),
                         "open": _finite(b.get("open")),
                         "close": c,
                         "high": _finite(b.get("high")),
                         "low": _finite(b.get("low")),
                         "volume": _finite(b.get("volume")) or 0.0})
        if not bars:
            return None
        d["bars"] = bars
        return d
    except Exception:
        return None


def save_cache(tcode, bars):
    """写缓存（失败就算了，不影响本次计算）。"""
    try:
        os.makedirs(DATA, exist_ok=True)
        tmp = cache_path(tcode) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "bars": bars}, f, ensure_ascii=False)
        os.replace(tmp, cache_path(tcode))     # 原子替换，别留半个文件
        return True
    except Exception:
        return False


def cache_fresh(c, now=None, market="us"):
    """缓存里是不是**全部定型K 都已拿到**：拉取时刻晚于最近一次收盘定型点。

    2026-12-04 用户定调（三市场常规盘中时段，见 us_session）：日K在各市场
    收盘时定型 —— A股北京 15:00、港股 16:00、美股美东 16:00（北京夏令
    04:00 / 冬令 05:00）。收盘后拉过一次，缓存就有全部定型K —— 正在跑的
    那根由 params.drop_running 剔除，不影响参数。
    """
    try:
        up = datetime.datetime.strptime(
            str(c.get("updated", ""))[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return False
    import us_session
    return up >= us_session.last_bar_close(now, market)


def daily(tcode, force=False, timeout=12, max_bars=MAX_BARS):
    """日K 统一入口：收盘定型后拉过就用缓存，否则联网整段回溯。

    返回 (ok, bars, err, src)；src ∈ {"cache", "net"}。

    按「收盘定型点」缓存（2026-12-04 三市场常规盘中口径）：旧口径按北京日期
    判「今天拉过没有」，美股一个北京日横跨两个美东交易日，北京午夜到清晨
    那段盘中K还没定型就当「新鲜」，定型后的K反而一整天不重拉。改成「晚于
    最近一次收盘定型点」后，定型K一出现就重拉、拉一次管到下次收盘。
    """
    import us_session
    mkt = us_session.market_of(tcode)
    if not force:
        c = load_cache(tcode)
        if c and cache_fresh(c, market=mkt):
            return True, c["bars"], "", "cache"
    ok, bars, err, _pages = backfill(tcode, max_bars=max_bars, timeout=timeout)
    if ok:
        save_cache(tcode, bars)
        return True, bars, "", "net"
    # 联网失败：宁可拿旧缓存算（值可能差一段），也比整块空着强
    c = load_cache(tcode)
    if c:
        return True, c["bars"], f"{err}（改用 {c.get('updated', '')[:10]} 的缓存）", "cache"
    return False, [], err, "net"


# ----------------------------------------------------------------------
# 聚合：日K → 周K / 月K
# ----------------------------------------------------------------------
# _week_key 原来每根日K都 strptime 一次，4957 根要 0.2 秒；日期字符串是
# 重复的，按字符串缓存周一日期后是 O(1)，聚合从热点变几乎免费。
_WK_CACHE = {}


def _week_key(d):
    """'YYYY-MM-DD' → 该周周一的日期（ISO 周，周一~周日算一周）。"""
    s = str(d)[:10]
    hit = _WK_CACHE.get(s)
    if hit is not None:
        return hit
    try:
        dt = datetime.date.fromisoformat(s)
    except (TypeError, ValueError):
        return ""
    v = (dt - datetime.timedelta(days=dt.weekday())).isoformat()
    _WK_CACHE[s] = v
    return v


def _month_key(d):
    return str(d)[:7] + "-01"


def resample(bars, period):
    """日K 聚合成周K / 月K（标准 OHLC：开=区间首开的、高=区间最高、低=最低、
    收=最后一根的收、量=求和）。date 用该区间的**起始日** —— 这一点必须和
    params.covers() 判「这根还在不在跑」的口径一致，否则会剔错那根。

    period = "日K" 时原样返回。
    """
    bars = bars or []
    if period == "日K":
        return list(bars)
    key = _week_key if period == "周K" else (_month_key if period == "月K" else None)
    if key is None:
        return list(bars)

    buckets, order = {}, []
    for b in bars:
        k = key(b.get("date") or "")
        if not k:
            continue
        if k not in buckets:
            buckets[k] = {"date": k, "open": b.get("open"), "high": b.get("high"),
                          "low": b.get("low"), "close": b.get("close"),
                          "volume": b.get("volume") or 0.0}
            order.append(k)
        else:
            g = buckets[k]
            if b.get("high") is not None and (g["high"] is None or b["high"] > g["high"]):
                g["high"] = b["high"]
            if b.get("low") is not None and (g["low"] is None or b["low"] < g["low"]):
                g["low"] = b["low"]
            if b.get("volume") is not None:
                g["volume"] = (g.get("volume") or 0.0) + b["volume"]
            if b.get("close") is not None:      # 区间最后一根的收盘 = 区间收盘
                g["close"] = b["close"]
    return [buckets[k] for k in order]
