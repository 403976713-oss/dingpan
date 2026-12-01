# -*- coding: utf-8 -*-
"""每日定点自动拉取的判定（纯逻辑：不碰网络、不碰界面，selftest 直接测）。

用户需求（2026-10-20）：「每天 8 点 30，如果没有更新数据，应用自动去拉取数据」。

第一性原理 —— 这类数据只有一个要害属性：**时效**。判据不能是「今天拉过没有」，
要问「**换日定型点之后拉过没有**」（2026-11-26 按纳斯达克 23/5 制改口径）：

  · 23/5 制（2026-12-06 上线）：日K在美东 20:00 收盘换日时定型 = 北京
    08:00–09:00（随夏令时浮动）。换日后拉一次，缓存就有全部定型K。
  · 旧口径「今天到点之后拉过」在 23/5 下会被骗：一个北京日横跨两个美东
    交易日，北京午夜后拉到的是**没定型**的盘中K，却算「今天更新过」，
    换日后的定型K反而一整天不重拉。

所以规则三条：
  · 到点（默认 09:30，必须晚于换日窗 08:00–09:00）之前不动网络；
  · 换日定型点之后拉过 → 「已更新」；没拉过 → 拉一次；
  · 拉失败过 → 隔几分钟再试（retry_min），不许每一帧撞一次网络。
"""

CHECKPOINT_DEFAULT = "09:30"      # 每天几点拉（北京；须晚于换日窗 08:00–09:00）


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


def is_fresh_at(last_pull, now=None):
    """最后一次拉取算不算「已更新」：必须晚于**最近一次换日定型点**
    （美东 20:00 收盘换日；上线前 16:00，见 us_session.last_bar_close）。

    last_pull=None（从没拉过 / 找不到拉取时刻）→ 不新鲜。
    """
    if not last_pull:
        return False
    import us_session
    return last_pull >= us_session.last_bar_close(now)


def needs_fetch(now, last_pull=None, hhmm=CHECKPOINT_DEFAULT,
                last_try=None, retry_min=5.0):
    """现在要不要自动拉取。返回 (要不要拉, 原因)。

    原因 ∈ {"未到点", "已更新", "退避", "未更新"} —— 测试和日志都看这个。
    """
    if now < checkpoint_dt(now, hhmm):
        return False, "未到点"
    if is_fresh_at(last_pull, now):
        return False, "已更新"
    try:
        back = float(retry_min or 0) * 60.0
    except (TypeError, ValueError):
        back = 300.0
    if last_try and (now - last_try).total_seconds() < back:
        return False, "退避"
    return True, "未更新"
