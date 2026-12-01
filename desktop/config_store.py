# -*- coding: utf-8 -*-
"""本应用的设置（config.json，就在程序旁边）—— 多股票版（对齐安卓版）。

标的不再写死：stocks 是一串 {code, name, param_alerts}，最多 10 只，
支持沪深 A 股（含科创板/创业板）、港股、美股；可增删、排序。每只股票
各自带一套参数表提醒勾选（param_alerts）。配置原子写盘、类型收敛、防呆
（这些安全加固从旧版完整保留）。

代码口径与安卓版一致，用带市场前缀的完整代码：
  usGOOG.OQ / usSPCX.OQ（美股，.OQ 纳斯达克 / .N 纽交所）
  hk01810（港股）、sh600519 / sh688981（沪 A/科创）、sz000001（深 A）
"""
import copy
import datetime
import json
import math
import os
import re

import params as pm

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "config.json")
RUN_LOG = os.path.join(HERE, "data", "run.log")
CFG_MAX = 8 * 1024 * 1024      # 配置文件尺寸上限（正常几 KB；防异常大文件拖死解析）
_NUM_CAP = 1e12                # 数值量级上限：1e300 这类会把阈值算飞，超限回退默认

MAX_STOCKS = 10                # 股票上限（对齐安卓版）

# 默认标的：沿用旧版两只美股（用户现有配置会被保留，见 _coerce_stocks）
DEFAULT_STOCKS = [
    ("usGOOG.OQ", "谷歌C"),
    ("usSPCX.OQ", "SpaceX"),
]


# 界面通知钩子（2026-12-01）：由 app 注入 ui_notify，让配置读/写失败也能
# 显示到参数表下方提示条；未注入（如 selftest 单独跑本模块）时只写日志。
UI_NOTIFY = None


