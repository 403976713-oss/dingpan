package com.workbuddy.stockmon;

import java.util.*;

/**
 * 19 项参数 × (日K/周K/月K) 计算 —— 逐行照抄 Python params.py（同花顺口径）。
 *
 * 关键口径（别改）：
 *   N均 = (C0 + 前1..前(N-2)根收盘之和) / (N-1)
 *   N明 = (C0 + 前1..前(N-3)根收盘之和) / (N-2)
 *   5后 = (前2日 + 前1日) / 2
 *   上轨/下轨 = MA20 ± 2*STD(总体, 分母 n)
 *   极上轨/极下轨 = M19 ± 20*sqrt(Q/1334.75)   ← 样本口径桥接常数，别改成 1425
 *   做T利润 = 100*(5明 - C0)/C0
 *   round2 = ROUND(x*100)/100（远离零方向）
 *   正在走的那根周期K不参与计算（dropRunning）。
 */
public final class ParamCalc {
    public static final String[] PARAM_NAMES = {
            "极上轨", "上轨", "5明", "5均", "5后", "10明", "10均",
            "20明", "20均", "30明", "30均", "60明", "60均", "120明", "120均",
            "250明", "250均", "下轨", "极下轨"
    };
    public static final String[] PERIODS = {"日K", "周K", "月K"};
    public static final int NEED_BARS = 249;
    public static final double TOUCH_DENOM = 1334.75;

    /** 一个周期的计算结果 */
    public static class Result {
        public boolean ok;
        public int n, need = NEED_BARS, rawN, dropped;
        public String date;
        public Double close;
        public Map<String, Double> params = new LinkedHashMap<>();
        public List<String> missing = new ArrayList<>();
        public Double tProfit;
        public String period;
    }

    /** 三周期汇总快照 */
    public static class Snap {
        public boolean ok;
        public String today;          // 会话归属日 YYYY-MM-DD
        public String date;           // 参数基准根日期
        public Double close;
        public int bars;
        public Map<String, Result> periods = new LinkedHashMap<>();
        public String rawDate;
        public Double rawClose;
        public Double tProfit;
        public String src;            // cache / net
        public long stamp;
    }

    private ParamCalc() {}

    /** 同花顺 ROUND(x*100)/100：四舍五入到 2 位（远离零方向） */
    public static double round2(double x) {
        return Math.floor(Math.abs(x) * 100.0 + 0.5) / 100.0 * (x >= 0 ? 1.0 : -1.0);
    }

    private static double mean(List<Double> v) {
        double s = 0;
        for (double x : v) s += x;
        return s / v.size();
    }

    /** 总体标准差（分母 n）——只给上轨/下轨用 */
    private static double pstd(List<Double> v) {
        double m = mean(v), s = 0;
        for (double x : v) s += (x - m) * (x - m);
        return Math.sqrt(s / v.size());
    }

    private static List<Double> closes(List<Bar> bars) {
        List<Double> out = new ArrayList<>();
        if (bars == null) return out;
        for (Bar b : bars) if (b != null && b.close != null) out.add(b.close);
        return out;
    }

    private static String asDate(String v) {
        if (v == null) return null;
        String s = v.length() >= 10 ? v.substring(0, 10) : v;
        // YYYY-MM-DD 形式才认；否则 null（宁可留着那根，也不要瞎剔）
        if (s.matches("\\d{4}-\\d{2}-\\d{2}")) return s;
        return null;
    }

    /** 起始日为 d 的那根周期K 是否把 today 包在里面（= 还在跑） */
    static boolean covers(String d, String period, String today) {
        String dt = asDate(d), td = asDate(today);
        if (dt == null || td == null) return false;
        if ("周K".equals(period)) {
            return dt.compareTo(td) <= 0 && td.compareTo(addDays(dt, 6)) <= 0;
        }
        if ("月K".equals(period)) {
            return dt.substring(0, 7).equals(td.substring(0, 7));
        }
        return dt.equals(td);
    }

    /** 给 YYYY-MM-DD 加 n 天（UTC 日历，避免本地时区干扰） */
    public static String addDays(String ymd, int n) {
        Calendar c = Calendar.getInstance(TimeZone.getTimeZone("UTC"));
        String[] p = ymd.substring(0, 10).split("-");
        c.clear();
        c.set(Integer.parseInt(p[0]), Integer.parseInt(p[1]) - 1, Integer.parseInt(p[2]));
        c.add(Calendar.DAY_OF_MONTH, n);
        return String.format(Locale.US, "%04d-%02d-%02d",
                c.get(Calendar.YEAR), c.get(Calendar.MONTH) + 1, c.get(Calendar.DAY_OF_MONTH));
    }

