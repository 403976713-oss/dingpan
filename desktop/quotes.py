# -*- coding: utf-8 -*-
"""实时行情（对齐安卓版 QuoteRepo）—— 多市场 + 三源接力 + VWAP。

支持：美股 usGOOG.OQ/usSPCX.OQ、港股 hk01810、沪深 sh600519/sz000001。
实时价按顺序接力，前一个源取不到的代码才交给下一个：
  1. 新浪 hq.sinajs.cn（带 Referer）：美股 gb_xxx、港股 rt_hk（**实时**，
     腾讯港股延迟约 15 分钟）、沪深 sh/sz 代码。
  2. 东方财富 push2.eastmoney.com（secid 105/106 美股、116 港股、1 沪、0 深）。
  3. 腾讯 qt.gtimg.cn（us/hk/sh/sz）—— 最后兜底。

统一返回 {code: {...}}，含 name/price/prev/open/high/low/chg/pct/src/ts，
以及 amount(成交额元)/volume(成交量股)/avg/avgRed/avgGreen（VWAP 三行）。
取不到的代码键不出现。
"""
import time

import netutil

UA_WEB = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
UA_API = {"User-Agent": "Mozilla/5.0"}

SINA_QT = "https://hq.sinajs.cn/list="
SINA_REFERER = "https://finance.sina.com.cn"
EM_ULIST = ("https://push2.eastmoney.com/api/qt/ulist.np/get?ut=fa5fd1943c7b386f172d6893dbfba10b"
            "&secids=&fields=f1,f2,f3,f4,f5,f6,f12,f13,f14,f15,f16,f17,f18,f124")
TX_QT = "https://qt.gtimg.cn/q="

DL_MAX = 4 * 1024 * 1024

AVG_K = 0.98848     # 红线=当日均价÷K，绿线=当日均价×K（速度优先的原口径）

# 2026-12-01：曾为对齐同花顺「分时均价线」额外请求腾讯分时接口。实测每
# 30 秒多一次约 0.25 秒请求；红/绿线与当日均价口径只差约 0.01，用户决定
# 速度优先，已移除该补取，恢复红/绿线 = 当日均价(MONEY/VOL) ÷× AVG_K。

# ---------------------------------------------------------------- 代码归一
def parse(code):
    """返回 (market, symbol)：market ∈ us/hk/sh/sz，symbol 为裸码。"""
    s = str(code or "").strip()
    low = s.lower()
    if low.startswith("us"):
        sym = s[2:].split(".")[0].strip().upper()
        if __import__("re").match(r"^[A-Z0-9]{1,8}$", sym):
            return "us", sym
    elif low.startswith("hk"):
        sym = s[2:].split(".")[0].strip()
        if sym.isdigit() and 4 <= len(sym) <= 6:
            return "hk", sym
    elif low.startswith("sh"):
        sym = s[2:].split(".")[0].strip()
        if __import__("re").match(r"^\d{6}$", sym):
            return "sh", sym
    elif low.startswith("sz"):
        sym = s[2:].split(".")[0].strip()
        if __import__("re").match(r"^\d{6}$", sym):
            return "sz", sym
    else:
        import re
        if re.match(r"^[A-Za-z]{1,8}$", s):
            return "us", s.upper()
        if re.match(r"^\d{5}$", s):
            return "hk", s
        if re.match(r"^6\d{5}$", s):
            return "sh", s
        if re.match(r"^[0189]\d{5}$", s):
            return "sz", s
    return "", ""


def ticker(code):
    return parse(code)[1]


def short_code(code):
    """界面/配置用的短码：去掉市场前缀与后缀。"""
    return ticker(code)


def sina_sym(code):
    mk, sym = parse(code)
    if mk == "us":
        return "gb_" + sym.lower()
    if mk == "hk":
        return "rt_hk" + sym          # 港股实时源（腾讯延迟 15 分钟）
    if mk in ("sh", "sz"):
        return mk + sym
    return ""


def tx_sym(code):
    mk, sym = parse(code)
    return mk + sym if mk else ""


