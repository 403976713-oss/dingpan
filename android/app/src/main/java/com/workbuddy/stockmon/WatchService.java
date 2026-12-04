package com.workbuddy.stockmon;

import android.app.*;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.media.ToneGenerator;
import android.os.*;
import android.util.Log;

import java.io.File;
import java.util.*;

import org.json.JSONObject;

/**
 * 前台服务：每 refresh_sec 秒拉实时价、按需拉日K重算参数；
 * 贴价（勾选档位 + 比例内）时 1 秒闪金（广播给界面）+ 每 hold 秒响铃。
 */
public class WatchService extends Service {
    public static final String ACTION_START = "com.workbuddy.stockmon.START";
    public static final String ACTION_STOP = "com.workbuddy.stockmon.STOP";
    public static final String ACTION_REFRESH = "com.workbuddy.stockmon.REFRESH";
    public static final String ACTION_RECALC = "com.workbuddy.stockmon.RECALC";
    public static final String ACTION_CONFIG = "com.workbuddy.stockmon.CONFIG";
    public static final String ACTION_ALERT = "com.workbuddy.stockmon.ALERT";
    public static final String EXTRA_ON = "on";
    public static final String ACTION_TICK = "com.workbuddy.stockmon.TICK";     // 服务→界面：新数据
    public static final String ACTION_BLINK = "com.workbuddy.stockmon.BLINK";   // 服务→界面：闪烁相位
    public static final String EXTRA_FLASH = "flash";
    public static final String EXTRA_CODE = "code";

    private static final String TAG = "WatchService";
    private static final String CHANNEL_ID = "stockmon_channel";
    private static final int NOTIFY_ID = 2001;
    private static final long QUOTE_MS = 1000L;  // 行情轮询粒度（按 refresh_sec 决定实际频率）
    private static final long BLINK_MS = 1000L;

    private ConfigStore store;
    private KlineRepo klineRepo;
    private Map<String, ParamCalc.Snap> snaps = new HashMap<>();
    private Map<String, Quote> quotes = new HashMap<>();
    private Map<String, ParamCalc.Level[]> levels = new HashMap<>();
    private Map<String, Boolean> nearMap = new HashMap<>();
    private Map<String, String> sideMap = new HashMap<>();
    private Map<String, String[]> targetMap = new HashMap<>();  // code -> {period,param}
    private Map<String, String> pullAt = new HashMap<>();
    private boolean alertOn = false, running = false, flashOn = false;
    private long lastBeep = 0, lastQuoteAt = 0, lastAutoTry = 0;
    private String lastAutoCheck = "";
    private String lastNote = "";
    private HandlerThread workThread;
    private Handler work;
    private final Object LOCK = new Object();

    @Override
    public void onCreate() {
        super.onCreate();
        store = new ConfigStore(getFilesDir());
        klineRepo = new KlineRepo(new File(getFilesDir(), "data"));
        createChannel();
        workThread = new HandlerThread("StockMonWork");
        workThread.setUncaughtExceptionHandler((t, e) -> Log.w(TAG, "work thread uncaught", e));
        workThread.start();
        work = new Handler(workThread.getLooper());
    }

    /** 单个后台任务出错不能拖垮整个工作线程和 App */
    private void safePost(Runnable r) {
        work.post(() -> {
            try { r.run(); } catch (Throwable t) { Log.w(TAG, "task error", t); }
        });
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? ACTION_START : intent.getAction();
        if (action == null) action = ACTION_START;
        if (ACTION_STOP.equals(action)) {
            running = false;
            stopForeground(true);
            stopSelf();
            return START_NOT_STICKY;
        }
        if (ACTION_REFRESH.equals(action)) {
            // 刷新 = 强制重拉K线（更新时间同步刷新）+ 重算参数 + 拉实时行情
            safePost(() -> { fetchParamsNow(true); fetchQuotesNow(); });
            return START_STICKY;
        }
        if (ACTION_RECALC.equals(action)) {
            safePost(() -> fetchParamsNow(true));
            return START_STICKY;
        }
        if (ACTION_CONFIG.equals(action)) {
            // 配置变了：只清掉已删除股票的数据，保留其余股票已有参数，
            // 否则切换股票时参数会短暂消失、要等重算完成才回来
            final java.util.Set<String> alive = new java.util.HashSet<>();
            for (ConfigStore.Stock s : store.stocks()) alive.add(s.code);
            synchronized (LOCK) {
                snaps.keySet().retainAll(alive);
                levels.keySet().retainAll(alive);
                nearMap.keySet().retainAll(alive);
                pullAt.keySet().retainAll(alive);
                quotes.keySet().retainAll(alive);
            }
            safePost(() -> { fetchParamsNow(false); fetchQuotesNow(); });
        }
        if (ACTION_ALERT.equals(action)) {
            alertOn = intent.getBooleanExtra(EXTRA_ON, alertOn);
            if (!alertOn) {
                flashOn = false;
                sendBroadcast(new Intent(ACTION_BLINK).putExtra(EXTRA_FLASH, false).setPackage(getPackageName()));
            }
        }
        // START：开前台服务并开始循环
        running = true;
        startForeground(NOTIFY_ID, buildNotify("盯盘启动…"));
        work.removeCallbacks(loopWrapper);
        work.post(loopWrapper);
        safePost(() -> { fetchParamsNow(false); fetchQuotesNow(); });
        return START_STICKY;
    }

