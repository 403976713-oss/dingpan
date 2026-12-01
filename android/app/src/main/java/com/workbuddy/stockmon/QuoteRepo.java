package com.workbuddy.stockmon;

import java.util.*;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * 美股实时行情：新浪 → 东财 → 腾讯 三源接力（照抄 quotes.py）。
 * 都不需要 API Key；前一个源取不到的代码才交给下一个。
 */
final class QuoteRepo {
    private static final String SINA_QT = "https://hq.sinajs.cn/list=";
    private static final String EM_ULIST = "https://push2.eastmoney.com/api/qt/ulist.np/get?ut=fa5fd1943c7b386f172d6893dbfba10b&secids="
            + "&fields=f1,f2,f3,f4,f5,f6,f12,f13,f14,f15,f16,f17,f18,f124";
    private static final String TX_QT = "https://qt.gtimg.cn/q=";

    private QuoteRepo() {}

    /**
     * 代码归一化：保留市场前缀与后缀，返回数据源符号。
     * 支持 usGOOG.OQ / hk01810 / sh600519 / sz000001，以及裸输入。
     * 返回 {market, symbol}：market ∈ us/hk/sh/sz。
     */
    private static String[] parse(String code) {
        String s = code == null ? "" : code.trim();
        String lower = s.toLowerCase(Locale.US);
        if (lower.startsWith("us")) {
            String t = s.substring(2).split("\\.")[0].trim().toUpperCase(Locale.US);
            if (t.matches("[A-Za-z0-9]{1,8}")) return new String[]{"us", t};
        } else if (lower.startsWith("hk")) {
            String t = s.substring(2).split("\\.")[0].trim();
            if (t.matches("\\d{4,6}")) return new String[]{"hk", t};
        } else if (lower.startsWith("sh")) {
            String t = s.substring(2).split("\\.")[0].trim();
            if (t.matches("\\d{6}")) return new String[]{"sh", t};
        } else if (lower.startsWith("sz")) {
            String t = s.substring(2).split("\\.")[0].trim();
            if (t.matches("\\d{6}")) return new String[]{"sz", t};
        } else {
            // 裸输入：纯字母按美股、5位数字按港股、6位数字按沪深
            if (s.matches("[A-Za-z]{1,8}")) return new String[]{"us", s.toUpperCase(Locale.US)};
            if (s.matches("\\d{5}")) return new String[]{"hk", s};
            if (s.matches("6\\d{5}")) return new String[]{"sh", s};
            if (s.matches("[0189]\\d{5}")) return new String[]{"sz", s};
        }
        return new String[]{"", ""};
    }

    /** 兼容旧调用：返回裸符号（不含市场前缀） */
    static String ticker(String code) { return parse(code)[1]; }

    /** 新浪符号：美股 gb_xxx；沪深 sh/sz+代码；港股 rt_hk+代码（实时源，腾讯港股延迟约15分钟） */
    static String sinaSym(String code) {
        String[] p = parse(code);
        if ("us".equals(p[0])) return "gb_" + p[1].toLowerCase(Locale.US);
        if ("hk".equals(p[0])) return "rt_hk" + p[1];
        if ("sh".equals(p[0]) || "sz".equals(p[0])) return p[0] + p[1];
        return "";
    }

    /** 腾讯符号：usXXXX / hkXXXXX / sh600519 / sz000001（去掉美股后缀） */
    static String txSym(String code) {
        String[] p = parse(code);
        if (p[0].isEmpty()) return "";
        return p[0] + p[1];
    }

    /** 东财 secid：美股105/106、港股116、沪1、深0 */
    static String emSecid(String code) {
        String[] p = parse(code);
        if (p[0].isEmpty()) return "";
        if ("us".equals(p[0])) {
            return (code != null && code.toUpperCase(Locale.US).endsWith(".N") ? "106." : "105.") + p[1];
        }
        if ("hk".equals(p[0])) return "116." + p[1];
        if ("sh".equals(p[0])) return "1." + p[1];
        if ("sz".equals(p[0])) return "0." + p[1];
        return "";
    }

