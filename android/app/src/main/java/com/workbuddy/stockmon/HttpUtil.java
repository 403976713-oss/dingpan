package com.workbuddy.stockmon;

import java.io.*;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.Charset;
import java.util.Map;

/** 轻量 HTTP 工具：支持指定编码（新浪/腾讯是 GBK）与 Referer 头。 */
final class HttpUtil {
    private static final String UA_WEB = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            + "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36";
    private static final int MAX = 4 * 1024 * 1024;

    private HttpUtil() {}

    /** GET 返回字节流；headers 可含 Referer / User-Agent；超时毫秒。 */
    static byte[] get(String url, Map<String, String> headers, int timeoutMs) throws IOException {
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setRequestMethod("GET");
        conn.setConnectTimeout(timeoutMs);
        conn.setReadTimeout(timeoutMs);
        conn.setRequestProperty("User-Agent", UA_WEB);
        if (headers != null) {
            for (Map.Entry<String, String> e : headers.entrySet()) {
                conn.setRequestProperty(e.getKey(), e.getValue());
            }
        }
        try {
            int code = conn.getResponseCode();
            if (code < 200 || code >= 300) throw new IOException("HTTP " + code);
            InputStream in = conn.getInputStream();
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n, total = 0;
            while ((n = in.read(buf)) != -1) {
                total += n;
                if (total > MAX) throw new IOException("响应过大");
                bos.write(buf, 0, n);
            }
            in.close();
            return bos.toByteArray();
        } finally {
            conn.disconnect();
        }
    }

    static String getText(String url, String charset, Map<String, String> headers, int timeoutMs) throws IOException {
        byte[] raw = get(url, headers, timeoutMs);
        return new String(raw, Charset.forName(charset));
    }

    /** 有限数：NaN/Infinity/解析失败 → null */
    static Double finite(String x) {
        if (x == null) return null;
        try {
            double v = Double.parseDouble(x.trim());
            return (v == v && Math.abs(v) < 1e15) ? v : null;
        } catch (Exception e) {
            return null;
        }
    }
}