    private final Runnable loop = new Runnable() {
        @Override public void run() {
            if (!running) return;
            try {
                long now = System.currentTimeMillis();
                if (now - lastQuoteAt >= store.refreshSec() * 1000L) {
                    lastQuoteAt = now;
                    fetchQuotesNow();
                }
                autoFetchCheck(now);
                blinkTick(now);
            } catch (Throwable t) {
                Log.w(TAG, "loop error", t);
            } finally {
                if (running) work.postDelayed(loopWrapper, QUOTE_MS);
            }
        }
    };

    /** loop 的固定包装：额外兜一层，任何异常都不许杀掉工作线程 */
    private final Runnable loopWrapper = () -> {
        try { loop.run(); } catch (Throwable t) { Log.w(TAG, "loop outer error", t); }
    };

    /** 拉实时行情（三源接力）并判定贴价 */
    private void fetchQuotesNow() {
        List<ConfigStore.Stock> stocks = store.stocks();
        List<String> codes = new ArrayList<>();
        for (ConfigStore.Stock s : stocks) codes.add(s.code);
        Map<String, Quote> got = QuoteRepo.fetchQuotes(codes, 6000);
        synchronized (LOCK) {
            quotes.clear();
            for (ConfigStore.Stock s : stocks) {
                Quote q = got.get(s.code);
                if (q != null && q.price > 0) {
                    quotes.put(s.code, q);
                }
            }
            // 每只股票判定贴价
            for (ConfigStore.Stock s : stocks) {
                Quote q = quotes.get(s.code);
                ParamCalc.Snap snap = snaps.get(s.code);
                if (q == null || snap == null) {
                    nearMap.put(s.code, false);
                    continue;
                }
                ParamCalc.Level[] lv = ParamCalc.nearestLevels(snap, q.price);
                levels.put(s.code, lv);
                boolean near = false;
                String side = null, targetKey = null;
                for (int k = 0; k < 2; k++) {
                    ParamCalc.Level item = lv[k];
                    if (item == null) continue;
                    if (!store.alertOn(s.code, item.period, item.param, true)) continue;
                    double d = Math.abs(item.value - q.price);
                    if (d / q.price <= store.nearPct()) near = true;
                    // 更近的那一档（压/支里选）
                    if (side == null || d < nearestDist(s.code, side, q.price)) {
                        side = k == 0 ? "res" : "sup";
                        targetKey = item.period + "|" + item.param;
                    }
                }
                nearMap.put(s.code, near);
                sideMap.put(s.code, side);
                if (targetKey != null) {
                    String[] pp = targetKey.split("\\|");
                    targetMap.put(s.code, pp);
                } else targetMap.remove(s.code);
            }
        }
        broadcast(new Intent(ACTION_TICK));
        updateNotify();
    }

    private double nearestDist(String code, String side, double price) {
        ParamCalc.Level[] lv = levels.get(code);
        if (lv == null) return Double.MAX_VALUE;
        ParamCalc.Level item = "res".equals(side) ? lv[0] : lv[1];
        return item == null ? Double.MAX_VALUE : Math.abs(item.value - price);
    }

