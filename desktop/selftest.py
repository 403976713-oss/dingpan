# -*- coding: utf-8 -*-
"""不带界面的链路自检（2026-11-24 换股改版：美股双股、无轮证）

跑法：.venv\\Scripts\\python.exe selftest.py

它做三件事：
  1. 实时行情链路（新浪 → 东财 → 腾讯）：拉谷歌C + SpaceX 两只的现价并核对字段；
  2. 走一遍**参数表**那条链路（取日K → 19 项参数 × 日K/周K/月K，两只各一份），
     把整张表打出来，并核对「缺项只由根数决定」这条规则（写错一位的话界面上
     只是几个「—」，很难发现）；
  3. 每日定点自动拉取（08:30）判定 + 配置规整回归（纯合成，不联网）。
"""
import time

import config_store as cfgmod
import kline as kl
import params as pm
import quotes as qs


def _w(s):
    """字符串的**显示宽度**（中文按 2 格算）—— 直接 ljust 只数字符，中文名会歪。"""
    return sum(2 if ord(c) > 127 else 1 for c in s)


def _lpad(s, n):
    return " " * max(0, n - _w(s)) + s


def _rpad(s, n):
    return s + " " * max(0, n - _w(s))


def quotes_section(cfg):
    """实时行情链路：两只股票都取到价、字段自洽。"""
    print("\n【行情】新浪 → 东财 → 腾讯 接力")
    codes = [st["code"] for st in cfg["stocks"]]
    t0 = time.time()
    got = qs.fetch_quotes(codes)
    print(f"  耗时 {time.time() - t0:.2f}s")
    for st in cfg["stocks"]:
        code = st["code"]
        r = got.get(code)
        assert r and r.get("price"), f"{code} 三个行情源都没取到价"
        price, prev = r["price"], r.get("prev")
        assert price > 0, f"{code} 现价异常：{price}"
        if prev:
            assert prev > 0, f"{code} 昨收异常：{prev}"
            pct = (price - prev) / prev * 100.0
            assert abs(pct - (r.get("pct") or 0)) < 0.01 or r.get("pct") is None, \
                f"{code} 涨跌% 与价/昨收对不上：{r}"
        hi, lo = r.get("high"), r.get("low")
        if hi and lo:
            assert hi >= lo, f"{code} 最高 < 最低：{hi} / {lo}"
        print(f"  {st['name']:8} {code}: 现价 {price}  昨收 {prev}  "
              f"涨跌 {r.get('pct'):.2f}%  高 {hi}  低 {lo}  源={r['src']}")
    print("  行情链路：通过")


def params_section(cfg):
    """参数表那条链路：日K → 19 项参数 ×（日K/周K/月K），每只股票一份。

    和界面参数表走的是同一套 kline.py / params.py，所以这里打出来的数
    就是界面上会看到的数 —— 不开界面也能核对。
    """
    for st in cfg["stocks"]:
        code = st["code"]
        print(f"\n【参数表】日K -> {len(pm.PARAM_NAMES)} 项参数（{code} {st.get('name', '')}）")
        t0 = time.time()
        ok, bars, err, src = kl.daily(code)
        if not ok:
            print(f"  日K 取不到：{err}")
            continue
        print(f"  {len(bars)} 根  {bars[0]['date']} ~ {bars[-1]['date']}  "
              f"源={'当天缓存' if src == 'cache' else '刚拉的网络'}  "
              f"耗时 {time.time() - t0:.2f}s")
        snap = pm.compute_all(bars)
        note = ""
        if snap["periods"]["日K"].get("dropped"):
            note = (f"（今天 {snap['raw_date']} 那根 {snap['raw_close']} 不计入 —— "
                    f"正在走的周期K不参与计算）")
        print(f"  基准 {snap['date']} 收 {snap['close']}{note}")
        print("  " + _rpad("参数", 14) + "".join(_lpad(p, 9) for p in pm.PERIODS))
        for nm in pm.PARAM_NAMES:
            cells = []
            for p in pm.PERIODS:
                v = snap["periods"][p]["params"].get(nm)
                cells.append(_lpad("—" if v is None else f"{v:g}", 9))
            print("  " + _rpad(nm, 14) + "".join(cells))
        print("  用到几根：" + "  ".join(
            f"{p} {snap['periods'][p]['raw_n']}→{snap['periods'][p]['n']}"
            for p in pm.PERIODS))

        # 5后（2026-11-24 新增，原「极限5后」）：(前2日收盘 + 前1日收盘)/2，按 round2 收值。
        assert len(pm.PARAM_NAMES) == 19 and "5后" in pm.PARAM_NAMES, \
            f"参数应为 19 项且含5后：{pm.PARAM_NAMES}"
        day_series = pm.drop_running(bars, "日K")
        if len(day_series) >= 3:
            expect_5h = pm.round2((day_series[-3]["close"]
                                   + day_series[-2]["close"]) / 2.0)
            got_5h = snap["periods"]["日K"]["params"]["5后"]
            assert got_5h == expect_5h, \
                f"{code} 5后算错：应 {expect_5h}，实际 {got_5h}"

        # 缺项规则核对：N均要 n≥N−1、N明要 n≥N−2，够不够必须**只**由根数决定。
        for p in pm.PERIODS:
            r = snap["periods"][p]
            n, prm = r["n"], r["params"]
            if n < 3:
                continue
            for N in (5, 10, 20, 30, 60, 120, 250):
                assert (prm[f"{N}均"] is not None) == (n >= N - 1), \
                    f"{code} {p} {N}均：{n} 根时该{'有' if n >= N - 1 else '没有'}值"
                assert (prm[f"{N}明"] is not None) == (n >= N - 2), \
                    f"{code} {p} {N}明：{n} 根时该{'有' if n >= N - 2 else '没有'}值"
        miss = {p: snap["missing"][p] for p in pm.PERIODS if snap["missing"][p]}
        print("  缺项（根数不够，不是算错）：",
              "、".join(f"{p} {'/'.join(v)}" for p, v in miss.items()) or "无")