    /** 新浪：GBK，需 Referer。三类符号字段布局不同，分别解析；价格为 0 时视为无效交给下一源 */
    static Map<String, Quote> fetchSina(List<String> codes, int timeoutMs) {
        Map<String, Quote> out = new HashMap<>();
        Map<String, String> want = new LinkedHashMap<>();
        for (String c : codes) { String sym = sinaSym(c); if (!sym.isEmpty()) want.put(sym, c); }
        if (want.isEmpty()) return out;
        Map<String, String> headers = new HashMap<>();
        headers.put("Referer", "https://finance.sina.com.cn");
        try {
            String text = HttpUtil.getText(SINA_QT + String.join(",", want.keySet()), "GBK", headers, timeoutMs);
            for (String line : text.split("\\r?\\n")) {
                int hq = line.indexOf("hq_str_"), eq = line.indexOf('=');
                if (hq < 0 || eq < 0) continue;
                String key = line.substring(hq + 7, eq).trim();
                String code = want.get(key);
                if (code == null) continue;
                int q1 = line.indexOf("=\"", eq), q2 = line.lastIndexOf('"');
                if (q1 < 0 || q2 <= q1) continue;
                String[] f = line.substring(q1 + 2, q2).split(",");
                if (f.length < 8) continue;
                String name, op, hi, lo;
                Double price, prev, amount = null, volume = null;
                if (key.startsWith("rt_hk")) {
                    // 港股实时: 0英名 1中文名 2开 3昨收 4高 5低 6现价 11成交额 12成交量(股)
                    if (f.length < 7) continue;
                    name = f[1].isEmpty() ? f[0] : f[1];
                    price = HttpUtil.finite(f[6]);
                    prev = HttpUtil.finite(f[3]);
                    op = f[2]; hi = f[4]; lo = f[5];
                    amount = f.length > 11 ? HttpUtil.finite(f[11]) : null;
                    volume = f.length > 12 ? HttpUtil.finite(f[12]) : null;
                } else if (key.startsWith("gb_")) {
                    // 美股: 0名 1现价 2涨跌% 3时间 4涨跌额 5开 6高 7低 26昨收（无可靠成交额/量）
                    name = f[0];
                    price = HttpUtil.finite(f[1]);
                    prev = f.length > 26 ? HttpUtil.finite(f[26]) : null;
                    op = f[5]; hi = f[6]; lo = f[7];
                } else {
                    // 沪深: 0名 1开 2昨收 3现价 4高 5低 8成交量(股) 9成交额(元)
                    name = f[0];
                    price = HttpUtil.finite(f[3]);
                    prev = HttpUtil.finite(f[2]);
                    op = f[1]; hi = f[4]; lo = f[5];
                    amount = f.length > 9 ? HttpUtil.finite(f[9]) : null;
                    volume = f.length > 8 ? HttpUtil.finite(f[8]) : null;
                }
                if (price == null || price <= 0) continue; // 盘前价为 0，交给东财/腾讯
                out.put(code, new Quote(name, price, prev, HttpUtil.finite(op),
                        HttpUtil.finite(hi), HttpUtil.finite(lo), "sina", amount, volume));
            }
        } catch (Exception ignored) {}
        return out;
    }

    /** 东财：JSON，价格按 f1 缩放 */
    static Map<String, Quote> fetchEm(List<String> codes, int timeoutMs) {
        Map<String, Quote> out = new HashMap<>();
        Map<String, String> want = new LinkedHashMap<>();
        for (String c : codes) { String sym = emSecid(c); if (!sym.isEmpty()) want.put(sym, c); }
        if (want.isEmpty()) return out;
        try {
            String url = EM_ULIST.replace("secids=", "secids=" + String.join(",", want.keySet()));
            String text = HttpUtil.getText(url, "UTF-8", null, timeoutMs);
            JSONObject env = new JSONObject(text);
            JSONArray diff = env.optJSONObject("data").optJSONArray("diff");
            if (diff == null) return out;
            for (int i = 0; i < diff.length(); i++) {
                JSONObject d = diff.getJSONObject(i);
                String key = d.opt("f13") + "." + d.opt("f12");
                String code = want.get(key);
                if (code == null) continue;
                Object decObj = d.opt("f1");
                int dec = 3;
                try { if (decObj != null) dec = Integer.parseInt(String.valueOf(decObj)); } catch (Exception ignored) {}
                double k = Math.pow(10, dec);
                Double price = scale(d.opt("f2"), k);
                if (price == null) continue;
                Double prev = scale(d.opt("f18"), k);
                // f5 成交量、f6 成交额；沪深 f5 单位为手需 ×100，港股已是股，美股不取
                String secid = String.valueOf(key);
                Double amount = HttpUtil.finite(d.opt("f6") == null ? null : String.valueOf(d.opt("f6")));
                Double volRaw = HttpUtil.finite(d.opt("f5") == null ? null : String.valueOf(d.opt("f5")));
                Double volume = null;
                if (volRaw != null) {
                    if (secid.startsWith("1.") || secid.startsWith("0.")) volume = volRaw * 100.0;
                    else if (secid.startsWith("116.")) volume = volRaw;
                }
                out.put(code, new Quote(String.valueOf(d.opt("f14")), price, prev,
                        scale(d.opt("f17"), k), scale(d.opt("f15"), k), scale(d.opt("f16"), k),
                        "em", amount, volume));
            }
        } catch (Exception ignored) {}
        return out;
    }

