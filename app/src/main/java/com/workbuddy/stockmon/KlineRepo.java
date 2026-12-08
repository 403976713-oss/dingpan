package com.workbuddy.stockmon;

import java.io.*;
import java.util.*;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * 日K（腾讯前复权）取数 + 翻页 + 本地缓存（照抄 kline.py）。
 * 一页 800 根，往前翻最多 16 页；缓存新鲜度与隔壁 market_session 对齐：
 * A股/港股按北京时间自然日，美股按收盘定型点。
 *
 * 2026-12-08 修复：港股必须走 hkfqkline（通用 fqkline 只回不复权，250均线 9.81 而非 9.43）。
 * 2026-12-08 二次修复：通用 fqkline 对 A股/美股已返回 501，A股改用 newfqkline（腾讯新域名，
 * qfqday 真前复权且支持翻页）；美股腾讯只回首尾2根，改用东财 fqt=1 一次取全。
 * 与桌面端 kline.py 口径对齐。
 */
final class KlineRepo {
    /** A股前复权：通用 fqkline 已 501，newfqkline 才回 qfqday 且支持翻页 */
    private static final String BASE = "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get";
    /** 港股专用前复权接口：走通用 fqkline 腾讯对港股只回不复权数据 */
    private static final String BASE_HK = "https://web.ifzq.gtimg.cn/appstock/app/hkfqkline/get";
    /** 缓存版本后缀：切换接口后必须让旧的不复权缓存失效 */
    private static final String HK_CACHE_VER = "_v3";
    private static final String CACHE_VER = "_v3";
    private static final int PAGE = 800, MAX_BARS = 7500, MAX_PAGES = 16;
    private static final String EMPTY_ERR = "空节点";

    private final File dataDir;

    KlineRepo(File dataDir) {
        this.dataDir = dataDir;
        if (!dataDir.exists()) dataDir.mkdirs();
    }

    private static boolean isHk(String tcode) {
        return tcode != null && tcode.toLowerCase(Locale.US).startsWith("hk");
    }

    private File cacheFile(String tcode) {
        String safe = tcode == null ? "unknown" : tcode.replaceAll("[^0-9a-zA-Z]", "").toLowerCase(Locale.US);
        if (safe.isEmpty()) safe = "unknown";
        String ver = isHk(tcode) ? HK_CACHE_VER : CACHE_VER;
        return new File(dataDir, "kline_" + safe + ver + ".json");
    }

    /** 取一页日K：qfqday 优先。港股 hkfqkline、A股 newfqkline、美股东财 fqt=1。返回 ok/bars/err */
    private static Object[] fetchPage(String tcode, String end, int count, int timeoutMs) {
        boolean us = tcode != null && tcode.toLowerCase(Locale.US).startsWith("us");
        if (us) {
            Object[] r = fetchPageEm(tcode, end, 12000, timeoutMs);
            if (Boolean.TRUE.equals(r[0])) return r;
        }
        String base = isHk(tcode) ? BASE_HK : BASE;
        String url = base + "?param=" + tcode + ",day,," + (end == null ? "" : end) + "," + count + ",qfq";
        try {
            String text = HttpUtil.getText(url, "UTF-8", null, timeoutMs);
            JSONObject env = new JSONObject(text);
            Object code = env.opt("code");
            if (code != null && !"0".equals(String.valueOf(code))) {
                return new Object[]{false, new ArrayList<Bar>(), "接口返回 " + code};
            }
            JSONObject data = env.optJSONObject("data");
            JSONObject node = data == null ? null : data.optJSONObject(tcode);
            if (node == null) return new Object[]{false, new ArrayList<Bar>(), "没有该代码的日K"};
            JSONArray rows = node.optJSONArray("qfqday");
            if (rows == null || rows.length() == 0) rows = node.optJSONArray("day");
            if (rows == null || rows.length() == 0) return new Object[]{false, new ArrayList<Bar>(), EMPTY_ERR};
            List<Bar> bars = new ArrayList<>();
            for (int i = 0; i < rows.length(); i++) {
                JSONArray row = rows.optJSONArray(i);
                if (row == null || row.length() < 3) continue;
                String date = String.valueOf(row.opt(0));
                Double close = HttpUtil.finite(String.valueOf(row.opt(2)));
                if (close == null || date.length() < 10) continue;
                Double open = row.length() > 1 ? HttpUtil.finite(String.valueOf(row.opt(1))) : null;
                Double high = row.length() > 3 ? HttpUtil.finite(String.valueOf(row.opt(3))) : null;
                Double low = row.length() > 4 ? HttpUtil.finite(String.valueOf(row.opt(4))) : null;
                Double vol = row.length() > 5 ? HttpUtil.finite(String.valueOf(row.opt(5))) : 0.0;
                bars.add(new Bar(date, open, close, high, low, vol));
            }
            if (bars.isEmpty()) return new Object[]{false, new ArrayList<Bar>(), "日K解析失败"};
            return new Object[]{true, bars, ""};
        } catch (Exception e) {
            return new Object[]{false, new ArrayList<Bar>(), "网络请求失败：" + e.getMessage()};
        }
    }