def _log(msg):
    """异常写进 data/run.log；换行压成空格防伪造日志结构；失败不拦主流程。"""
    flat = " ".join(str(msg).splitlines()) or str(msg)
    try:
        os.makedirs(os.path.dirname(RUN_LOG), exist_ok=True)
        with open(RUN_LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {flat}\n")
    except Exception:
        pass
    if UI_NOTIFY is not None:
        try:
            UI_NOTIFY(flat)
        except Exception:
            pass


def norm_code(s):
    """归一化为完整代码；非法返回 ''。对齐安卓版 QuoteRepo.parse 的市场口径。

    支持：usGOOG.OQ / GOOG → usGOOG.OQ；hk01810 / 01810 → hk01810；
    sh600519 / 600519 / 688981 → sh…；sz000001 / 000001 → sz…。
    """
    t = str(s or "").strip()
    low = t.lower()
    if low.startswith("us"):
        sym = t[2:].split(".")[0].strip().upper()
        if re.match(r"^[A-Z0-9]{1,8}$", sym):
            suffix = ".N" if t.upper().endswith(".N") else ".OQ"
            return "us" + sym + suffix
        return ""
    if low.startswith("hk"):
        sym = t[2:].split(".")[0].strip()
        return "hk" + sym if re.match(r"^\d{4,6}$", sym) else ""
    if low.startswith("sh"):
        sym = t[2:].split(".")[0].strip()
        return "sh" + sym if re.match(r"^\d{6}$", sym) else ""
    if low.startswith("sz"):
        sym = t[2:].split(".")[0].strip()
        return "sz" + sym if re.match(r"^\d{6}$", sym) else ""
    # 裸输入：字母按美股（可带 .N 纽交所后缀），5 位数字按港股，
    # 6 位 6 开头按沪、0/1/8/9 按深
    m = re.match(r"^([A-Za-z]{1,8})(?:\.(OQ|N))?$", t, re.I)
    if m:
        suffix = ".N" if (m.group(2) or "").upper() == "N" else ".OQ"
        return "us" + m.group(1).upper() + suffix
    if re.match(r"^\d{5}$", t):
        return "hk" + t
    if re.match(r"^6\d{5}$", t):
        return "sh" + t
    if re.match(r"^[0189]\d{5}$", t):
        return "sz" + t
    return ""


def market_of(code):
    """代码属于哪个市场：美股 / 港股 / 沪A / 深A / ''（用于 UI 与均价隐藏）。"""
    c = norm_code(code)
    if c.startswith("us"):
        return "美股"
    if c.startswith("hk"):
        return "港股"
    if c.startswith("sh"):
        return "沪A"
    if c.startswith("sz"):
        return "深A"
    return ""


def _rename_param_key(name):
    """旧键翻译：极限上轨→极上轨、极限下轨→极下轨、其余去「极限」。"""
    if name == "极限上轨":
        return "极上轨"
    if name == "极限下轨":
        return "极下轨"
    if isinstance(name, str) and name.startswith("极限"):
        return name[2:]
    return name


def _safe_name(s, fallback):
    """股票名只留可打印字符、压掉换行/控制符，防日志与界面文本注入。"""
    t = "".join(ch for ch in str(s or "")
                if ch.isprintable() and ch not in "\r\n\t")
    t = t.strip()[:40]
    return t or str(fallback)


def _default_param_alerts():
    return {p: {name: True for name in pm.PARAM_NAMES} for p in pm.PERIODS}


def _stock_default(code, name):
    return {"code": code, "name": name, "param_alerts": _default_param_alerts()}


DEFAULTS = {
    "stocks": [_stock_default(*s) for s in DEFAULT_STOCKS],
    "refresh_sec": 5,
    "alert_near_pct": 0.002,
    "alert_hold": 5,
    "auto_fetch": {"enabled": True, "at": "09:30", "retry_min": 5},
}


def _reject_const(name):
    """json 解析阶段拦下 NaN / Infinity / -Infinity。"""
    raise ValueError(f"配置里不允许 {name}（非有限数值）")


def _coerce_scalar(default, val):
    """单个值按默认值的类型收，收不动回退默认（三道闸）。"""
    if default is None:
        return val if isinstance(val, (str, type(None))) else None
    if isinstance(default, bool):
        if isinstance(val, bool):
            return val
        if isinstance(val, str):
            s = val.strip().lower()
            if s in ("1", "true", "yes", "on", "是"):
                return True
            if s in ("0", "false", "no", "off", "否", ""):
                return False
            return default
        if isinstance(val, (int, float)) and math.isfinite(float(val)):
            return bool(val)
        return default
    if isinstance(default, int) and not isinstance(default, bool):
        try:
            f = float(val)
            if not math.isfinite(f) or abs(f) > _NUM_CAP:
                return default
            if default >= 0 and f < 0:
                return default
            return int(f)
        except (TypeError, ValueError, OverflowError):
            return default
    if isinstance(default, float):
        try:
            f = float(val)
            return f if (math.isfinite(f) and abs(f) <= _NUM_CAP) else default
        except (TypeError, ValueError, OverflowError):
            return default
    if isinstance(default, str):
        return val if isinstance(val, str) else default
    if isinstance(default, list):
        return val if isinstance(val, list) else default
    return val if type(val) is type(default) else default


def _coerce_alerts(val, base=None):
    """param_alerts 收成完整 {周期: {参数: bool}}，缺的按 base 补。"""
    out = copy.deepcopy(base if base is not None else _default_param_alerts())
    if isinstance(val, dict):
        for p in out:
            sub = val.get(p)
            if not isinstance(sub, dict):
                continue
            renamed = {}
            for k, v in sub.items():
                nk = _rename_param_key(k)
                if k != nk and nk in sub:
                    continue               # 新键优先，旧键不反覆盖
                renamed[nk] = v
            for name in out[p]:
                out[p][name] = _coerce_scalar(True, renamed.get(name, True))
    return out


def _coerce(key, val):
    default = DEFAULTS[key]
    if key == "stocks":
        return _coerce_stocks(val)
    if key == "auto_fetch" and isinstance(val, dict):
        out = {k: _coerce_scalar(dv, val.get(k)) for k, dv in default.items()}
        if str(out.get("at", "")).strip().replace("：", ":") in ("08:30", "8:30"):
            out["at"] = "09:30"
        return out
    if isinstance(default, dict):
        if isinstance(val, dict):
            return {k: _coerce_scalar(dv, val.get(k)) for k, dv in default.items()}
        return {k: default[k] for k in default}
    return _coerce_scalar(default, val)


def _coerce_stocks(disk_list):
    """从磁盘收敛股票列表：只保留合法、去重，最多 10 只；沿用各自勾选。

    兼容旧版固定双股的 config.json（就是两只合法美股 → 原样保留）。
    """
    out, seen = [], set()
    for de in (disk_list if isinstance(disk_list, list) else []):
        if len(out) >= MAX_STOCKS:
            break
        if not isinstance(de, dict):
            continue
        code = norm_code(de.get("code"))
        if not code or code in seen:
            continue
        seen.add(code)
        st = _stock_default(code, _safe_name(de.get("name"), code))
        st["param_alerts"] = _coerce_alerts(de.get("param_alerts"),
                                            st["param_alerts"])
        out.append(st)
    if not out:
        out = copy.deepcopy(DEFAULTS["stocks"])
    return out


def load():
    cfg = copy.deepcopy(DEFAULTS)
    disk = None
    if os.path.exists(PATH):
        try:
            if os.path.getsize(PATH) > CFG_MAX:
                raise ValueError(f"配置文件过大（>{CFG_MAX} 字节）")
            with open(PATH, encoding="utf-8") as f:
                disk = json.load(f, parse_constant=_reject_const)
            for k, v in (disk or {}).items():
                if k in DEFAULTS:
                    cfg[k] = _coerce(k, v)
        except Exception as e:
            _log(f"配置读取失败，改用默认值：{e}")
            try:
                if os.path.exists(PATH):
                    import shutil
                    shutil.copy2(PATH, PATH + ".corrupt")
            except Exception:
                pass
            disk = None
    # 旧版全局 param_alerts → 只补给磁盘里没单独存过勾选的股票
    if disk and isinstance(disk.get("param_alerts"), dict):
        shared = _coerce_alerts(disk["param_alerts"])
        have_own = set()
        disk_stocks = disk.get("stocks")
        if isinstance(disk_stocks, list):
            for de in disk_stocks:
                if isinstance(de, dict) and isinstance(de.get("param_alerts"), dict):
                    code = norm_code(de.get("code"))
                    if code:
                        have_own.add(code)
        for st in cfg["stocks"]:
            if st["code"] not in have_own:
                st["param_alerts"] = copy.deepcopy(shared)
    return cfg


def save(cfg):
    """原子写盘：先写 .part 再 os.replace。成功 True，失败写日志返回 False。"""
    tmp = PATH + ".part"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, PATH)
        return True
    except Exception as e:
        _log(f"配置保存失败：{e}")
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        return False