    /**
     * 去掉最后一根“还在跑”的周期K。
     * @param anchor 会话归属日（由 UsSession.anchorDate() 给出）；null 时用北京时间
     * @param dayOpen 日K会话当前是否在跑（决定日K剔不剔）
     */
    public static List<Bar> dropRunning(List<Bar> series, String period, String anchor, boolean dayOpen) {
        List<Bar> seq = new ArrayList<>(series == null ? Collections.emptyList() : series);
        if (seq.isEmpty()) return seq;
        String a = asDate(anchor);
        if (a == null) return seq;
        int i = seq.size();
        if ("日K".equals(period) && !dayOpen) return seq; // 会话已收：最后一根已定型
        while (i > 0) {
            String bd = asDate(seq.get(i - 1).date);
            boolean hit = bd != null && (
                    "日K".equals(period) ? bd.equals(a) : covers(bd, period, a));
            if (!hit) break;
            i--;
        }
        return new ArrayList<>(seq.subList(0, i));
    }

    /** 从日K序列算单个周期的全部参数（bars 已按日期升序、已剔运行中K） */
    public static Result compute(List<Bar> bars, String period) {
        Result res = new Result();
        res.period = period;
        List<Double> cs = closes(bars);
        int n = cs.size();
        res.n = n;
        for (String nm : PARAM_NAMES) res.params.put(nm, null);
        res.date = bars != null && !bars.isEmpty() ? bars.get(bars.size() - 1).date : null;
        if (n < 3) {
            res.missing.addAll(Arrays.asList(PARAM_NAMES));
            return res;
        }
        final double c0 = cs.get(n - 1);
        res.close = round2(c0);

        // REF(C0,k)：往前第 k 根收盘
        java.util.function.IntFunction<Double> ref = k -> cs.get(n - 1 - k);
        // past(k)：前 1..前 k 根收盘之和
        java.util.function.IntFunction<Double> past = k -> {
            double s = 0;
            for (int i = 1; i <= k; i++) s += ref.apply(i);
            return s;
        };

        // 上轨 / 下轨：MA20 ± 2*STD(总体, 20)
        if (n >= 20) {
            List<Double> win = new ArrayList<>(cs.subList(n - 20, n));
            double m20 = mean(win), s20 = pstd(win);
            res.params.put("上轨", round2(m20 + 2 * s20));
            res.params.put("下轨", round2(m20 - 2 * s20));
        }

        // N均价 / N明均价
        int[] NS = {5, 10, 20, 30, 60, 120, 250};
        for (int N : NS) {
            if (n >= N - 1) res.params.put(N + "均", round2((c0 + past.apply(N - 2)) / (N - 1)));
            if (n >= N - 2) res.params.put(N + "明", round2((c0 + past.apply(N - 3)) / (N - 2)));
        }

        // 5后：(前2日 + 前1日)/2
        if (n >= 3) res.params.put("5后", round2((ref.apply(2) + ref.apply(1)) / 2.0));

        // 极上轨 / 极下轨：布林碰线价（样本口径，TOUCH_DENOM=1334.75）
        if (n >= 20) {
            double s19 = past.apply(19);
            double m19 = s19 / 19.0;
            double q = 0;
            for (int i = 1; i <= 19; i++) {
                double v = ref.apply(i);
                q += v * v;
            }
            q -= s19 * s19 / 19.0;
            double d = 20.0 * Math.sqrt(Math.max(q, 0.0) / TOUCH_DENOM);
            res.params.put("极上轨", round2(m19 + d));
            res.params.put("极下轨", round2(m19 - d));
        }

        // 做T利润（偏离率）
        Double lim5 = res.params.get("5明");
        if (lim5 != null && c0 != 0) res.tProfit = round2(100 * (lim5 - c0) / c0);

        for (String nm : PARAM_NAMES) if (res.params.get(nm) == null) res.missing.add(nm);
        res.ok = res.missing.isEmpty();
        return res;
    }

    /** 日K → 周K/月K 聚合（标准 OHLC：开=首开、高=最高、低=最低、收=末收、量=求和） */
    public static List<Bar> resample(List<Bar> bars, String period) {
        List<Bar> src = bars == null ? Collections.emptyList() : bars;
        if ("日K".equals(period)) return new ArrayList<>(src);
        final boolean week = "周K".equals(period);
        Map<String, Bar> buckets = new LinkedHashMap<>();
        for (Bar b : src) {
            String k = week ? weekKey(b.date) : monthKey(b.date);
            if (k == null || k.isEmpty()) continue;
            Bar g = buckets.get(k);
            if (g == null) {
                g = new Bar(k, b.open, b.close, b.high, b.low, b.volume == null ? 0.0 : b.volume);
                buckets.put(k, g);
            } else {
                if (b.high != null && (g.high == null || b.high > g.high)) g.high = b.high;
                if (b.low != null && (g.low == null || b.low < g.low)) g.low = b.low;
                if (b.volume != null) g.volume = (g.volume == null ? 0.0 : g.volume) + b.volume;
                if (b.close != null) g.close = b.close;
            }
        }
        return new ArrayList<>(buckets.values());
    }