    /** 东财 code → secid：沪1./深0./港股116./港股指数124./美股105. */
    private static String emSecid(String tcode) {
        if (tcode == null) return "";
        String s = tcode.trim();
        String l = s.toLowerCase(Locale.US);
        if (l.startsWith("hk")) {
            String body = s.substring(2).trim();
            return body.matches("\\d{5}") ? "116." + body : "124." + body.toUpperCase(Locale.US);
        }
        if (l.startsWith("us")) {
            String sym = s.substring(2).trim().toUpperCase(Locale.US).replaceAll("\\.[A-Z]+$", "");
            return "105." + sym;
        }
        if (l.startsWith("sh")) return "1." + s.substring(2).trim();
        if (l.startsWith("sz")) return "0." + s.substring(2).trim();
        return "";
    }

    /** 东财兜底源：fqt=1 真前复权，独立于腾讯，避免单一源故障导致空白。 */
    private static Object[] fetchPageEm(String tcode, String end, int count, int timeoutMs) {
        String secid = emSecid(tcode);
        if (secid.isEmpty()) return new Object[]{false, new ArrayList<Bar>(), "不支持的代码"};
        String endYmd = (end == null || end.isEmpty()) ? "20500101" : end.replace("-", "");
        String url = "https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=" + secid
                + "&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56"
                + "&klt=101&fqt=1&end=" + endYmd + "&lmt=" + count;
        String text = null;
        Exception lastErr = null;
        // 东财连续请求会偶发断连，重试 3 次
        for (int attempt = 0; attempt < 3 && text == null; attempt++) {
            try {
                text = HttpUtil.getText(url, "UTF-8", null, timeoutMs);
            } catch (Exception e) {
                lastErr = e;
                try { Thread.sleep(600); } catch (InterruptedException ie) { Thread.currentThread().interrupt(); break; }
            }
        }
        if (text == null) return new Object[]{false, new ArrayList<Bar>(),
                "东财请求失败：" + (lastErr == null ? "" : lastErr.getMessage())};
        try {
            JSONObject env = new JSONObject(text);
            JSONObject data = env.optJSONObject("data");
            if (data == null) return new Object[]{false, new ArrayList<Bar>(), "东财无数据"};
            JSONArray klines = data.optJSONArray("klines");
            if (klines == null || klines.length() == 0) return new Object[]{false, new ArrayList<Bar>(), EMPTY_ERR};
            List<Bar> bars = new ArrayList<>();
            for (int i = 0; i < klines.length(); i++) {
                String[] f = String.valueOf(klines.opt(i)).split(",");
                if (f.length < 5) continue;
                String date = f[0].trim();
                Double close = HttpUtil.finite(f[2]);
                if (close == null || date.length() < 10) continue;
                Double vol = f.length > 5 ? HttpUtil.finite(f[5]) : 0.0;
                bars.add(new Bar(date, HttpUtil.finite(f[1]), close,
                        HttpUtil.finite(f[3]), HttpUtil.finite(f[4]), vol == null ? 0.0 : vol));
            }
            if (bars.isEmpty()) return new Object[]{false, new ArrayList<Bar>(), "东财解析失败"};
            return new Object[]{true, bars, ""};
        } catch (Exception e) {
            return new Object[]{false, new ArrayList<Bar>(), "东财请求失败：" + e.getMessage()};
        }
    }

    /** 整段回溯：按“止日”往前翻页，直到凑够 MAX_BARS 或到上市前 */
    private static Object[] backfill(String tcode, int timeoutMs) {
        Map<String, Bar> got = new LinkedHashMap<>();
        String end = null;
        String err = "";
        int pages = 0;
        while (got.size() < MAX_BARS && pages < MAX_PAGES) {
            Object[] r = fetchPage(tcode, end, PAGE, timeoutMs);
            pages++;
            if (!Boolean.TRUE.equals(r[0])) { err = (String) r[2]; break; }
            @SuppressWarnings("unchecked") List<Bar> bars = (List<Bar>) r[1];
            int fresh = 0;
            for (Bar b : bars) if (!got.containsKey(b.date)) { got.put(b.date, b); fresh++; }
            if (fresh == 0) break;
            if (bars.size() < PAGE) break;
            // 美股东财一次取全（最多 12000 根），无需再按止日翻页
            if (tcode != null && tcode.toLowerCase(Locale.US).startsWith("us")) break;
            String minDate = null;
            for (Bar b : bars) if (minDate == null || b.date.compareTo(minDate) < 0) minDate = b.date;
            end = ParamCalc.addDays(minDate, -1);
            try { Thread.sleep(120); } catch (InterruptedException ie) { Thread.currentThread().interrupt(); break; }
        }
        List<Bar> sorted = new ArrayList<>(got.values());
        Collections.sort(sorted, (a, b) -> a.date.compareTo(b.date));
        if (sorted.isEmpty()) return new Object[]{false, new ArrayList<Bar>(), err.isEmpty() ? EMPTY_ERR : err};
        if (sorted.size() > MAX_BARS) sorted = new ArrayList<>(sorted.subList(sorted.size() - MAX_BARS, sorted.size()));
        return new Object[]{true, sorted, ""};
    }