# ---------------- 股票增删排序（对齐安卓版设置页） ----------------
def add_stock(cfg, code, name):
    """加一只股票，返回 (新配置, 提示)。满 10 只/重复/非法码不改。"""
    cfg = copy.deepcopy(cfg)
    full = norm_code(code)
    if not full:
        return cfg, "代码不认识"
    stocks = cfg.setdefault("stocks", [])
    if any(s.get("code") == full for s in stocks):
        return cfg, "已在列表里"
    if len(stocks) >= MAX_STOCKS:
        return cfg, f"已达上限 {MAX_STOCKS} 只，请先删一只"
    stocks.append(_stock_default(full, _safe_name(name, full)))
    cfg["stocks"] = _coerce_stocks(stocks)
    save(cfg)
    return cfg, ""


def remove_stock(cfg, code):
    full = norm_code(code)
    cfg = copy.deepcopy(cfg)
    cfg["stocks"] = [s for s in cfg.get("stocks", []) if s.get("code") != full]
    save(cfg)
    return cfg


def move_stock(cfg, code, delta):
    """按 code 找到股票，前移(delta=-1)/后移(+1)，边界不动。"""
    cfg = copy.deepcopy(cfg)
    ss = cfg.get("stocks", [])
    full = norm_code(code)
    i = next((n for n, s in enumerate(ss) if s.get("code") == full), -1)
    j = i + delta
    if i < 0 or j < 0 or j >= len(ss):
        return cfg, False
    ss[i], ss[j] = ss[j], ss[i]
    save(cfg)
    return cfg, True


def set_alert(cfg, code, period, name, on):
    """改某只股票某档的提醒勾选，就地落盘。"""
    full = norm_code(code)
    for st in cfg.get("stocks", []):
        if st.get("code") != full:
            continue
        pa = st.setdefault("param_alerts", {})
        po = pa.setdefault(period, {})
        for nm in pm.PARAM_NAMES:
            po.setdefault(nm, True)
        if name in po:
            po[name] = bool(on)
        save(cfg)
        return True
    return False


def alert_on(cfg, code, period, name, default=True):
    full = norm_code(code)
    for st in cfg.get("stocks", []):
        if st.get("code") == full:
            po = (st.get("param_alerts") or {}).get(period) or {}
            return bool(po.get(name, default))
    return default


def set_all_alerts(cfg, code, on):
    full = norm_code(code)
    for st in cfg.get("stocks", []):
        if st.get("code") != full:
            continue
        st["param_alerts"] = {p: {nm: bool(on) for nm in pm.PARAM_NAMES}
                              for p in pm.PERIODS}
        save(cfg)
        return True
    return False