    /** YYYY-MM-DD → 该周周一的日期 */
    static String weekKey(String d) {
        String s = asDate(d);
        if (s == null) return null;
        String[] p = s.split("-");
        Calendar c = Calendar.getInstance(TimeZone.getTimeZone("UTC"));
        c.clear();
        c.set(Integer.parseInt(p[0]), Integer.parseInt(p[1]) - 1, Integer.parseInt(p[2]));
        int wd = c.get(Calendar.DAY_OF_WEEK);          // 1=周日
        int back = (wd == Calendar.SUNDAY) ? 6 : (wd - Calendar.MONDAY);
        c.add(Calendar.DAY_OF_MONTH, -back);
        return String.format(Locale.US, "%04d-%02d-%02d",
                c.get(Calendar.YEAR), c.get(Calendar.MONTH) + 1, c.get(Calendar.DAY_OF_MONTH));
    }

    static String monthKey(String d) {
        String s = asDate(d);
        return s == null ? null : s.substring(0, 7) + "-01";
    }

    /** 三周期一次全算（参数表实际走的入口） */
    public static Snap computeAll(List<Bar> bars, String today, boolean dayOpen) {
        Snap snap = new Snap();
        snap.today = asDate(today);
        if (snap.today == null) snap.today = addDays(nowBeijingYmd(), 0);
        snap.bars = bars == null ? 0 : bars.size();
        for (String p : PERIODS) {
            List<Bar> series = resample(bars, p);
            int rawN = series.size();
            List<Bar> trimmed = dropRunning(series, p, snap.today, dayOpen);
            Result r = compute(trimmed, p);
            r.rawN = rawN;
            r.dropped = rawN - trimmed.size();
            snap.periods.put(p, r);
        }
        Result day = snap.periods.get("日K");
        snap.ok = day.n >= 20 && snap.periods.get("周K").n >= 20 && snap.periods.get("月K").n >= 20;
        snap.date = day.date;
        snap.close = day.close;
        snap.tProfit = day.tProfit;
        if (bars != null && !bars.isEmpty()) {
            Bar last = bars.get(bars.size() - 1);
            snap.rawDate = last.date;
            snap.rawClose = last.close;
        }
        return snap;
    }

    /** 北京时间的今天 YYYY-MM-DD */
    public static String nowBeijingYmd() {
        Calendar c = Calendar.getInstance(TimeZone.getTimeZone("GMT+8"));
        return String.format(Locale.US, "%04d-%02d-%02d",
                c.get(Calendar.YEAR), c.get(Calendar.MONTH) + 1, c.get(Calendar.DAY_OF_MONTH));
    }

    /** 现在北京时刻 HH:mm */
    public static String nowBeijingHm() {
        Calendar c = Calendar.getInstance(TimeZone.getTimeZone("GMT+8"));
        return String.format(Locale.US, "%02d:%02d", c.get(Calendar.HOUR_OF_DAY), c.get(Calendar.MINUTE));
    }

    /** 从快照取某格数值 */
    public static Double pickValue(Snap snap, String period, String name) {
        if (snap == null) return null;
        Result r = snap.periods.get(period);
        return r == null ? null : r.params.get(name);
    }

    /** 最近的压力位（高于现价）/ 支撑位（≤现价），按全参数表挑 */
    public static class Level {
        public double value;
        public String period, param;
        public Level(double v, String p, String n) { value = v; period = p; param = n; }
    }

    /** 返回 [上方最近, 下方最近]；price 为 null 时都 null */
    public static Level[] nearestLevels(Snap snap, Double price) {
        if (price == null || snap == null) return new Level[]{null, null};
        Level above = null, below = null;
        for (String p : PERIODS) {
            Result r = snap.periods.get(p);
            if (r == null) continue;
            for (Map.Entry<String, Double> e : r.params.entrySet()) {
                Double v = e.getValue();
                if (v == null || v <= 0) continue;
                if (v > price) {
                    if (above == null || v < above.value) above = new Level(v, p, e.getKey());
                } else {
                    if (below == null || v > below.value) below = new Level(v, p, e.getKey());
                }
            }
        }
        return new Level[]{above, below};
    }
}