    /** 拉日K并重算参数（force=true 跳过缓存重拉） */
    private void fetchParamsNow(boolean force) {
        List<ConfigStore.Stock> stocks = store.stocks();
        for (ConfigStore.Stock s : stocks) {
            Object[] r = klineRepo.daily(s.code, force, 12000);
            if (Boolean.TRUE.equals(r[0])) {
                @SuppressWarnings("unchecked") List<Bar> bars = (List<Bar>) r[1];
                int mkt = UsSession.marketIdx(s.code);
                String anchor = UsSession.anchorDate(mkt);
                boolean dayOpen = UsSession.isOpen(mkt);
                ParamCalc.Snap snap = ParamCalc.computeAll(bars, anchor, dayOpen);
                snap.src = (String) r[3];
                snap.stamp = System.currentTimeMillis();
                synchronized (LOCK) {
                    snaps.put(s.code, snap);
                    pullAt.put(s.code, klineRepo.pullTime(s.code));
                }
            }
        }
        broadcast(new Intent(ACTION_TICK));
    }

    /** 每日定点自动拉取判定 */
    private void autoFetchCheck(long now) {
        if (!store.autoFetchEnabled()) return;
        String hm = ParamCalc.nowBeijingHm();
        String at = store.autoFetchAt();
        if (hm.compareTo(at) < 0) return;  // 未到点
        String today = ParamCalc.nowBeijingYmd();
        if (today.equals(lastAutoCheck)) return;  // 今天查过
        lastAutoCheck = today;
        boolean need = false;
        synchronized (LOCK) {
            for (ConfigStore.Stock s : store.stocks()) {
                String pt = pullAt.get(s.code);
                String close = UsSession.lastBarClose(UsSession.marketIdx(s.code));
                if (pt == null || pt.length() < 19 || pt.compareTo(close) < 0) { need = true; break; }
            }
        }
        if (need && now - lastAutoTry > 5 * 60 * 1000L) {
            lastAutoTry = now;
            safePost(() -> fetchParamsNow(true));
        }
    }

    /** 闪烁心跳：贴近时切相位、响铃 */
    private void blinkTick(long now) {
        boolean anyNear = false;
        synchronized (LOCK) {
            for (Boolean b : nearMap.values()) if (Boolean.TRUE.equals(b)) { anyNear = true; break; }
        }
        boolean active = alertOn && anyNear;
        if (active) {
            flashOn = !flashOn;
            Intent bl = new Intent(ACTION_BLINK);
            bl.putExtra(EXTRA_FLASH, flashOn);
            for (String code : nearMap.keySet()) {
                bl.putExtra(EXTRA_CODE + "_" + code, Boolean.TRUE.equals(nearMap.get(code)));
            }
            sendBroadcast(bl);
            if (now - lastBeep >= store.holdSec() * 1000L) {
                lastBeep = now;
                beep();
            }
        } else if (flashOn) {
            flashOn = false;
            Intent bl = new Intent(ACTION_BLINK);
            bl.putExtra(EXTRA_FLASH, false);
            sendBroadcast(bl);
        }
    }

    private void beep() {
        try {
            ToneGenerator tg = new ToneGenerator(android.media.AudioManager.STREAM_ALARM, 80);
            tg.startTone(ToneGenerator.TONE_PROP_BEEP, 180);
            work.postDelayed(() -> tg.release(), 400);
        } catch (Exception ignored) {}
    }

    private void broadcast(Intent i) {
        i.setPackage(getPackageName());
        sendBroadcast(i);
    }

    /** 供界面读取当前全部状态（序列化成 JSON 字符串，避免 Parcelable 复杂度） */
    public static String snapshotJson(WatchService s) {
        if (s == null) return "{}";
        JSONObject o = new JSONObject();
        try {
            synchronized (s.LOCK) {
                JSONObject qs = new JSONObject();
                for (Map.Entry<String, Quote> e : s.quotes.entrySet()) {
                    JSONObject q = new JSONObject();
                    put(q, "name", e.getValue().name);
                    put(q, "price", e.getValue().price);
                    put(q, "prev", e.getValue().prev);
                    put(q, "open", e.getValue().open);
                    put(q, "high", e.getValue().high);
                    put(q, "low", e.getValue().low);
                    put(q, "chg", e.getValue().chg);
                    put(q, "pct", e.getValue().pct);
                    put(q, "avg", e.getValue().avg);
                    put(q, "avgRed", e.getValue().avgRed);
                    put(q, "avgGreen", e.getValue().avgGreen);
                    put(q, "src", e.getValue().src);
                    put(qs, e.getKey(), q);
                }
                put(o, "quotes", qs);
                JSONObject ss = new JSONObject();
                for (Map.Entry<String, ParamCalc.Snap> e : s.snaps.entrySet()) {
                    put(ss, e.getKey(), snapToJson(e.getValue()));
                }
                put(o, "snaps", ss);
                JSONObject ns = new JSONObject();
                for (Map.Entry<String, Boolean> e : s.nearMap.entrySet()) put(ns, e.getKey(), e.getValue());
                put(o, "near", ns);
                JSONObject ps = new JSONObject();
                for (Map.Entry<String, String> e : s.pullAt.entrySet()) put(ps, e.getKey(), e.getValue());
                put(o, "pullAt", ps);
            }
            put(o, "flash", s.flashOn);
            put(o, "running", s.running);
            put(o, "note", s.lastNote);
        } catch (Exception e) {
            Log.w(TAG, "snapshot error", e);
        }
        return o.toString();
    }