    private static Double scale(Object v, double k) {
        Double d = HttpUtil.finite(v == null ? null : String.valueOf(v));
        return d == null ? null : d / k;
    }

    /** 腾讯：GBK，~ 分隔。字段 1名 3现价 4昨收 5开 33高 34低 */
    static Map<String, Quote> fetchTencent(List<String> codes, int timeoutMs) {
        Map<String, Quote> out = new HashMap<>();
        Map<String, String> want = new LinkedHashMap<>();
        for (String c : codes) { String sym = txSym(c); if (!sym.isEmpty()) want.put(sym, c); }
        if (want.isEmpty()) return out;
        try {
            String text = HttpUtil.getText(TX_QT + String.join(",", want.keySet()), "GBK", null, timeoutMs);
            for (String line : text.split("\\r?\\n")) {
                int v = line.indexOf("v_"), q1 = line.indexOf("=\""), q2 = line.lastIndexOf('"');
                if (v < 0 || q1 < 0 || q2 <= q1) continue;
                String key = line.substring(v + 2, q1).trim();
                String code = want.get(key);
                if (code == null) continue;
                String[] f = line.substring(q1 + 2, q2).split("~");
                if (f.length < 35) continue;
                Double price = HttpUtil.finite(f[3]);
                if (price == null) continue;
                // 成交额/成交量：沪深在复合字段36「现价/手数/成交额元」；港股字段37成交额、36成交量(股)；美股不取
                Double amount = null, volume = null;
                String[] mk = parse(code);
                if ("sh".equals(mk[0]) || "sz".equals(mk[0])) {
                    if (f.length > 36) {
                        String[] combo = f[36].split("/");
                        if (combo.length >= 3) {
                            Double hands = HttpUtil.finite(combo[1]);
                            amount = HttpUtil.finite(combo[2]);
                            if (hands != null) volume = hands * 100.0;
                        }
                    }
                } else if ("hk".equals(mk[0])) {
                    if (f.length > 37) {
                        amount = HttpUtil.finite(f[37]);
                        volume = HttpUtil.finite(f[36]);
                    }
                }
                out.put(code, new Quote(f[1], price, HttpUtil.finite(f[4]), HttpUtil.finite(f[5]),
                        HttpUtil.finite(f[33]), HttpUtil.finite(f[34]), "tx", amount, volume));
            }
        } catch (Exception ignored) {}
        return out;
    }

    /** 接力入口：已取到价的代码不再进下一个源 */
    static Map<String, Quote> fetchQuotes(List<String> codes, int timeoutMs) {
        Map<String, Quote> out = new LinkedHashMap<>();
        List<String> todo = new ArrayList<>();
        for (String c : codes) if (!emSecid(c).isEmpty()) todo.add(c);
        Map<String, Quote> sina = fetchSina(todo, timeoutMs);
        for (Map.Entry<String, Quote> e : sina.entrySet()) out.put(e.getKey(), e.getValue());
        todo.removeAll(out.keySet());
        if (!todo.isEmpty()) {
            Map<String, Quote> em = fetchEm(todo, timeoutMs);
            for (Map.Entry<String, Quote> e : em.entrySet()) out.put(e.getKey(), e.getValue());
            todo.removeAll(out.keySet());
        }
        if (!todo.isEmpty()) {
            Map<String, Quote> tx = fetchTencent(todo, timeoutMs);
            for (Map.Entry<String, Quote> e : tx.entrySet()) out.put(e.getKey(), e.getValue());
        }
        return out;
    }
}