def em_secid(code):
    mk, sym = parse(code)
    if mk == "us":
        return ("106." if str(code).upper().endswith(".N") else "105.") + sym
    if mk == "hk":
        return "116." + sym
    if mk == "sh":
        return "1." + sym
    if mk == "sz":
        return "0." + sym
    return ""


def _get(url, headers=None, timeout=6):
    return netutil.get(url, headers=headers or UA_API,
                       timeout=timeout, max_bytes=DL_MAX)


def _f(x):
    try:
        v = float(x)
        return v if v == v and abs(v) < 1e15 else None
    except (TypeError, ValueError):
        return None


def _rec(name, price, prev, open_, high, low, src, amount=None, volume=None):
    """拼统一记录并算 VWAP 三行。price 缺失返回 None。"""
    if price is None or price <= 0:
        return None
    if prev is None or prev <= 0:
        prev = None
    chg = (price - prev) if prev is not None else None
    pct = (chg / prev * 100.0) if (prev is not None and chg is not None) else None
    rec = {"name": str(name or "").strip(), "price": price, "prev": prev,
           "open": open_, "high": high, "low": low,
           "chg": chg, "pct": pct, "src": src, "ts": time.time(),
           "amount": amount, "volume": volume,
           "avg": None, "avgRed": None, "avgGreen": None}
    # 实时均价 = 当日累计成交额 ÷ 累计成交量（MONEY/VOL）；须 >0 且落在
    # 当日低99%~高101%。这一行显示当日均价（同花顺公式里的「平均价」）。
    if amount and volume and amount > 0 and volume > 0 and high and low:
        a = amount / volume
        if a > 0 and low * 0.99 <= a <= high * 1.01:
            rec["avg"] = a
            # 速度优先：红/绿线沿用当日均价基准，不再额外请求分时接口。
            # 与同花顺分时均价线口径约差 0.01，用户 2026-12-01 确认可接受。
            rec["avgRed"] = a / AVG_K
            rec["avgGreen"] = a * AVG_K
    return rec


# ---------------------------------------------------------------- 新浪
def fetch_sina(codes, timeout=6):
    """新浪三市场实时。GBK + Referer；字段布局按符号前缀分别解析。"""
    want = {}
    for c in codes:
        sym = sina_sym(c)
        if sym:
            want[sym] = c
    if not want:
        return {}
    try:
        raw = _get(SINA_QT + ",".join(want),
                   headers={"User-Agent": UA_WEB, "Referer": SINA_REFERER},
                   timeout=timeout)
        text = raw.decode("gbk", "replace")
    except Exception:
        return {}
    out = {}
    for line in text.splitlines():
        if "hq_str_" not in line or "=" not in line:
            continue
        key = line.split("hq_str_", 1)[1].split("=", 1)[0].strip()
        code = want.get(key)
        if not code:
            continue
        body = line.split('="', 1)[1].rsplit('"', 1)[0] if '="' in line else ""
        f = body.split(",")
        if len(f) < 8:
            continue
        if key.startswith("rt_hk"):
            # 港股实时: 0英名 1中文名 2开 3昨收 4高 5低 6现价 11成交额 12成交量(股)
            name = f[1] or f[0]
            rec = _rec(name, _f(f[6]), _f(f[3]), _f(f[2]), _f(f[4]), _f(f[5]), "sina",
                       _f(f[11]) if len(f) > 11 else None,
                       _f(f[12]) if len(f) > 12 else None)
        elif key.startswith("gb_"):
            # 美股: 0名 1现价 5开 6高 7低 26昨收（无可靠成交额/量）
            rec = _rec(f[0], _f(f[1]), _f(f[26]) if len(f) > 26 else None,
                       _f(f[5]), _f(f[6]), _f(f[7]), "sina")
        else:
            # 沪深: 0名 1开 2昨收 3现价 4高 5低 8成交量(股) 9成交额(元)
            rec = _rec(f[0], _f(f[3]), _f(f[2]), _f(f[1]), _f(f[4]), _f(f[5]), "sina",
                       _f(f[9]) if len(f) > 9 else None,
                       _f(f[8]) if len(f) > 8 else None)
        if rec:
            out[code] = rec
    return out


