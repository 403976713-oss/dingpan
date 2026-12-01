package com.workbuddy.stockmon;

import java.io.*;
import java.util.*;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * 配置存储（config.json，原子写盘）。股票可增删：
 *   stocks: [{code, name, param_alerts:{周期:{参数:bool}}}]
 *   refresh_sec, alert_near_pct, alert_hold, auto_fetch
 */
final class ConfigStore {
    /** 股票列表硬上限：只保留前面有效的 10 只，避免多余配置导致界面/数据异常 */
    static final int MAX_STOCKS = 10;

    static class Stock {
        String code, name;
        Map<String, Map<String, Boolean>> alerts = new LinkedHashMap<>();
    }

    private final File path;
    private JSONObject cfg;

    ConfigStore(File dir) {
        if (!dir.exists()) dir.mkdirs();
        path = new File(dir, "config.json");
        cfg = load();
    }

    private JSONObject defaults() {
        JSONObject d = new JSONObject();
        JSONArray stocks = new JSONArray();
        put(stocks, stockJson("usGOOG.OQ", "谷歌C", null));
        put(stocks, stockJson("usSPCX.OQ", "SpaceX", null));
        put(d, "stocks", stocks);
        put(d, "refresh_sec", 5);
        put(d, "alert_near_pct", 0.002);
        put(d, "alert_hold", 5);
        JSONObject af = new JSONObject();
        put(af, "enabled", true);
        put(af, "at", "09:30");
        put(af, "retry_min", 5);
        put(d, "auto_fetch", af);
        return d;
    }

    private JSONObject stockJson(String code, String name, Map<String, Map<String, Boolean>> alerts) {
        JSONObject o = new JSONObject();
        put(o, "code", code);
        put(o, "name", name);
        JSONObject pa = new JSONObject();
        for (String p : ParamCalc.PERIODS) {
            JSONObject po = new JSONObject();
            Map<String, Boolean> pm = alerts == null ? null : alerts.get(p);
            for (String nm : ParamCalc.PARAM_NAMES) {
                boolean on = pm == null || !pm.containsKey(nm) || Boolean.TRUE.equals(pm.get(nm));
                put(po, nm, on);
            }
            put(pa, p, po);
        }
        put(o, "param_alerts", pa);
        return o;
    }

    /** Android org.json 的 put 声明抛 JSONException，这里统一吞掉（我们的值都合法）。 */
    private static void put(JSONObject o, String k, Object v) {
        try { o.put(k, v); } catch (Exception ignored) {}
    }
    private static void put(JSONArray a, Object v) {
        try { a.put(v); } catch (Exception ignored) {}
    }

    private JSONObject read() {
        if (!path.exists() || path.length() > 8L * 1024 * 1024) return null;
        try (Reader r = new InputStreamReader(new FileInputStream(path), "UTF-8")) {
            StringBuilder sb = new StringBuilder();
            char[] buf = new char[4096];
            int n;
            while ((n = r.read(buf)) != -1) sb.append(buf, 0, n);
            JSONObject o = new JSONObject(sb.toString());
            if (!o.has("stocks") || o.optJSONArray("stocks") == null) return null;
            return o;
        } catch (Exception e) {
            return null;
        }
    }

    private JSONObject load() {
        JSONObject o = read();
        return o != null ? o : defaults();
    }

    /** 每次读配置都从磁盘重载（config.json 很小），保证设置页/服务/界面看到同一份最新数据 */
    private synchronized void reloadIfChanged() {
        JSONObject o = read();
        if (o != null) cfg = o;
    }

    /** 原子写盘：临时文件 + rename */
    void save() {
        try {
            File tmp = new File(path.getParentFile(), "config.json.tmp");
            try (Writer w = new OutputStreamWriter(new FileOutputStream(tmp), "UTF-8")) {
                w.write(cfg.toString());
            }
            path.delete();
            tmp.renameTo(path);
        } catch (Exception ignored) {}
    }

    List<Stock> stocks() {
        reloadIfChanged();
        List<Stock> out = new ArrayList<>();
        JSONArray arr = cfg.optJSONArray("stocks");
        if (arr == null) return out;
        for (int i = 0; i < arr.length(); i++) {
            if (out.size() >= MAX_STOCKS) break; // 最多取前 10 个有效条目
            JSONObject o = arr.optJSONObject(i);
            if (o == null) continue;
            String code = o.optString("code", "");
            if (code == null || code.trim().isEmpty()) continue; // 跳过无效条目
            Stock s = new Stock();
            s.code = code;
            s.name = o.optString("name", s.code);
            JSONObject pa = o.optJSONObject("param_alerts");
            for (String p : ParamCalc.PERIODS) {
                Map<String, Boolean> pm = new LinkedHashMap<>();
                JSONObject po = pa == null ? null : pa.optJSONObject(p);
                for (String nm : ParamCalc.PARAM_NAMES) {
                    boolean on = po == null || !po.has(nm) || po.optBoolean(nm, true);
                    pm.put(nm, on);
                }
                s.alerts.put(p, pm);
            }
            out.add(s);
        }
        return out;
    }

    void setStocks(List<Stock> list) {
        reloadIfChanged();
        JSONArray arr = new JSONArray();
        for (Stock s : list) {
            if (arr.length() >= MAX_STOCKS) break;
            put(arr, stockJson(s.code, s.name, s.alerts));
        }
        put(cfg, "stocks", arr);
        save();
    }

    boolean alertOn(String code, String period, String name, boolean dft) {
        reloadIfChanged();
        for (Stock s : stocks()) {
            if (s.code.equals(code)) {
                Map<String, Boolean> pm = s.alerts.get(period);
                return pm == null || !pm.containsKey(name) || Boolean.TRUE.equals(pm.get(name));
            }
        }
        return dft;
    }

    void setAlert(String code, String period, String name, boolean on) {
        reloadIfChanged();
        JSONArray arr = cfg.optJSONArray("stocks");
        if (arr == null) return;
        for (int i = 0; i < arr.length(); i++) {
            JSONObject o = arr.optJSONObject(i);
            if (o == null || !code.equals(o.optString("code"))) continue;
            JSONObject pa = o.optJSONObject("param_alerts");
            if (pa == null) { pa = new JSONObject(); put(o, "param_alerts", pa); }
            JSONObject po = pa.optJSONObject(period);
            if (po == null) { po = new JSONObject(); put(pa, period, po); }
            put(po, name, on);
            save();
            return;
        }
    }

    int refreshSec() { return cfg.optInt("refresh_sec", 5); }
    double nearPct() {
        double v = cfg.optDouble("alert_near_pct", 0.002);
        return (v >= 0 && v <= 0.20 && v == v) ? v : 0.002;
    }
    int holdSec() {
        int v = cfg.optInt("alert_hold", 5);
        return (v >= 0 && v <= 10) ? v : 5;
    }
    void setAlertParams(double pct, int hold) {
        if (pct < 0) pct = 0;
        if (pct > 0.20) pct = 0.20;
        if (hold < 0) hold = 0;
        if (hold > 10) hold = 10;
        put(cfg, "alert_near_pct", pct);
        put(cfg, "alert_hold", hold);
        save();
    }

    boolean autoFetchEnabled() {
        JSONObject af = cfg.optJSONObject("auto_fetch");
        return af == null || af.optBoolean("enabled", true);
    }
    String autoFetchAt() {
        JSONObject af = cfg.optJSONObject("auto_fetch");
        return af == null ? "09:30" : af.optString("at", "09:30");
    }
}