def us_session_section():
    """三市场时段时钟 + 剔运行K线 + 缓存新鲜度（2026-12-04 用户定调传统口径）。

    美股回归常规盘中 9:30–16:00 美东（夏令北京 21:30–04:00、冬令
    22:30–05:00），不再用 23/5 换日；A股北京 9:30–15:00、港股 9:30–16:00。
    盘前/盘后/夜盘没有日K，一律不算盘中。钉住四个要害：
      ① 三市场会话归属日 / 锚点（含美股夏令时与 A股/港股）；
      ② 盘中剔运行K；收盘后/夜盘不剔；A股/港股按各自收盘时刻；
      ③ 周末上一根周K已定型，不再误剔；盘中照剔；
      ④ 缓存新鲜度 = 拉取晚于各市场收盘定型点。
    """
    import datetime as dt
    import us_session as us
    import kline as kl

    def B(y, m, d, H, M=0):
        return dt.datetime(y, m, d, H, M)

    # ① 美股：冬令 12-10，美东 9:30=北京22:30、16:00=北京次日05:00
    for t, exp_s, exp_a in [
        (B(2026, 12, 10, 23, 0), dt.date(2026, 12, 10), dt.date(2026, 12, 10)),  # 北京23:00=ET10:00盘中
        (B(2026, 12, 11, 2, 0), dt.date(2026, 12, 10), dt.date(2026, 12, 10)),   # 北京02:00=ET13:00盘中
        (B(2026, 12, 11, 5, 0), None, dt.date(2026, 12, 11)),                    # ET16:00收盘
        (B(2026, 12, 11, 9, 30), None, dt.date(2026, 12, 11)),                   # 盘后（无夜盘K）
        (B(2026, 12, 12, 12, 0), None, dt.date(2026, 12, 14)),                   # 周末
        (B(2026, 12, 14, 11, 30), None, dt.date(2026, 12, 14)),                  # 北京周一=ET周日夜
        (B(2027, 7, 15, 11, 0), None, dt.date(2027, 7, 15)),                     # 夏令ET23:00盘后
        (B(2027, 7, 15, 22, 0), dt.date(2027, 7, 15), dt.date(2027, 7, 15)),      # 夏令ET10:00盘中
        (B(2026, 11, 27, 1, 0), dt.date(2026, 11, 26), dt.date(2026, 11, 26)),    # 冬令ET12:00盘中
    ]:
        assert us.session_date(t) == exp_s and us.anchor_date(t) == exp_a, \
            f"us {t}: session={us.session_date(t)} anchor={us.anchor_date(t)} 期望 {exp_s}/{exp_a}"
    # 美股定型点 = 美东16:00收盘：冬令北京05:00、夏令北京04:00
    assert us.last_bar_close(B(2026, 12, 11, 12, 0)) == B(2026, 12, 11, 5, 0), \
        "冬令美股收盘定型应是北京 05:00"
    assert us.last_bar_close(B(2027, 7, 15, 8, 30)) == B(2027, 7, 15, 4, 0), \
        "夏令美股收盘定型应是北京 04:00"
    assert us.last_bar_close(B(2026, 11, 27, 6, 30)) == B(2026, 11, 27, 5, 0), \
        "冬令美股收盘定型应是北京 05:00"
    # ①b A股 / 港股：北京墙钟
    assert us.session_date(B(2026, 12, 10, 10, 0), "cn") == dt.date(2026, 12, 10)
    assert us.is_open(B(2026, 12, 10, 15, 0), "cn") is False       # A股15:00收盘
    assert us.last_bar_close(B(2026, 12, 10, 15, 30), "cn") == B(2026, 12, 10, 15, 0)
    assert us.session_date(B(2026, 12, 10, 15, 30), "hk") == dt.date(2026, 12, 10)
    assert us.is_open(B(2026, 12, 10, 16, 0), "hk") is False       # 港股16:00收盘
    assert us.last_bar_close(B(2026, 12, 10, 16, 30), "hk") == B(2026, 12, 10, 16, 0)
    assert [us.market_of(c) for c in ("usGOOG.OQ", "hk01810", "sh600000", "sz000001")] \
        == ["us", "hk", "cn", "cn"]

    # ② 日K剔运行中
    def bars(*dates):
        return [{"date": d, "close": 1.0} for d in dates]
    three = bars("2026-12-08", "2026-12-09", "2026-12-10")
    got = pm.drop_running(three, "日K", now=B(2026, 12, 11, 2, 0))     # ET盘中
    assert [b["date"] for b in got] == ["2026-12-08", "2026-12-09"], \
        f"盘中K没剔掉：{[b['date'] for b in got]}"
    got = pm.drop_running(three, "日K", now=B(2026, 12, 11, 9, 30))    # ET盘后
    assert [b["date"] for b in got] == ["2026-12-08", "2026-12-09", "2026-12-10"], \
        f"收盘后定型K被误剔：{[b['date'] for b in got]}"
    got = pm.drop_running(three, "日K", now=B(2026, 12, 10, 11, 0))    # ET夜盘（无K）
    assert [b["date"] for b in got] == ["2026-12-08", "2026-12-09", "2026-12-10"], \
        f"夜盘不该剔：{[b['date'] for b in got]}"
    # A股 10:00 剔 / 16:00 不剔；港股 15:30 剔 / 16:30 不剔
    a = bars("2026-12-08", "2026-12-09", "2026-12-10")
    assert len(pm.drop_running(a, "日K", now=B(2026, 12, 10, 10, 0), market="cn")) == 2
    assert len(pm.drop_running(a, "日K", now=B(2026, 12, 10, 16, 0), market="cn")) == 3
    h = bars("2026-12-08", "2026-12-09", "2026-12-10")
    assert len(pm.drop_running(h, "日K", now=B(2026, 12, 10, 15, 30), market="hk")) == 2
    assert len(pm.drop_running(h, "日K", now=B(2026, 12, 10, 16, 30), market="hk")) == 3

    # ③ 周K：周末定型不误剔；盘中照剔
    wk = bars("2026-11-30", "2026-12-07")     # 两周（周一为桶）
    got = pm.drop_running(wk, "周K", now=B(2026, 12, 12, 12, 0), market="cn")  # 周六
    assert [b["date"] for b in got] == ["2026-11-30", "2026-12-07"], \
        f"周六不该误剔刚定型的周K：{[b['date'] for b in got]}"
    got = pm.drop_running(wk, "周K", now=B(2026, 12, 10, 11, 0), market="cn")  # 周四盘中
    assert [b["date"] for b in got] == ["2026-11-30"], \
        f"本周还在跑就该剔：{[b['date'] for b in got]}"

    # 钉住 today 的旧口径不受影响
    got = pm.drop_running(three, "日K", today=dt.date(2026, 12, 10))
    assert [b["date"] for b in got] == ["2026-12-08", "2026-12-09"]
    got = pm.drop_running(three, "日K", today=dt.date(2026, 12, 11))
    assert len(got) == 3

    # ④ 缓存新鲜度 = 拉取晚于各市场收盘定型点
    c = {"updated": "2026-12-10 09:20:00", "bars": [1]}
    assert kl.cache_fresh(c, B(2026, 12, 10, 12, 0)) is True
    assert kl.cache_fresh(c, B(2026, 12, 11, 9, 30)) is False, \
        "12-10 09:20 的缓存到次日不该算新鲜"
    a_c = {"updated": "2026-12-10 15:10:00", "bars": [1]}
    assert kl.cache_fresh(a_c, B(2026, 12, 10, 16, 0), market="cn") is True
    assert kl.cache_fresh(a_c, B(2026, 12, 10, 16, 0), market="hk") is False, \
        "港股15:10拉的在16:00收盘前，不该算新鲜"
    assert kl.cache_fresh({"updated": "坏", "bars": [1]}, B(2026, 12, 10, 12)) is False
    print("  三市场时段时钟 + 剔运行K + 缓存新鲜度：通过")