    /** 读缓存：{updated, bars}；坏了当没有 */
    private JSONObject loadCache(String tcode) {
        File f = cacheFile(tcode);
        if (!f.exists() || f.length() > 64L * 1024 * 1024) return null;
        try (Reader r = new InputStreamReader(new FileInputStream(f), "UTF-8")) {
            StringBuilder sb = new StringBuilder();
            char[] buf = new char[8192];
            int n;
            while ((n = r.read(buf)) != -1) sb.append(buf, 0, n);
            JSONObject d = new JSONObject(sb.toString());
            JSONArray arr = d.optJSONArray("bars");
            if (arr == null || arr.length() == 0) return null;
            return d;
        } catch (Exception e) {
            return null;
        }
    }

    private static void put(org.json.JSONObject o, String k, Object v) {
        try { o.put(k, v); } catch (Exception ignored) {}
    }
    private static void put(org.json.JSONArray a, Object v) {
        try { a.put(v); } catch (Exception ignored) {}
    }
    /** JSON 数组 → bars（坏行丢弃） */
    private static List<Bar> parseBars(JSONArray arr) {
        List<Bar> out = new ArrayList<>();
        for (int i = 0; i < arr.length(); i++) {
            JSONObject o = arr.optJSONObject(i);
            if (o == null) continue;
            String date = o.optString("date", "");
            Double close = HttpUtil.finite(o.opt("close") == null ? null : String.valueOf(o.opt("close")));
            if (close == null || date.length() < 10) continue;
            out.add(new Bar(date,
                    HttpUtil.finite(o.opt("open") == null ? null : String.valueOf(o.opt("open"))),
                    close,
                    HttpUtil.finite(o.opt("high") == null ? null : String.valueOf(o.opt("high"))),
                    HttpUtil.finite(o.opt("low") == null ? null : String.valueOf(o.opt("low"))),
                    HttpUtil.finite(o.opt("volume") == null ? null : String.valueOf(o.opt("volume")))));
        }
        return out;
    }

    private boolean saveCache(String tcode, List<Bar> bars) {
        try {
            JSONArray arr = new JSONArray();
            for (Bar b : bars) {
                JSONObject o = new JSONObject();
                put(o, "date", b.date);
                putNum(o, "open", b.open); putNum(o, "close", b.close);
                putNum(o, "high", b.high); putNum(o, "low", b.low); putNum(o, "volume", b.volume);
                put(arr, o);
            }
            JSONObject env = new JSONObject();
            put(env, "updated", new java.text.SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US)
                    .format(new Date()));
            put(env, "bars", arr);
            File tmp = new File(dataDir, cacheFile(tcode).getName() + ".tmp");
            try (Writer w = new OutputStreamWriter(new FileOutputStream(tmp), "UTF-8")) {
                w.write(env.toString());
            }
            return tmp.renameTo(cacheFile(tcode));
        } catch (Exception e) {
            return false;
        }
    }

    private static void putNum(JSONObject o, String k, Double v) {
        if (v != null && v == v && Math.abs(v) < 1e15) {
            try { o.put(k, v); } catch (Exception ignored) {}
        }
    }

    /** 缓存拉取时刻 */
    public String pullTime(String tcode) {
        JSONObject c = loadCache(tcode);
        return c == null ? null : c.optString("updated", "");
    }

    /** 缓存是否新鲜：A股/港股按自然日；美股按最近一次收盘定型点 */
    private boolean cacheFresh(JSONObject c, int mkt) {
        String up = c.optString("updated", "");
        if (mkt == 1 || mkt == 2) {
            return up.length() >= 10 && up.substring(0, 10).equals(UsSession.bjDate());
        }
        if (up.length() < 19) return false;
        return up.compareTo(UsSession.lastBarClose(mkt)) >= 0;
    }

    /** 日K统一入口。返回 {ok, bars, err, src} */
    public Object[] daily(String tcode, boolean force, int timeoutMs) {
        int mkt = UsSession.marketIdx(tcode);
        if (!force) {
            JSONObject c = loadCache(tcode);
            if (c != null && cacheFresh(c, mkt)) {
                return new Object[]{true, parseBars(c.optJSONArray("bars")), "", "cache"};
            }
        }
        Object[] r = backfill(tcode, timeoutMs);
        if (Boolean.TRUE.equals(r[0])) {
            @SuppressWarnings("unchecked") List<Bar> bars = (List<Bar>) r[1];
            saveCache(tcode, bars);
            return new Object[]{true, bars, "", "net"};
        }
        JSONObject c = loadCache(tcode);
        if (c != null) {
            String up = c.optString("updated", "");
            return new Object[]{true, parseBars(c.optJSONArray("bars")),
                    r[2] + "（改用 " + (up.length() >= 10 ? up.substring(0, 10) : up) + " 的缓存）", "cache"};
        }
        return new Object[]{false, new ArrayList<Bar>(), r[2], "net"};
    }
}
