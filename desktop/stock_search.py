# -*- coding: utf-8 -*-
"""股票搜索（对齐安卓版 StockSearch）—— 多源接力 + 本地缓存。

数据源优先级：东财 suggest → 腾讯 smartbox。任一源成功即返回；全部失败时
回退本地缓存（上次搜过的结果落盘）。只保留 美股、港股、沪深A股 正股，
过滤期货/基金/ETF/指数/轮证。

稳定性：东财/腾讯两个接口**并行**请求，谁先返回用谁；主线程只等
HARD_TIMEOUT(2.5s)，到点未返回就放弃网络、回退缓存（DNS 阶段 hang
也不怕）。调用方（app.py）另有后台线程 + 看门狗，界面永不阻塞。
2026-12-01：删掉从未真正解析成功的新浪 suggest 兜底（死代码），并把
缓存改为内存 + 原子写盘 + 线程锁。
"""
import json
import os
import queue
import threading
import time
import urllib.parse

import netutil

EM_URL = ("https://searchapi.eastmoney.com/api/suggest/get"
          "?input={q}&type=14&token=D43BF722C8E33BDC906FB84D85E326E8&count=20")
TX_URL = "https://smartbox.gtimg.cn/s3/?q={q}&t=all"
UA = {"User-Agent": "Mozilla/5.0"}
DL_MAX = 2 * 1024 * 1024

# 内置常用正股：命中即秒回，完全不依赖网络（杜绝偶发 DNS/连接 hang 导致的超时）
# 只放正股，不放轮证/ETF；代码与缓存中已验证的结果一致。
LOCAL_STOCKS = [
    {"code": "hk00700", "name": "腾讯控股", "market": "港股", "raw_code": "00700"},
    {"code": "hk80700", "name": "腾讯控股-R", "market": "港股", "raw_code": "80700"},
    {"code": "hk01698", "name": "腾讯音乐-SW", "market": "港股", "raw_code": "01698"},
    {"code": "usTME.N", "name": "腾讯音乐", "market": "美股", "raw_code": "TME"},
    {"code": "hk01810", "name": "小米集团-W", "market": "港股", "raw_code": "01810"},
    {"code": "hk81810", "name": "小米集团-WR", "market": "港股", "raw_code": "81810"},
    {"code": "sh688981", "name": "中芯国际", "market": "沪A", "raw_code": "688981"},
    {"code": "hk00981", "name": "中芯国际", "market": "港股", "raw_code": "00981"},
    {"code": "sh600519", "name": "贵州茅台", "market": "沪A", "raw_code": "600519"},
    {"code": "usGOOG.OQ", "name": "谷歌-C", "market": "美股", "raw_code": "GOOG"},
    {"code": "usGOOGL.OQ", "name": "谷歌-A", "market": "美股", "raw_code": "GOOGL"},
    {"code": "usSPCX.OQ", "name": "SpaceX", "market": "美股", "raw_code": "SPCX"},
    {"code": "sz000700", "name": "模塑科技", "market": "深A", "raw_code": "000700"},
    {"code": "sz300700", "name": "岱勒新材", "market": "深A", "raw_code": "300700"},
    {"code": "sh600700", "name": "*ST数码", "market": "沪A", "raw_code": "600700"},
    {"code": "sh688825", "name": "长鑫科技", "market": "沪A", "raw_code": "688825"},
]


def _local_search(kw):
    """内置词典匹配：名称/代码/纯代码包含关键词即返回，零网络等待。"""
    k = kw.lower()
    out = []
    for it in LOCAL_STOCKS:
        if (k in it["name"].lower() or k in it["raw_code"].lower()
                or k in it["code"].lower()):
            out.append(dict(it))
    return out