    private static void put(JSONObject o, String k, Object v) {
        try { o.put(k, v); } catch (Exception ignored) {}
    }
    private static JSONObject snapToJson(ParamCalc.Snap snap) {
        JSONObject o = new JSONObject();
        try {
            put(o, "ok", snap.ok);
            put(o, "date", snap.date);
            put(o, "close", snap.close);
            put(o, "bars", snap.bars);
            put(o, "src", snap.src);
            put(o, "tProfit", snap.tProfit);
            JSONObject ps = new JSONObject();
            for (Map.Entry<String, ParamCalc.Result> e : snap.periods.entrySet()) {
                JSONObject p = new JSONObject();
                JSONObject vals = new JSONObject();
                for (Map.Entry<String, Double> v : e.getValue().params.entrySet()) {
                    if (v.getValue() != null) put(vals, v.getKey(), v.getValue());
                }
                put(p, "params", vals);
                put(p, "n", e.getValue().n);
                put(p, "dropped", e.getValue().dropped);
                put(p, "date", e.getValue().date);
                put(ps, e.getKey(), p);
            }
            put(o, "periods", ps);
        } catch (Exception ignored) {}
        return o;
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel ch = new NotificationChannel(CHANNEL_ID,
                    getString(R.string.channel_name), NotificationManager.IMPORTANCE_LOW);
            ch.setDescription(getString(R.string.channel_description));
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (nm != null) nm.createNotificationChannel(ch);
        }
    }

    private Notification buildNotify(String text) {
        Intent intent = new Intent(this, MainActivity.class);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) flags |= PendingIntent.FLAG_IMMUTABLE;
        PendingIntent pi = PendingIntent.getActivity(this, 0, intent, flags);
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) b = new Notification.Builder(this, CHANNEL_ID);
        else b = new Notification.Builder(this);
        b.setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("只盯一只股")
                .setContentText(text)
                .setContentIntent(pi)
                .setOngoing(true);
        // 显式设置彩色大图标：MIUI/HyperOS 对前台服务通知默认用缓存的桌面图标，
        // 覆盖安装后旧图标（蓝线）不会刷新；提供 largeIcon 后系统会优先显示它。
        try {
            android.graphics.drawable.Drawable d = getDrawable(R.drawable.ic_launcher_red);
            if (d != null) {
                int size = dp(96);
                android.graphics.Bitmap bm = android.graphics.Bitmap.createBitmap(
                        size, size, android.graphics.Bitmap.Config.ARGB_8888);
                android.graphics.Canvas cv = new android.graphics.Canvas(bm);
                d.setBounds(0, 0, size, size);
                d.draw(cv);
                b.setLargeIcon(bm);
            }
        } catch (Throwable ignored) {}
        return b.build();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private void updateNotify() {
        try {
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (nm == null) return;
            String txt = "";
            synchronized (LOCK) {
                for (Map.Entry<String, Quote> e : quotes.entrySet()) {
                    ConfigStore.Stock st = null;
                    for (ConfigStore.Stock x : store.stocks()) if (x.code.equals(e.getKey())) { st = x; break; }
                    String name = st == null ? e.getKey() : st.name;
                    txt += name + " " + String.format(Locale.US, "%.2f", e.getValue().price) + "  ";
                }
            }
            nm.notify(NOTIFY_ID, buildNotify(txt.isEmpty() ? "取数中…" : txt.trim()));
        } catch (Exception ignored) {}
    }

    @Override
    public void onDestroy() {
        running = false;
        if (work != null) work.removeCallbacksAndMessages(null);
        if (workThread != null) workThread.quit();
        super.onDestroy();
    }

    /** 界面通过 Binder 拿服务实例读快照 */
    private final IBinder binder = new LocalBinder();
    class LocalBinder extends Binder { WatchService service() { return WatchService.this; } }
    @Override public IBinder onBind(Intent intent) { return binder; }
}