# ---------------------------------------------------------------- 东方财富
def fetch_em(codes, timeout=6):
    """东财：JSON，价格按 f1 缩放；f5量（沪深手×100）、f6额。"""
    want = {}
    for c in codes:
        sid = em_secid(c)
        if sid:
            want[sid] = c
    if not want:
        return {}
    url = EM_ULIST.replace("secids=", "secids=" + ",".join(want))
    try:
        import json
        env = json.loads(_get(url, timeout=timeout).decode("utf-8", "replace"))
    except Exception:
        return {}
    out = {}
    for d in ((env.get("data") or {}).get("diff") or []):
        if not isinstance(d, dict):
            continue
        key = f"{d.get('f13')}.{d.get('f12')}"
        code = want.get(key)
        if not code:
            continue
        dec = d.get("f1")
        try:
            k = 10 ** int(dec) if dec is not None else 1000
        except (TypeError, ValueError):
            k = 1000
        price = _f(d.get("f2"))
        if price is None:
            continue
        scale = lambda v: (_f(v) / k if _f(v) is not None else None)
        amount = _f(d.get("f6"))
        vol_raw = _f(d.get("f5"))
        volume = None
        if vol_raw is not None:
            if key.startswith("1.") or key.startswith("0."):
                volume = vol_raw * 100.0        # 沪深 f5 单位=手
            elif key.startswith("116."):
                volume = vol_raw                # 港股已是股
        rec = _rec(d.get("f14"), scale(d.get("f2")), scale(d.get("f18")),
                   scale(d.get("f17")), scale(d.get("f15")), scale(d.get("f16")),
                   "em", amount, volume)
        if rec:
            out[code] = rec
    return out


# ---------------------------------------------------------------- 腾讯
def fetch_tencent(codes, timeout=6):
    """腾讯 ~ 分隔：1名 3现价 4昨收 5开 33高 34低；额/量按市场取。"""
    want = {}
    for c in codes:
        sym = tx_sym(c)
        if sym:
            want[sym] = c
    if not want:
        return {}
    try:
        text = _get(TX_QT + ",".join(want), timeout=timeout).decode("gbk", "replace")
    except Exception:
        return {}
    out = {}
    for line in text.splitlines():
        if '="' not in line or "~" not in line:
            continue
        key = line.split("v_", 1)[1].split("=", 1)[0].strip() if "v_" in line else ""
        code = want.get(key)
        if not code:
            continue
        body = line.split('="', 1)[1].rsplit('"', 1)[0]
        f = body.split("~")
        if len(f) < 35:
            continue
        price = _f(f[3])
        if price is None:
            continue
        mk, _ = parse(code)
        amount = volume = None
        if mk in ("sh", "sz") and len(f) > 36:
            combo = f[36].split("/")     # 沪深复合字段「现价/手数/成交额元」
            if len(combo) >= 3:
                hands = _f(combo[1])
                amount = _f(combo[2])
                if hands is not None:
                    volume = hands * 100.0
        elif mk == "hk" and len(f) > 37:
            amount = _f(f[37])           # 港股 f37额、f36量
            volume = _f(f[36])
        rec = _rec(f[1], price, _f(f[4]), _f(f[5]), _f(f[33]), _f(f[34]),
                   "tx", amount, volume)
        if rec:
            out[code] = rec
    return out


# ---------------------------------------------------------------- 接力入口
def fetch_quotes(codes, timeout=6):
    """新浪 → 东财 → 腾讯 接力。已取到价的代码不再进下一个源。"""
    out = {}
    todo = [c for c in codes if em_secid(c)]
    for fn in (fetch_sina, fetch_em, fetch_tencent):
        if not todo:
            break
        try:
            got = fn(todo, timeout=timeout)
        except Exception:
            got = {}
        for c, rec in (got or {}).items():
            if rec and rec.get("price") is not None and c not in out:
                out[c] = rec
        todo = [c for c in todo if c not in out]
    return out