# 本地缓存：成功结果按关键词落盘，网络全挂时兜底。
# 2026-12-01 对抗审查：补内存缓存 + 线程锁 + 原子写盘，杜绝多线程搜索
# 互相覆盖半截 JSON，也不再每次搜索都重读整份缓存文件。
_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "data", "search_cache.json")
_CACHE_MAX = 200          # 最多缓存词条数
_CACHE_TTL = 30 * 86400   # 30 天有效
_CACHE_FILE_MAX = 2 * 1024 * 1024
_CACHE_LOCK = threading.RLock()
_CACHE_MEM = None         # 惰性加载的内存镜像（dict）


def _reject_const(_name):
    return None             # 缓存里的 NaN/Infinity 直接丢成 None


def _load_cache():
    """读缓存（带内存镜像）。失败返回空 dict，绝不抛异常。"""
    global _CACHE_MEM
    with _CACHE_LOCK:
        if _CACHE_MEM is not None:
            return _CACHE_MEM
        d = {}
        try:
            if (os.path.exists(_CACHE_FILE)
                    and os.path.getsize(_CACHE_FILE) <= _CACHE_FILE_MAX):
                with open(_CACHE_FILE, "r", encoding="utf-8") as f:
                    raw = json.load(f, parse_constant=_reject_const)
                if isinstance(raw, dict):
                    d = raw
        except Exception:
            d = {}
        _CACHE_MEM = d
        return d


def _save_cache(cache):
    """原子写盘：先写 .tmp 再 os.replace；失败不影响内存里的搜索结果。"""
    try:
        os.makedirs(os.path.dirname(_CACHE_FILE), exist_ok=True)
        # 容量控制：超出就丢最早写入的
        while len(cache) > _CACHE_MAX:
            oldest = min(cache, key=lambda k: (cache[k] or {}).get("t", 0))
            del cache[oldest]
        tmp = _CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
        os.replace(tmp, _CACHE_FILE)
    except Exception:
        try:
            if os.path.exists(_CACHE_FILE + ".tmp"):
                os.remove(_CACHE_FILE + ".tmp")
        except Exception:
            pass


def _fetch(url, timeout):
    """取一个 URL 的原始 bytes；失败/超时返回 None。"""
    try:
        return netutil.get(url, headers=UA, timeout=timeout, max_bytes=DL_MAX)
    except Exception:
        return None


def _decode(raw):
    if not raw:
        return ""
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "replace")


def _parse_em(raw):
    """东财 JSON → 候选列表。"""
    out = []
    try:
        env = json.loads(_decode(raw))
    except Exception:
        return out
    data = ((env.get("QuotationCodeTable") or {}).get("Data")) or []
    seen = set()
    for d in data:
        if not isinstance(d, dict):
            continue
        quote_id = str(d.get("QuoteID") or "")
        code = str(d.get("Code") or "").strip()
        name = str(d.get("Name") or "").strip()
        classify = str(d.get("Classify") or "")
        if not code or not name:
            continue
        market = full = None
        if classify == "UsStock" and (quote_id.startswith("105.") or quote_id.startswith("106.")):
            market = "美股"
            full = "us" + code.upper() + (".N" if quote_id.startswith("106.") else ".OQ")
        elif classify == "HK" and quote_id.startswith("116."):
            market = "港股"
            full = "hk" + code
        elif quote_id.startswith("1.") and classify in ("AStock", "23"):
            market = "沪A"
            full = "sh" + code
        elif classify == "AStock" and quote_id.startswith("0."):
            market = "深A"
            full = "sz" + code
        if not market or not full or full in seen:
            continue
        seen.add(full)
        out.append({"code": full, "name": name, "market": market, "raw_code": code})
        if len(out) >= 20:
            break
    return out


def _unescape_unicode(s):
    """把 \\u817e\\u8baf 这种转义字面量还原成中文。"""
    try:
        # 用 json 解析 "\"...\"" 完成 \uXXXX 解码
        return json.loads('"' + s.replace('"', '\\"') + '"')
    except Exception:
        return s


