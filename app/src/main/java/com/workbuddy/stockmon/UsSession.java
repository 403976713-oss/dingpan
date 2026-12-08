package com.workbuddy.stockmon;

import java.util.*;

/**
 * 三市场交易时段时钟（2026-12-04 用户定调：美股回归传统常规时段）。
 *
 * 只认盘中 —— 盘前 / 盘后 / 夜盘没有日K，不参与参数计算。三地盘中时段：
 *   A股  sh/sz/bj 或 6 位数字  北京 09:30–15:00（交易日 = 北京日历日）
 *   港股  hk     北京 09:30–12:00 / 13:00–16:00（午休无新K，isOpen=false，
 *                但 sessionDate/anchorDate 仍留在当天）
 *   美股  us     美东 09:30–16:00（交易日 = 美东日历日）
 *                   → 北京：夏令 21:30–次日 04:00、冬令 22:30–次日 05:00
 * 夏令时：3月第2个周日 07:00 UTC ~ 11月第1个周日 06:00 UTC（手工推算）。
 *
 * 识别不了的代码按港股兜底（与隔壁 market_session.py 一致）。
 * 日K定型点 = 各自收盘：A股 15:00、港股 16:00（北京）；美股 16:00 美东。
 * 缓存/自动拉取新鲜度：A股/港股按北京自然日；美股按收盘定型点。
 * 2026-11-26 曾按纳斯达克 23/5 新制改过口径，现按用户要求撤销：新制多出的
 * 是夜盘/盘前/盘后，日K仍只反映常规盘中，不能用它定型。
 *
 * 全程序用北京时间字符串；美股内部换算成美东墙钟，判不出宁可回退。
 * 与桌面端 us_session.py 逐口径对齐。
 */
public final class UsSession {
    private static final TimeZone UTC = TimeZone.getTimeZone("UTC");
    private static final TimeZone BJ = TimeZone.getTimeZone("GMT+8");

    /** 各市场盘中收盘 时/分（start 固定 9:30） */
    private static final int[][] CLOSE_HM = {
            {16, 0},   // 0 us: 美东 16:00
            {15, 0},   // 1 cn: 北京 15:00
            {16, 0}    // 2 hk: 北京 16:00
    };

    private UsSession() {}

