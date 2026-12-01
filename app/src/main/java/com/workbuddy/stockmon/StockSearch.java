package com.workbuddy.stockmon;

import java.util.*;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * 股票搜索：东财 suggest 接口，输入代码/名称/拼音返回候选正股。
 * 只保留 美股(105/106)、港股(116)、沪深A股(1/0)，过滤期货/基金/ETF/其他市场。
 */
final class StockSearch {
    private static final String URL = "https://searchapi.eastmoney.com/api/suggest/get"
            + "?input=%s&type=14&token=D43BF722C8E33BDC906FB84D85E326E8&count=20";

    /** 一条候选：code 为内部完整代码，可直接存 Stock.code */
    static class Item {
        String code;      // usGOOG.OQ / hk01810 / sh600519 / sz000001
        String name;      // 谷歌-C / 小米集团-W
        String market;    // 美股 / 港股 / 沪A / 深A
        String rawCode;   // GOOG / 01810 / 600519
    }

    private StockSearch() {}

    static List<Item> search(String keyword, int timeoutMs) {
        List<Item> out = new ArrayList<>();
        if (keyword == null || keyword.trim().isEmpty()) return out;
        try {
            String url = String.format(Locale.US, URL,
                    java.net.URLEncoder.encode(keyword.trim(), "UTF-8"));
            String text = HttpUtil.getText(url, "UTF-8", null, timeoutMs);
            JSONObject env = new JSONObject(text);
            JSONObject table = env.optJSONObject("QuotationCodeTable");
            JSONArray data = table == null ? null : table.optJSONArray("Data");
            if (data == null) return out;
            Set<String> seen = new HashSet<>();
            for (int i = 0; i < data.length(); i++) {
                JSONObject d = data.optJSONObject(i);
                if (d == null) continue;
                String quoteId = d.optString("QuoteID", "");
                String code = d.optString("Code", "").trim();
                String name = d.optString("Name", "").trim();
                String classify = d.optString("Classify", "");
                if (code.isEmpty() || name.isEmpty()) continue;

                String market = null, full = null;
                if ("UsStock".equals(classify) && (quoteId.startsWith("105.") || quoteId.startsWith("106."))) {
                    // 美股：105=纳斯达克(.OQ)，106=纽交所(.N)
                    market = "美股";
                    full = "us" + code.toUpperCase(Locale.US) + (quoteId.startsWith("106.") ? ".N" : ".OQ");
                } else if ("HK".equals(classify) && quoteId.startsWith("116.")) {
                    market = "港股";
                    full = "hk" + code;
                } else if (quoteId.startsWith("1.")
                        && ("AStock".equals(classify) || "23".equals(classify))) {
                    // 科创板 Classify=23，其余沪深 A 股为 AStock，二者都在沪市(1.)
                    market = "沪A";
                    full = "sh" + code;
                } else if ("AStock".equals(classify) && quoteId.startsWith("0.")) {
                    market = "深A";
                    full = "sz" + code;
                }
                if (market == null || full == null) continue;
                if (!seen.add(full)) continue;
                Item it = new Item();
                it.code = full;
                it.name = name;
                it.market = market;
                it.rawCode = code;
                out.add(it);
                if (out.size() >= 20) break;
            }
        } catch (Exception ignored) {}
        return out;
    }
}