def _parse_tx(raw):
    """腾讯 smartbox → 候选列表。格式 v_hint="市场~代码~名称~拼音~类型^..."

    类型标记：GP/GP-A/GP-A-KCB=正股；QZ/ZS/ETT 等=轮证/指数/基金，过滤。
    美股代码带后缀 .oq/.n/.ps/.am，统一归一到内部码。
    """
    out = []
    s = _decode(raw)
    if '="' not in s:
        return out
    body = s.split('="', 1)[1].rstrip('";\r\n')
    body = _unescape_unicode(body)   # \uXXXX → 中文
    seen = set()
    for seg in body.split("^"):
        parts = seg.split("~")
        if len(parts) < 5:
            continue
        mkt, code, name, _py, typ = parts[0], parts[1], parts[2], parts[3], parts[4]
        if not code or not name:
            continue
        # 只接受正股类型
        if not (typ == "GP" or typ.startswith("GP-")):
            continue
        code = code.lower()
        if mkt == "hk":
            market, full = "港股", "hk" + code
        elif mkt == "sh":
            market, full = "沪A", "sh" + code
        elif mkt == "sz":
            market, full = "深A", "sz" + code
        elif mkt == "us":
            market = "美股"
            base = code.split(".")[0].upper()
            full = "us" + base + (".N" if code.endswith(".n") else ".OQ")
        else:
            continue
        if full in seen:
            continue
        seen.add(full)
        # 美股 .ps 结尾的是 ADR，降权到后面（港股/沪深正股优先）
        adr = (mkt == "us" and code.endswith(".ps"))
        out.append({"code": full, "name": name, "market": market,
                    "raw_code": code, "_adr": adr})
        if len(out) >= 20:
            break
    # 非 ADR 优先，保持原有相对顺序
    out.sort(key=lambda x: x.get("_adr", False))
    for x in out:
        x.pop("_adr", None)
    return out


HARD_TIMEOUT = 2.5   # 网络等待硬上限：到点必返回（哪怕 DNS 还在 hang）


def search(keyword, timeout=6):
    """返回候选列表 [{code, name, market, raw_code}]，code 为完整内部代码。

    ① 内置词典 → ② 东财/腾讯**并行**请求 → ③ 本地缓存兜底。
    网络段最多等 HARD_TIMEOUT 秒，绝不让单源 hang 拖垮整体。
    """
    kw = str(keyword or "").strip()
    if not kw:
        return []
    # ⓪ 内置词典：常见股秒回，完全不碰网络
    local = _local_search(kw)
    if local:
        return local

    # ① 两源并行：谁先返回有效结果就用谁
    per = max(1.0, min(timeout - 0.5, HARD_TIMEOUT))
    q = queue.Queue()
    qkw = urllib.parse.quote(kw)

    def worker(fn, parse):
        try:
            items = parse(_fetch(fn.format(q=qkw), per))
        except Exception:
            items = []
        q.put(items)          # 每源无论成败都投递一次，主线程只收第一个有效结果

    for fn, parse in ((EM_URL, _parse_em), (TX_URL, _parse_tx)):
        threading.Thread(target=worker, args=(fn, parse), daemon=True).start()

    deadline = time.time() + HARD_TIMEOUT
    while True:
        remain = deadline - time.time()
        if remain <= 0:
            break
        try:
            items = q.get(timeout=remain)
        except queue.Empty:
            break
        if items:
            _cache_put(kw, items)
            return items

    # ② 全部失败 → 本地缓存兜底
    return _cache_get(kw)


def _cache_put(kw, items):
    cache = _load_cache()
    with _CACHE_LOCK:
        cache[kw] = {"t": time.time(), "items": items}
        _save_cache(cache)


def _cache_get(kw):
    cache = _load_cache()
    with _CACHE_LOCK:
        ent = cache.get(kw)
    if not ent:
        return []
    if time.time() - (ent.get("t") or 0) > _CACHE_TTL:
        return []
    return ent.get("items") or []