def autofetch_section():
    """每日定点自动拉取（默认 09:30）的判定 + 配置规整回归。纯合成，不联网不开窗。

    重点盯三处（对抗审查挖出来的坑）：
      ① 判据必须是「**收盘定型点之后**拉过没有」（2026-12-04 三市场常规
         时段：美股美东 16:00 收盘 = 北京 05:00 冬 / 04:00 夏；A股 15:00、
         港股 16:00 北京）—— 定型前拉的算「没更新」；
      ② 北京午夜~清晨的美股盘中K没定型，拉过也不许算「已更新」（旧口径按
         「今天拉过」被骗）；反之收盘后拉过，整夜不再撞网络；
      ③ config 的字典值要按类型收 —— 旧实现只放行 str/None，固定键字典
         （auto_fetch）的数字布尔会被静默吃回默认值。
    """
    import datetime as dt
    import autofetch as af

    # 冬令（EST）：美股收盘定型 = 北京 05:00。基准时刻 2026-12-10（周四）
    now = dt.datetime(2026, 12, 10, 9, 35)          # 刚过默认 09:30
    assert af.needs_fetch(now, dt.datetime(2026, 12, 9, 22, 0))[0] is True, \
        "收盘定型前拉的（昨天 22:00）却算已更新"
    assert af.needs_fetch(now, dt.datetime(2026, 12, 10, 9, 20))[0] is False, \
        "定型后已拉过还要再拉"
    assert af.needs_fetch(dt.datetime(2026, 12, 10, 8, 0), None)[0] is False, \
        "没到点就动手"
    assert af.needs_fetch(now, None)[0] is True, "从没拉过却不拉"
    # 北京午夜的美股盘中K没定型：拉过也不算已更新——但到点前（09:30 前）不动网络
    assert af.needs_fetch(dt.datetime(2026, 12, 11, 1, 0),
                          dt.datetime(2026, 12, 10, 9, 35))[0] is False, \
        "午夜盘中不该撞网络（未到点）"
    assert af.is_fresh_at(dt.datetime(2026, 12, 10, 9, 35),
                          dt.datetime(2026, 12, 11, 1, 0)) is True, \
        "收盘后拉过就算已更新——整夜不许反复重拉"
    assert af.is_fresh_at(dt.datetime(2026, 12, 9, 22, 0),
                          dt.datetime(2026, 12, 10, 9, 35)) is False, \
        "收盘定型前拉的不许算已更新"
    assert af.is_fresh_at(dt.datetime(2026, 12, 10, 4, 50),
                          dt.datetime(2026, 12, 10, 9, 35)) is False, \
        "定型点（北京 05:00）之前拉的不许算已更新"
    assert af.is_fresh_at(None, now) is False
    # 夏令（EDT）：美股收盘定型 = 北京 04:00 —— DST 推算钉住
    assert af.is_fresh_at(dt.datetime(2027, 7, 15, 4, 5),
                          dt.datetime(2027, 7, 15, 8, 30)) is True
    assert af.is_fresh_at(dt.datetime(2027, 7, 15, 3, 50),
                          dt.datetime(2027, 7, 15, 8, 30)) is False
    # A股 15:00 / 港股 16:00 收盘
    assert af.is_fresh_at(dt.datetime(2026, 12, 10, 15, 5),
                          dt.datetime(2026, 12, 10, 16, 0), market="cn") is True
    assert af.is_fresh_at(dt.datetime(2026, 12, 10, 15, 5),
                          dt.datetime(2026, 12, 10, 16, 0), market="hk") is False
    # 失败退避：刚试过就别再撞网络，过了 retry_min 再来
    assert af.needs_fetch(now, None,
                          last_try=dt.datetime(2026, 12, 10, 9, 33),
                          retry_min=5)[0] is False, "刚失败 1 分钟又去撞网络"
    assert af.needs_fetch(now, None,
                          last_try=dt.datetime(2026, 12, 10, 9, 20),
                          retry_min=5)[0] is True, "退避超时了还不重试"
    # 到点时刻的容错：手改 config 改坏了也不许炸、不许变成「永不拉」
    assert af.parse_hhmm("09:30") == (9, 30)
    assert af.parse_hhmm("8:30") == (8, 30)
    assert af.parse_hhmm("8：30") == (8, 30)        # 全角冒号
    assert af.parse_hhmm("乱写") == (9, 30)
    assert af.parse_hhmm("25:99") == (9, 30)
    # 旧默认 08:30 的 config 一律迁到 09:30（落在美东交易时段内，拉不到定型K）
    for raw in ("08:30", "8:30", "08：30"):
        c = cfgmod._coerce("auto_fetch", {"at": raw})
        assert c["at"] == "09:30", f"auto_fetch.at={raw!r} 没迁到 09:30：{c}"
    assert cfgmod._coerce("auto_fetch", {"at": "10:00"})["at"] == "10:00", \
        "非旧默认的 at 不许动"

    # 配置规整：字典值按类型收，不能静默吃回默认值
    c = cfgmod._coerce("auto_fetch", {"enabled": False, "at": "09:15", "retry_min": 7})
    assert c == {"enabled": False, "at": "09:15", "retry_min": 7}, f"auto_fetch 被规整坏了：{c}"

    # 代码规整（多市场，2026-12-01 对齐安卓版）
    assert cfgmod.norm_code("goog") == "usGOOG.OQ"
    assert cfgmod.norm_code("usGOOG.OQ") == "usGOOG.OQ"
    assert cfgmod.norm_code("SPCX.N") == "usSPCX.N"
    assert cfgmod.norm_code("hk01810") == "hk01810"
    assert cfgmod.norm_code("01810") == "hk01810"
    assert cfgmod.norm_code("600519") == "sh600519"
    assert cfgmod.norm_code("688981") == "sh688981"
    assert cfgmod.norm_code("000001") == "sz000001"
    assert cfgmod.market_of("sh688981") == "沪A"
    assert cfgmod.market_of("hk01810") == "港股"
    for bad in ("", None, "bad!", "TOOLONGCODE"):
        assert not cfgmod.norm_code(bad), f"{bad!r} 不该是合法代码"

    # stocks 规整（多股票：合法的多市场代码全保留、去重、最多 10 只）
    disk = [{"code": "usGOOG.OQ", "name": "谷歌C",
             "param_alerts": {"日K": {"上轨": False}}},
            {"code": "GOOG"},                       # 归一后重复 -> 丢
            {"code": "hk01810", "name": "小米集团-W"},
            {"code": "sh688981", "name": "中芯国际"},
            {"code": "600519", "name": "贵州茅台"},
            "坏条目"]
    c = cfgmod._coerce("stocks", disk)
    codes = [x["code"] for x in c]
    assert codes == ["usGOOG.OQ", "hk01810", "sh688981", "sh600519"], \
        f"多市场股票应全部保留且去重：{codes}"
    a = c[0]
    assert a["name"] == "谷歌C" and a["param_alerts"]["日K"]["上轨"] is False, \
        f"stocks 槽被规整坏了：{a}"
    assert a["param_alerts"]["周K"]["上轨"] is True, "缺省勾选应默认开"
    # 上限 10 只
    many = [{"code": f"usSYN{i}"} for i in range(15)]
    assert len(cfgmod._coerce("stocks", many)) == cfgmod.MAX_STOCKS
    # 全坏的列表 -> 回退默认
    c = cfgmod._coerce("stocks", ["x", {}, None, "bad!"])
    assert [x["code"] for x in c] == [x["code"] for x in cfgmod.DEFAULTS["stocks"]], \
        f"全坏列表没回退默认：{[x['code'] for x in c]}"
    # 顶层旧键（weights/holdings/manual_codes）已不存在，_coerce 应 KeyError 而不是崩掉
    try:
        cfgmod._coerce("holdings", {})
        raise AssertionError("轮证时代的 holdings 不该还在 DEFAULTS 里")
    except KeyError:
        pass
    # 旧实现只放行 str/None，下面这个会静默退回默认值 —— 专门钉住
    assert cfgmod._coerce("auto_fetch", {"enabled": False})["enabled"] is False
    print("  每日定点自动拉取判定（09:30）、配置规整：通过")