    /** 股票代码 → 市场序号 0=us 1=cn 2=hk（识别不了按港股兜底） */
    public static int marketIdx(String code) {
        String s = code == null ? "" : code.trim();
        String c = s.toLowerCase(Locale.US);
        if (c.startsWith("us")) return 0;
        if (c.startsWith("hk")) return 2;
        if (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj")) return 1;
        if (s.matches("\\d+")) return s.length() == 6 ? 1 : 2;
        return 2;
    }

    /** 某月第 n 个星期 weekday（Calendar: 1=周日…7=周六） */
    private static Calendar nthWeekday(int year, int month, int weekday, int n) {
        Calendar c = Calendar.getInstance(UTC);
        c.clear();
        c.set(year, month - 1, 1);
        int cur = c.get(Calendar.DAY_OF_WEEK);
        int add = (weekday - cur + 7) % 7;
        c.add(Calendar.DAY_OF_MONTH, add + (n - 1) * 7);
        return c;
    }

    /** 夏令时是否生效（按 UTC 判断）：3月第2个周日07:00 ~ 11月第1个周日06:00 */
    private static boolean dstOn(Calendar utc) {
        int y = utc.get(Calendar.YEAR);
        Calendar start = nthWeekday(y, 3, Calendar.SUNDAY, 2);
        start.set(Calendar.HOUR_OF_DAY, 7);
        Calendar end = nthWeekday(y, 11, Calendar.SUNDAY, 1);
        end.set(Calendar.HOUR_OF_DAY, 6);
        return !utc.before(start) && utc.before(end);
    }

    /** UTC → 美东墙钟 naive Calendar（用 UTC 时区承载墙钟值） */
    private static Calendar utcToEt(Calendar utc) {
        Calendar et = (Calendar) utc.clone();
        et.setTimeZone(UTC);
        et.add(Calendar.HOUR_OF_DAY, dstOn(utc) ? -4 : -5);
        return et;
    }

    /** 此刻美东墙钟，与桌面端 _to_et 一致 */
    private static Calendar etNow() {
        return utcToEt(Calendar.getInstance(UTC));
    }

    /** 该市场墙钟的当前 naive Calendar：美股用美东，其余用北京 */
    private static Calendar wallNow(int idx) {
        if (idx == 0) return etNow();
        return Calendar.getInstance(BJ);
    }

    private static String ymd(Calendar c) {
        return String.format(Locale.US, "%04d-%02d-%02d",
                c.get(Calendar.YEAR), c.get(Calendar.MONTH) + 1, c.get(Calendar.DAY_OF_MONTH));
    }

    private static String fmtDt(Calendar c) {
        return String.format(Locale.US, "%04d-%02d-%02d %02d:%02d",
                c.get(Calendar.YEAR), c.get(Calendar.MONTH) + 1, c.get(Calendar.DAY_OF_MONTH),
                c.get(Calendar.HOUR_OF_DAY), c.get(Calendar.MINUTE));
    }

    private static boolean isBiz(Calendar d) {
        int w = d.get(Calendar.DAY_OF_WEEK);
        return w != Calendar.SATURDAY && w != Calendar.SUNDAY;
    }

    /** 交易日 d（该市场墙钟）的盘中窗 [start, end)，返回两个墙钟字符串 */
    private static String[] window(Calendar d, int idx) {
        Calendar cal = (Calendar) d.clone();
        cal.setTimeZone(UTC);                    // 用 UTC 承载墙钟值，避免本地时区干扰
        Calendar s = (Calendar) cal.clone();
        s.set(Calendar.HOUR_OF_DAY, 9); s.set(Calendar.MINUTE, 30);
        Calendar e = (Calendar) cal.clone();
        e.set(Calendar.HOUR_OF_DAY, CLOSE_HM[idx][0]);
        e.set(Calendar.MINUTE, CLOSE_HM[idx][1]);
        return new String[]{fmtDt(s), fmtDt(e)};
    }

    /** 正在进行的交易日的该市场墙钟日期；无盘中会话返回 null */
    public static String sessionDate(int idx) {
        Calendar wall = wallNow(idx);
        if (!isBiz(wall)) return null;
        String[] w = window(wall, idx);
        String nowStr = fmtDt(wall);
        return (nowStr.compareTo(w[0]) >= 0 && nowStr.compareTo(w[1]) < 0)
                ? ymd(wall) : null;
    }

    /** 下一场尚未开始的交易日的该市场墙钟日期（含正在进行的） */
    public static String nextSessionDate(int idx) {
        String cur = sessionDate(idx);
        if (cur != null) return cur;
        Calendar wall = wallNow(idx);
        String nowStr = fmtDt(wall);
        for (int k = 0; k < 8; k++) {
            Calendar d = (Calendar) wall.clone();
            d.add(Calendar.DAY_OF_MONTH, k);
            if (!isBiz(d)) continue;
            String[] w = window(d, idx);
            if (nowStr.compareTo(w[0]) < 0) return ymd(d);
        }
        return null;
    }

    /** 「还在跑/即将跑」的交易日 = 剔运行中K 的锚点 */
    public static String anchorDate(int idx) {
        String s = sessionDate(idx);
        return s != null ? s : nextSessionDate(idx);
    }

    public static boolean isOpen(int idx) {
        if (sessionDate(idx) == null) return false;
        // 港股午休 12:00–13:00 没有新K，判为非盘中；但归属日仍留在当天
        if (idx == 2) {
            Calendar w = wallNow(2);
            int t = w.get(Calendar.HOUR_OF_DAY) * 60 + w.get(Calendar.MINUTE);
            if (t >= 12 * 60 && t < 13 * 60) return false;
        }
        return true;
    }

    /** 最近一次日K定型时刻（北京 "YYYY-MM-DD HH:mm"），缓存/拉取分界 */
    public static String lastBarClose(int idx) {
        Calendar wall = wallNow(idx);
        String nowStr = fmtDt(wall);
        for (int k = 0; k < 7; k++) {
            Calendar d = (Calendar) wall.clone();
            d.add(Calendar.DAY_OF_MONTH, -k);
            if (!isBiz(d)) continue;
            String[] w = window(d, idx);
            if (w[1].compareTo(nowStr) <= 0) {
                if (idx == 0) return wallToBj(w[1]);   // 美东墙钟 → 北京
                return w[1];                            // A股/港股本来就是北京墙钟
            }
        }
        // 退化：24 小时前
        Calendar bj = Calendar.getInstance(BJ);
        bj.add(Calendar.DAY_OF_MONTH, -1);
        return fmtDt(bj);
    }

    /** 美东墙钟字符串 → 北京字符串（offset 由该刻 DST 决定，往返自洽） */
    private static String wallToBj(String etWallStr) {
        String[] ep = etWallStr.split("[ \\-:]");
        Calendar etWall = Calendar.getInstance(UTC);
        etWall.clear();
        etWall.set(Integer.parseInt(ep[0]), Integer.parseInt(ep[1]) - 1, Integer.parseInt(ep[2]),
                Integer.parseInt(ep[3]), Integer.parseInt(ep[4]), 0);
        boolean dst = dstOn(etWall);
        Calendar utc = (Calendar) etWall.clone();
        utc.add(Calendar.HOUR_OF_DAY, dst ? 4 : 5);
        Calendar bj = (Calendar) utc.clone();
        bj.add(Calendar.HOUR_OF_DAY, 8);
        return fmtDt(bj);
    }

    /** 北京时间自然日 YYYY-MM-DD（A股/港股缓存按自然日判新鲜） */
    public static String bjDate() {
        return ymd(Calendar.getInstance(BJ));
    }

    // ---------- 无参兼容入口（默认美股）：保留给未改的调用点 ----------
    public static String sessionDate() { return sessionDate(0); }
    public static String nextSessionDate() { return nextSessionDate(0); }
    public static String anchorDate() { return anchorDate(0); }
    public static boolean isOpen() { return isOpen(0); }
    public static String lastBarClose() { return lastBarClose(0); }
}
