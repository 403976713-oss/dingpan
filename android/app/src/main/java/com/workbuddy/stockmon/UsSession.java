package com.workbuddy.stockmon;

import java.util.*;

/**
 * 纳斯达克 23/5 交易时段时钟 —— 照抄 us_session.py。
 *
 * 规则（美东）：
 *   23/5（2026-12-06 起）：交易周 周日21:00 → 周五20:00；20:00–21:00 清算换日，
 *     21:00–午夜成交计入次日。交易日 D 会话窗 = [D-1 21:00, D 20:00)。
 *   上线前旧制：会话窗 = [D 4:00, D 16:00)，16:00 收盘竞价定型。
 *   夏令时：3月第二个周日 07:00 UTC ~ 11月第一个周日 06:00 UTC。
 * 全程序用北京本地时间；内部换算成美东。判不出宁可回退旧口径。
 */
public final class UsSession {
    private static final int LAUNCH_Y = 2026, LAUNCH_M = 12, LAUNCH_D = 6;

    private UsSession() {}

    /** 某月第 n 个星期 weekday（Calendar: 1=周日…7=周六） */
    private static Calendar nthWeekday(int year, int month, int weekday, int n) {
        Calendar c = Calendar.getInstance(TimeZone.getTimeZone("UTC"));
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

    /** 北京时刻 → UTC Calendar */
    private static Calendar bjToUtc(Calendar bj) {
        Calendar utc = (Calendar) bj.clone();
        utc.setTimeZone(TimeZone.getTimeZone("UTC"));
        utc.add(Calendar.HOUR_OF_DAY, -8);
        return utc;
    }

    /** UTC → 美东 naive Calendar（墙钟） */
    private static Calendar utcToEt(Calendar utc) {
        Calendar et = (Calendar) utc.clone();
        et.setTimeZone(TimeZone.getTimeZone("UTC"));
        et.add(Calendar.HOUR_OF_DAY, dstOn(utc) ? -4 : -5);
        return et;
    }

    /** 此刻美东 naive 日历 */
    private static Calendar etNow() {
        Calendar bj = Calendar.getInstance(TimeZone.getTimeZone("GMT+8"));
        return utcToEt(bjToUtc(bj));
    }

    private static String ymd(Calendar c) {
        return String.format(Locale.US, "%04d-%02d-%02d",
                c.get(Calendar.YEAR), c.get(Calendar.MONTH) + 1, c.get(Calendar.DAY_OF_MONTH));
    }

    private static boolean isBiz(Calendar d) {
        int w = d.get(Calendar.DAY_OF_WEEK);
        return w != Calendar.SATURDAY && w != Calendar.SUNDAY;
    }

    private static boolean launched(Calendar etDate) {
        int y = etDate.get(Calendar.YEAR), m = etDate.get(Calendar.MONTH) + 1, d = etDate.get(Calendar.DAY_OF_MONTH);
        return y > LAUNCH_Y || (y == LAUNCH_Y && (m > LAUNCH_M || (m == LAUNCH_M && d >= LAUNCH_D)));
    }

    /** 交易日 d（美东 naive）的会话窗 [start, end)，返回两个 YYYY-MM-DD HH:mm 字符串 */
    private static String[] window(Calendar d) {
        Calendar cal = (Calendar) d.clone();
        cal.setTimeZone(TimeZone.getTimeZone("UTC"));
        if (launched(d)) {
            Calendar s = (Calendar) cal.clone();
            s.add(Calendar.DAY_OF_MONTH, -1);
            s.set(Calendar.HOUR_OF_DAY, 21); s.set(Calendar.MINUTE, 0);
            Calendar e = (Calendar) cal.clone();
            e.set(Calendar.HOUR_OF_DAY, 20); e.set(Calendar.MINUTE, 0);
            return new String[]{fmtDt(s), fmtDt(e)};
        }
        Calendar s = (Calendar) cal.clone();
        s.set(Calendar.HOUR_OF_DAY, 4); s.set(Calendar.MINUTE, 0);
        Calendar e = (Calendar) cal.clone();
        e.set(Calendar.HOUR_OF_DAY, 16); e.set(Calendar.MINUTE, 0);
        return new String[]{fmtDt(s), fmtDt(e)};
    }

    private static String fmtDt(Calendar c) {
        return String.format(Locale.US, "%04d-%02d-%02d %02d:%02d",
                c.get(Calendar.YEAR), c.get(Calendar.MONTH) + 1, c.get(Calendar.DAY_OF_MONTH),
                c.get(Calendar.HOUR_OF_DAY), c.get(Calendar.MINUTE));
    }

    private static Calendar parseEtDate(String ymd) {
        String[] p = ymd.split("-");
        Calendar c = Calendar.getInstance(TimeZone.getTimeZone("UTC"));
        c.clear();
        c.set(Integer.parseInt(p[0]), Integer.parseInt(p[1]) - 1, Integer.parseInt(p[2]));
        return c;
    }

    /** 正在进行的会话归属哪个交易日（美东 YYYY-MM-DD）；无会话跑返回 null */
    public static String sessionDate() {
        Calendar net = etNow();
        String netStr = fmtDt(net);
        for (int k = -1; k <= 2; k++) {
            Calendar d = (Calendar) net.clone();
            d.add(Calendar.DAY_OF_MONTH, k);
            if (!isBiz(d)) continue;
            String[] w = window(d);
            if (netStr.compareTo(w[0]) >= 0 && netStr.compareTo(w[1]) < 0) return ymd(d);
        }
        return null;
    }

    /** 下一场会话归属的交易日（含正在进行的） */
    public static String nextSessionDate() {
        String cur = sessionDate();
        if (cur != null) return cur;
        Calendar net = etNow();
        String netStr = fmtDt(net);
        for (int k = 0; k < 7; k++) {
            Calendar d = (Calendar) net.clone();
            d.add(Calendar.DAY_OF_MONTH, k);
            if (!isBiz(d)) continue;
            String[] w = window(d);
            if (netStr.compareTo(w[0]) < 0) return ymd(d);
        }
        return null;
    }

    /** “还在跑/即将跑”的交易日 = 剔运行中K 的锚点 */
    public static String anchorDate() {
        String s = sessionDate();
        return s != null ? s : nextSessionDate();
    }

    public static boolean isOpen() {
        return sessionDate() != null;
    }

    /** 最近一次日K定型时刻（北京 YYYY-MM-DD HH:mm） */
    public static String lastBarClose() {
        Calendar net = etNow();
        for (int k = 0; k < 5; k++) {
            Calendar d = (Calendar) net.clone();
            d.add(Calendar.DAY_OF_MONTH, -k);
            if (!isBiz(d)) continue;
            String[] w = window(d);
            String netStr = fmtDt(net);
            if (w[1].compareTo(netStr) <= 0) {
                // 美东墙钟 → 北京：先按 UTC 看墙钟，再加 8h（offset 由该刻 DST 决定）
                String[] ep = w[1].split("[ \\-:]");
                Calendar etWall = Calendar.getInstance(TimeZone.getTimeZone("UTC"));
                etWall.clear();
                etWall.set(Integer.parseInt(ep[0]), Integer.parseInt(ep[1]) - 1, Integer.parseInt(ep[2]),
                        Integer.parseInt(ep[3]), Integer.parseInt(ep[4]), 0);
                // etWall 此刻是“美东墙钟当成 UTC”。换算：UTC = ET墙钟 + (4 or 5)h
                boolean dst = dstOn(etWall);
                Calendar utc = (Calendar) etWall.clone();
                utc.add(Calendar.HOUR_OF_DAY, dst ? 4 : 5);
                Calendar bj = (Calendar) utc.clone();
                bj.add(Calendar.HOUR_OF_DAY, 8);
                return fmtDt(bj);
            }
        }
        // 退化：24 小时前
        Calendar bj = Calendar.getInstance(TimeZone.getTimeZone("GMT+8"));
        bj.add(Calendar.DAY_OF_MONTH, -1);
        return fmtDt(bj);
    }
}