def config_migration_section():
    """参数改名迁移 + 全局/个股勾选的防丢回归（2026-11-25 对抗审查）。

    用临时 config 文件，绝不动真实 config.json。钉住四件事：
      ① 旧键（极限N均 等）→ 新键，勾选状态原样沿用；
      ② 同字典里旧键+新键并存 → **新键优先**（无论出现顺序）；
      ③ 旧版全局 param_alerts 只补给「没单独存过」的股票槽，
         个股定制绝不被全局覆盖（原实现无条件覆盖，是数据丢失点）；
      ④ load→save→load 往返稳定。
    """
    import copy
    import json
    import os

    NAMES = ["极限上轨", "上轨", "极限5明", "极限5均", "极限5后", "极限10明",
             "极限10均", "极限20明", "极限20均", "极限30明", "极限30均",
             "极限60明", "极限60均", "极限120明", "极限120均", "极限250明",
             "极限250均", "下轨", "极限下轨"]
    old_alerts = {p: {n: (i % 3 != 0) for i, n in enumerate(NAMES)}
                  for p in ("日K", "周K", "月K")}
    expect = {p: {cfgmod._rename_param_key(k): v for k, v in sub.items()}
              for p, sub in old_alerts.items()}

    tmp = cfgmod.PATH + ".selftest_tmp"
    orig = cfgmod.PATH

    def load_with(d):
        cfgmod.PATH = tmp
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        return cfgmod.load()

    try:
        # ① 纯旧键迁移
        c = load_with({"stocks": [
            {"code": "usGOOG.OQ", "param_alerts": old_alerts},
            {"code": "usSPCX.OQ", "param_alerts": old_alerts}]})
        assert all(c["stocks"][i]["param_alerts"] == expect for i in (0, 1)), \
            f"旧键迁移丢勾选：{c['stocks'][0]['param_alerts']['日K']}"

        # ② 混键新键优先（两个方向都钉住）
        for mixed in ({"极限5均": True, "5均": False},     # 旧键在前
                      {"5均": False, "极限5均": True}):    # 旧键在后
            c = load_with({"stocks": [{"code": "usGOOG.OQ",
                                       "param_alerts": {"日K": mixed}}]})
            assert c["stocks"][0]["param_alerts"]["日K"]["5均"] is False, \
                f"混键时旧键反覆盖新键（顺序 {list(mixed)}）"

        # ③ 全局只补空槽，不覆盖个股定制
        glob_f = {p: {n: False for n in NAMES} for p in ("日K", "周K", "月K")}
        per_t = {p: {cfgmod._rename_param_key(n): True for n in NAMES}
                 for p in ("日K", "周K", "月K")}
        c = load_with({"param_alerts": glob_f,
                       "stocks": [{"code": "usGOOG.OQ", "param_alerts": per_t},
                                  {"code": "usSPCX.OQ"}]})
        assert all(v is True for v in c["stocks"][0]["param_alerts"]["日K"].values()), \
            "全局 param_alerts 覆盖了个股定制勾选（数据丢失）"
        assert all(v is False for v in c["stocks"][1]["param_alerts"]["日K"].values()), \
            "无个股槽没被全局补上"

        # ④ load→save→load 往返稳定（只写临时文件，绝不碰真实 config.json）
        c1 = load_with({"stocks": [{"code": "usGOOG.OQ",
                                    "param_alerts": old_alerts}]})
        assert cfgmod.save(c1)
        assert cfgmod.load()["stocks"][0]["param_alerts"] == c1["stocks"][0]["param_alerts"], \
            "load→save→load 往返后勾选变了"
        real1 = copy.deepcopy(cfgmod.load())   # 真实配置只读快照
        cfgmod.PATH = tmp                     # 往返写盘也只写临时文件
        assert cfgmod.save(real1)
        assert cfgmod.load() == real1, "配置往返后状态漂移"
    finally:
        cfgmod.PATH = orig
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
    print("  参数改名迁移 + 勾选防丢（旧键/混键/全局/往返）：通过")


def main():
    cfg = cfgmod.load()
    print("只盯美股双股 · 链路自检（谷歌C + SpaceX，无轮证）")
    print(f"配置：{[(s['code'], s['name']) for s in cfg['stocks']]}  "
          f"刷新 {cfg.get('refresh_sec')}s  贴近 {cfg.get('alert_near_pct')}")
    quotes_section(cfg)
    params_section(cfg)
    us_session_section()
    autofetch_section()
    config_migration_section()
    print("\nALL SELFTESTS PASSED")


if __name__ == "__main__":
    main()
