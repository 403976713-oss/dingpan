# -*- coding: utf-8 -*-
"""每日定点自动拉取的判定（纯逻辑：不碰网络、不碰界面，selftest 直接测）。

用户需求（2026-10-20）：「每天 8 点 30，如果没有更新数据，应用自动去拉取数据」。

第一性原理 —— 这类数据只有一个要害属性：**时效**。判据不能是「今天拉过没有」，
要问「**收盘定型点之后拉过没有**」（2026-12-04 改三市场常规盘中口径）：

  · 日K在各市场收盘时定型（A股北京 15:00、港股 16:00、美股美东 16:00
    = 北京夏令 04:00 / 冬令 05:00，见 us_session.last_bar_close）。
  · 旧口径「今天到点之后拉过」在美股会被骗：一个北京日横跨两个美东交易日，
    北京午夜后拉到的是**没定型**的盘中K，却算「今天更新过」，定型后的
    收盘K反而一整天不重拉。

所以规则三条：
  · 到点（默认 09:30，北京）之前不动网络；
  · 定型点之后拉过 → 「已更新」；没拉过 → 拉一次；
  · 拉失败过 → 隔几分钟再试（retry_min），不许每一帧撞一次网络。
"""

CHECKPOINT_DEFAULT = "09:30"      # 每天几点拉（北京；各市场收盘定型都早于此时刻）


def parse_hhmm(s, default=None):
    """"08:30" / "8:30" / "8：30"（全角冒号也认）→ (8, 30)。认不出往下兜底。

    收到坏配置不能炸（config 是用户手改的），也不能让坏值把自动拉取悄悄
    变成「永不拉」—— 认不出就用 default，再不行用 CHECKPOINT_DEFAULT。
    """
    for cand in (s, default, CHECKPOINT_DEFAULT):
        if not cand:
            continue
        try:
            parts = str(cand).strip().replace("：", ":").split(":")
            h, m = int(parts[0]), (int(parts[1]) if len(parts) > 1 else 0)
            if 0 <= h <= 23 and 0 <= m <= 59:
                return h, m
        except (ValueError, TypeError, IndexError):
            continue
    return 8, 30


def checkpoint_dt(now, hhmm=CHECKPOINT_DEFAULT):
    """今天到点那一刻的 datetime（秒/微秒清零，比较才不会差出几秒）。"""
    h, m = parse_hhmm(hhmm)
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


def is_fresh_at(last_pull, now=None, market="us"):
    """最后一次拉取算不算「已更新」：必须晚于**最近一次收盘定型点**
    （各市场而异，见 us_session.last_bar_close）。

    last_pull=None（从没拉过 / 找不到拉取时刻）→ 不新鲜。
    market=us/hk/cn 决定用哪套收盘时刻。
    """
    if not last_pull:
        return False
    import us_session
    return last_pull >= us_session.last_bar_close(now, market)


def needs_fetch(now, last_pull=None, hhmm=CHECKPOINT_DEFAULT,
                last_try=None, retry_min=5.0, market="us"):
    """现在要不要自动拉取。返回 (要不要拉, 原因)。

    原因 ∈ {"未到点", "已更新", "退避", "未更新"} —— 测试和日志都看这个。
    """
    if now < checkpoint_dt(now, hhmm):
        return False, "未到点"
    if is_fresh_at(last_pull, now, market):
        return False, "已更新"
    try:
        back = float(retry_min or 0) * 60.0
    except (TypeError, ValueError):
        back = 300.0
    if last_try and (now - last_try).total_seconds() < back:
        return False, "退避"
    return True, "未更新"
