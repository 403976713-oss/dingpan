package com.workbuddy.stockmon;

import android.Manifest;
import android.app.Activity;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.os.*;
import android.text.Editable;
import android.text.TextWatcher;
import android.view.*;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.*;

import java.util.*;

import org.json.JSONObject;

/**
 * 主界面：竖屏单列 + 顶部切换股票；正股头 + 总参数表（按值降序、勾选提醒、
 * 贴价闪金）；服务在后台定时取数与响铃。
 */
public class MainActivity extends Activity {
    // 配色（照抄 app.py）
    private static final int BG = Color.parseColor("#1B1D22");
    private static final int TEXT = Color.parseColor("#E8E9EC");
    private static final int MUTED = Color.parseColor("#8D95A3");
    private static final int UP = Color.parseColor("#F0553D");     // 涨=红
    private static final int DOWN = Color.parseColor("#3FBF7F");   // 跌=绿
    private static final int FLAT = Color.parseColor("#A8AEB8");
    private static final int GOLD = Color.parseColor("#F5C542");
    private static final int LIVE_RED = Color.parseColor("#FF4B4B");
    private static final int LIVE_PINK = Color.parseColor("#FF80AB");   // 当天最高=粉
    private static final int LIVE_GREEN = Color.parseColor("#4ADE80");  // 当天最低=绿
    private static final int LIVE_YELLOW = Color.parseColor("#FFD54F"); // 开盘价=黄
    private static final int CHECK_BLUE = Color.parseColor("#5AA2FF");
    private static final int DIM = Color.parseColor("#4A505C");
    private static final int ACCENT = Color.parseColor("#3D7EFF");

    private ConfigStore store;
    private List<ConfigStore.Stock> stocks = new ArrayList<>();
    private int current = 0;
    private boolean[] periodOn = {true, true, true};
    private boolean flashOn = false;
    private WatchService service;
    private boolean bound = false;

    private LinearLayout tabBar, paramList;
    private HorizontalScrollView tabScroll;
    private android.view.GestureDetector swipeDetector;
    private TextView txtName, txtPrice, txtChg, txtDay, txtRes, txtResP, txtSup, txtSupP,
            txtMid, txtNote, txtKlineInfo, txtStatus;
    private Button btnRefresh, btnDay, btnWeek, btnMonth, btnAll, btnSettings;
    private EditText edtNear, edtHold;
    private ToggleButton tglAlert;
    private ScrollView scroll;

    private JSONObject lastSnapshot = new JSONObject();
    private final List<Row> rows = new ArrayList<>();
    private String lastOrderKey = "";
    private boolean ignoreEdit = false;
    private boolean needCenter = true;       // 参数表是否需要把实时价重新居中
    private boolean programmaticScroll = false;  // 区分程序滚动与用户滚动

    // 参数输入框自动失焦：无操作 10 秒；有操作上限 15 秒（不累加）；回车立即失焦
    private final Handler focusHandler = new Handler(Looper.getMainLooper());
    private EditText activeEt;
    private Runnable focusTimer;
    private boolean focusExtended;
    private long focusStartedAt;

    /** 参数表一行 */
    static class Row {
        View view;
        TextView label, value, pct;
        CheckBox check;
        String period, name;
        boolean live;
        String liveKey;
        Double val;
        int idx;
    }

    private final ServiceConnection conn = new ServiceConnection() {
        @Override public void onServiceConnected(ComponentName name, IBinder b) {
            service = ((WatchService.LocalBinder) b).service();
            bound = true;
            render();
        }
        @Override public void onServiceDisconnected(ComponentName name) {
            bound = false; service = null;
        }
    };

    private final BroadcastReceiver receiver = new BroadcastReceiver() {
        @Override public void onReceive(Context c, Intent i) {
            String a = i.getAction();
            if (WatchService.ACTION_TICK.equals(a)) {
                if (bound && service != null) {
                    try { lastSnapshot = new JSONObject(WatchService.snapshotJson(service)); }
                    catch (Exception e) { lastSnapshot = new JSONObject(); }
                }
                render();
            } else if (WatchService.ACTION_BLINK.equals(a)) {
                flashOn = i.getBooleanExtra(WatchService.EXTRA_FLASH, false);
                applyFlash();
            }
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        store = new ConfigStore(getFilesDir());
        stocks = store.stocks();
        if (stocks.isEmpty()) stocks = new ArrayList<>();
        findViews();
        setupSwipe();
        buildTabs();
        buildRows();
        setupControls();
        tglAlert.setChecked(false);

        IntentFilter f = new IntentFilter();
        f.addAction(WatchService.ACTION_TICK);
        f.addAction(WatchService.ACTION_BLINK);
        // 只接收本应用发出的广播；Android 14+ 要求动态注册的接收器显式声明导出标志
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.TIRAMISU) {
            registerReceiver(receiver, f, Context.RECEIVER_NOT_EXPORTED);
        } else {
            registerReceiver(receiver, f);
        }

        startService(new Intent(this, WatchService.class).setAction(WatchService.ACTION_START));
        bindService(new Intent(this, WatchService.class), conn, Context.BIND_AUTO_CREATE);
        requestNotifPermission();
    }

    private void requestNotifPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
            }
        }
    }

    private void findViews() {
        tabBar = findViewById(R.id.tabBar);
        tabScroll = findViewById(R.id.tabScroll);
        paramList = findViewById(R.id.paramList);
        scroll = findViewById(R.id.scroll);
        txtName = findViewById(R.id.txtName);
        txtPrice = findViewById(R.id.txtPrice);
        txtChg = findViewById(R.id.txtChg);
        txtDay = findViewById(R.id.txtDay);
        txtRes = findViewById(R.id.txtRes);
        txtResP = findViewById(R.id.txtResP);
        txtSup = findViewById(R.id.txtSup);
        txtSupP = findViewById(R.id.txtSupP);
        txtMid = findViewById(R.id.txtMid);
        txtNote = findViewById(R.id.txtNote);
        txtKlineInfo = findViewById(R.id.txtKlineInfo);
        txtStatus = findViewById(R.id.txtStatus);
        btnRefresh = findViewById(R.id.btnRefresh);
        btnDay = findViewById(R.id.btnDay);
        btnWeek = findViewById(R.id.btnWeek);
        btnMonth = findViewById(R.id.btnMonth);
        btnAll = findViewById(R.id.btnAll);
        btnSettings = findViewById(R.id.btnSettings);
        edtNear = findViewById(R.id.edtNear);
        edtHold = findViewById(R.id.edtHold);
        tglAlert = findViewById(R.id.tglAlert);
    }

    /**
     * 左右滑动切换股票：在 Activity 层用 GestureDetector 识别水平位移。
     * 只有「水平位移明显大于垂直位移」才当成切票手势，避免与参数表的垂直滚动、
     * 顶部 tab 的横向滚动控件冲突；慢滑（fling 速度不够）也按位移量兜底判断。
     */
    private void setupSwipe() {
        swipeDetector = new GestureDetector(this, new GestureDetector.SimpleOnGestureListener() {
            @Override public boolean onDown(MotionEvent e) { return true; }

            @Override public boolean onFling(MotionEvent e1, MotionEvent e2,
                                             float velocityX, float velocityY) {
                if (e1 == null || e2 == null) return false;
                // 起点在 tab 栏内的滑动交给 tab 栏自己处理，不当成切票
                if (downInView(e1, tabScroll)) return false;
                float dx = e2.getX() - e1.getX();
                float dy = e2.getY() - e1.getY();
                boolean done = trySwipeStock(dx, dy);
                if (done) swipeHandledByFling = true;
                return done;
            }
        });
    }

    /** 依据位移判断左右滑并切票；返回 true 表示已消费为切票手势 */
    private boolean trySwipeStock(float dx, float dy) {
        int minDist = dp(60);
        if (Math.abs(dx) < minDist) return false;              // 位移太小不算
        if (Math.abs(dx) < Math.abs(dy) * 1.5f) return false;  // 斜向/纵向滑动不切票
        if (stocks.size() < 2) return false;                   // 只有一只或不进场
        if (dx < 0) switchStock(1);                            // 左滑 → 下一只
        else switchStock(-1);                                  // 右滑 → 上一只
        return true;
    }

    /**
     * 用按下/抬起的原始位移兜底：部分机型慢速滑动 fling 不触发，
     * 这里在 ACTION_UP 时再判断一次（与 onFling 用同一个位移阈值，不会重复切票，
     * 因为切票后 current 变了但起止点是固定的，onFling 与 UP 至多命中一次）。
     */
    private float swipeDownX = -1, swipeDownY = -1;
    private boolean swipeHandledByFling = false;
    private boolean swipeDownInTab = false;

    /** 触摸起点是否落在某个 View 内（用屏幕坐标，避免滚动容器坐标换算） */
    private boolean downInView(MotionEvent ev, View v) {
        if (v == null) return false;
        int[] loc = new int[2];
        v.getLocationOnScreen(loc);
        float x = ev.getRawX(), y = ev.getRawY();
        return x >= loc[0] && x <= loc[0] + v.getWidth()
                && y >= loc[1] && y <= loc[1] + v.getHeight();
    }

    @Override
    public boolean dispatchTouchEvent(MotionEvent ev) {
        int a = ev.getActionMasked();
        if (a == MotionEvent.ACTION_DOWN) {
            swipeDownX = ev.getX();
            swipeDownY = ev.getY();
            swipeHandledByFling = false;
            // tab 栏是横向滚动控件，从它开始的滑动交给它自己处理，不当成切票
            swipeDownInTab = downInView(ev, tabScroll);
        }
        if (swipeDetector != null) swipeDetector.onTouchEvent(ev);
        if (a == MotionEvent.ACTION_UP && swipeDownX >= 0 && !swipeHandledByFling
                && !swipeDownInTab) {
            if (trySwipeStock(ev.getX() - swipeDownX, ev.getY() - swipeDownY)) {
                swipeHandledByFling = true;
            }
        }
        return super.dispatchTouchEvent(ev);
    }

    /** delta=+1 下一只，-1 上一只，首尾循环 */
    private void switchStock(int delta) {
        if (stocks.size() < 2) return;
        int next = current + delta;
        if (next < 0) next = stocks.size() - 1;
        if (next >= stocks.size()) next = 0;
        selectStock(next);
    }

    /** 统一的选股入口：点击 tab 或滑动都走这里 */
    private void selectStock(int idx) {
        if (idx < 0 || idx >= stocks.size() || idx == current) return;
        current = idx;
        refreshSnapshot();
        buildTabs();
        render();
        scrollTabIntoView(idx);
    }

    /** 把选中的 tab 滚动到可见区域 */
    private void scrollTabIntoView(int idx) {
        if (tabScroll == null || tabBar == null) return;
        View v = tabBar.getChildAt(idx);
        if (v == null) return;
        int left = v.getLeft();
        int right = v.getRight();
        int sLeft = tabScroll.getScrollX();
        int sRight = sLeft + tabScroll.getWidth();
        if (left < sLeft) tabScroll.scrollTo(left, 0);
        else if (right > sRight) tabScroll.scrollTo(right - tabScroll.getWidth(), 0);
    }

    /** 顶部股票切换按钮 */
    private void buildTabs() {
        tabBar.removeAllViews();
        for (int i = 0; i < stocks.size(); i++) {
            final int idx = i;
            Button b = new Button(this);
            b.setText(stocks.get(i).name);
            b.setTextSize(10);
            b.setAllCaps(false);
            b.setMinWidth(0);
            b.setMinimumWidth(0);
            b.setMinHeight(0);
            b.setMinimumHeight(0);
            b.setPadding(7, 0, 7, 0);
            b.setGravity(Gravity.CENTER);
            b.setIncludeFontPadding(false);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT, dp(28));
            if (i > 0) lp.leftMargin = dp(3);
            b.setLayoutParams(lp);
            styleTab(b, i == current);
            // 参数行对所有股票都一样，切换时无需重建行（重建会导致表格闪一下空白）；
            // 直接从服务读最新快照渲染，保证切过去立刻显示已有参数
            b.setOnClickListener(v -> selectStock(idx));
            tabBar.addView(b);
        }
    }

    private void styleTab(Button b, boolean on) {
        // 选中股票用醒目红色底
        b.setBackgroundColor(on ? Color.parseColor("#E0483C") : Color.parseColor("#333844"));
        b.setTextColor(on ? Color.WHITE : TEXT);
    }

    /** 建 57 参数行 + 7 实时行（含均价三行，美股/指数无均价时自动隐藏） */
    private void buildRows() {
        paramList.removeAllViews();
        rows.clear();
        lastOrderKey = "";
        int idx = 0;
        for (String p : ParamCalc.PERIODS) {
            for (String nm : ParamCalc.PARAM_NAMES) {
                rows.add(makeRow(p + nm, p, nm, false, null, idx++));
            }
        }
        String[][] live = {{"实时价格", "price"}, {"实时均价", "avg"}, {"红均", "avgRed"},
                {"绿均", "avgGreen"}, {"当天最高", "high"}, {"当天最低", "low"}, {"开盘价", "open"}};
        for (String[] lv : live) rows.add(makeRow(lv[0], "实时", lv[0], true, lv[1], idx++));
        for (Row r : rows) paramList.addView(r.view);
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private Row makeRow(String label, String period, String name, boolean live, String liveKey, int idx) {
        Row r = new Row();
        r.period = period; r.name = name; r.live = live; r.liveKey = liveKey; r.idx = idx;
        int bg = idx % 2 == 0 ? Color.parseColor("#2A2E36") : Color.parseColor("#252931");

        LinearLayout v = new LinearLayout(this);
        v.setOrientation(LinearLayout.HORIZONTAL);
        v.setBackgroundColor(bg);
        v.setPadding(6, 2, 4, 2);

        r.label = new TextView(this);
        r.label.setText(label);
        r.label.setTextSize(10);
        r.label.setTextColor(TEXT);
        r.label.setLayoutParams(new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.5f));
        v.addView(r.label);

        r.value = new TextView(this);
        r.value.setText("—");
        r.value.setTextSize(11);
        r.value.setTextColor(DIM);
        r.value.setGravity(Gravity.START);
        r.value.setLayoutParams(new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.1f));
        v.addView(r.value);

        r.pct = new TextView(this);
        r.pct.setText("—");
        r.pct.setTextSize(10);
        r.pct.setTextColor(DIM);
        r.pct.setGravity(Gravity.CENTER);
        r.pct.setLayoutParams(new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.2f));
        v.addView(r.pct);

        r.check = new CheckBox(this);
        r.check.setButtonDrawable(R.drawable.cb_selector);
        r.check.setMinWidth(0);
        r.check.setMinimumWidth(0);
        r.check.setPadding(0, 0, 0, 0);
        int checkW = dp(36);
        LinearLayout.LayoutParams cpl = new LinearLayout.LayoutParams(checkW, LinearLayout.LayoutParams.WRAP_CONTENT);
        cpl.leftMargin = dp(6); // 复选框整体右移一个字符，总占位仍 42dp 与表头列对齐
        cpl.gravity = Gravity.CENTER;
        r.check.setLayoutParams(cpl);
        r.check.setButtonTintList(android.content.res.ColorStateList.valueOf(CHECK_BLUE));
        if (!live) {
            final String fp = period, fn = name;
            r.check.setOnCheckedChangeListener((btn, on) -> {
                if (current >= stocks.size()) return;
                String code = stocks.get(current).code;
                store.setAlert(code, fp, fn, on);
                sendService(WatchService.ACTION_CONFIG);
            });
        } else {
            r.check.setVisibility(View.INVISIBLE);
        }
        v.addView(r.check);
        r.view = v;
        return r;
    }

    private void setupControls() {
        // 用户手动滑动参数表：5 秒后自动回到「实时价格」居中
        scroll.setOnTouchListener((v, ev) -> {
            int a = ev.getActionMasked();
            if (a == android.view.MotionEvent.ACTION_UP || a == android.view.MotionEvent.ACTION_CANCEL) {
                scheduleRecenter();
            }
            return false;
        });
        scroll.setOnScrollChangeListener((v, x, y, oldX, oldY) -> {
            // 只在用户手动滑动时启动回中计时；程序居中不重复触发
            if (y != oldY && !programmaticScroll) scheduleRecenter();
        });

        ignoreEdit = true;
        edtNear.setText(fmtPct(store.nearPct() * 100));
        edtHold.setText(String.valueOf(store.holdSec()));
        ignoreEdit = false;
        TextWatcher tw = new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int a, int b, int c) {}
            public void onTextChanged(CharSequence s, int a, int b, int c) {}
            public void afterTextChanged(Editable s) { applyAlertParams(); }
        };
        edtNear.addTextChangedListener(tw);
        edtHold.addTextChangedListener(tw);
        // 参数输入框自动失焦（10 秒 / 操作后最多 15 秒 / 回车立即失焦）
        bindFocusAutoClear(edtNear);
        bindFocusAutoClear(edtHold);

        btnRefresh.setOnClickListener(v -> {
            btnRefresh.setEnabled(false);
            btnRefresh.setText("刷新中");
            btnRefresh.setBackgroundColor(Color.parseColor("#333844"));
            btnRefresh.setTextColor(MUTED);
            sendService(WatchService.ACTION_REFRESH);
            new Handler(Looper.getMainLooper()).postDelayed(() -> {
                btnRefresh.setEnabled(true);
                btnRefresh.setText("刷新");
                paintActionBtn(btnRefresh, true);
            }, 3500);
        });
        btnDay.setOnClickListener(v -> togglePeriod(0));
        btnWeek.setOnClickListener(v -> togglePeriod(1));
        btnMonth.setOnClickListener(v -> togglePeriod(2));
        btnAll.setOnClickListener(v -> {
            if (current >= stocks.size()) return;
            Map<String, Boolean> pm = stocks.get(current).alerts.get(ParamCalc.PERIODS[0]);
            boolean allOn = true;
            for (String p : ParamCalc.PERIODS) {
                Map<String, Boolean> m = stocks.get(current).alerts.get(p);
                for (Boolean b : m.values()) if (!Boolean.TRUE.equals(b)) allOn = false;
            }
            String code = stocks.get(current).code;
            for (String p : ParamCalc.PERIODS)
                for (String nm : ParamCalc.PARAM_NAMES)
                    store.setAlert(code, p, nm, !allOn);
            stocks = store.stocks();
            buildRows();
            render();
            sendService(WatchService.ACTION_CONFIG);
        });
        btnSettings.setOnClickListener(v -> {
            Intent i = new Intent(this, SettingsActivity.class);
            startActivityForResult(i, 10);
        });
        // 控制栏三个按钮改用醒目色（原系统默认灰色不好看）
        paintActionBtn(btnRefresh, true);
        paintActionBtn(btnSettings, true);
        paintToggleBtn(tglAlert, tglAlert.isChecked());
        tglAlert.setOnCheckedChangeListener((btn, on) -> {
            paintToggleBtn(tglAlert, on);
            Intent i = new Intent(this, WatchService.class).setAction(WatchService.ACTION_ALERT);
            i.putExtra(WatchService.EXTRA_ON, on);
            startService(i);
        });
        // 刷新按钮点击期间变暗，恢复时着色
        btnRefresh.setEnabled(true);
        paintPeriodBtns();
    }

    /** 接近%显示：0~20，整数/小数各最多2位，如 0.2→"0.20"、20→"20.00" */
    private String fmtPct(double pct) {
        if (pct < 0) pct = 0;
        if (pct > 20) pct = 20;
        return String.format(Locale.US, "%.2f", pct);
    }

    /** 绑定参数输入框：超时/回车都走 clearFocus，数值规范化只在失焦回调里做一次。 */
    private void bindFocusAutoClear(final EditText et) {
        et.setOnFocusChangeListener((v, f) -> {
            if (f) {
                activeEt = et;
                focusStartedAt = System.currentTimeMillis();
                focusExtended = false;
                armFocusTimer(et);
            } else {
                cancelFocusTimer(et);
                normalizeOnBlur(et);
            }
        });
        et.setOnClickListener(v -> onClickEdit(et));
        et.addTextChangedListener(watch(et));
        bindEnter(et);
    }

    /** 按绝对截止时刻排失焦：无操作 10 秒；有操作延到 15 秒，不累加、不超时。 */
    private void armFocusTimer(final EditText et) {
        if (focusTimer != null) focusHandler.removeCallbacks(focusTimer);
        if (activeEt != et) return;
        long deadline = focusStartedAt + (focusExtended ? 15_000L : 10_000L);
        long delay = deadline - System.currentTimeMillis();
        if (delay < 0) delay = 0;
        focusTimer = new Runnable() {
            @Override public void run() {
                if (activeEt != et || !et.hasFocus()) return;
                clearFocusNow(et);
            }
        };
        focusHandler.postDelayed(focusTimer, delay);
    }

    /** 立即取消焦点并收起键盘（超时与回车共用）。 */
    private void clearFocusNow(EditText et) {
        et.clearFocus();
        InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
        if (imm != null) imm.hideSoftInputFromWindow(et.getWindowToken(), 0);
    }

    /** 有操作：只延长一次到 15 秒上限，之后操作直接忽略（不累加）。 */
    private void onEditAction(EditText et) {
        if (activeEt != et || focusExtended) return;
        focusExtended = true;
        armFocusTimer(et);
    }

    /** 首次点击进入编辑不算“期间操作”，避免刚进去就把 10 秒变 15 秒。 */
    private void onClickEdit(EditText et) {
        if (System.currentTimeMillis() - focusStartedAt < 500L) return;
        onEditAction(et);
    }

    /** 回车（软键盘完成键或物理 Enter）立即失焦。 */
    private void bindEnter(EditText et) {
        et.setImeOptions(EditorInfo.IME_ACTION_DONE);
        et.setOnEditorActionListener((v, actionId, event) -> {
            boolean enter = actionId == EditorInfo.IME_ACTION_DONE
                    || actionId == EditorInfo.IME_ACTION_UNSPECIFIED
                    || (event != null && event.getKeyCode() == KeyEvent.KEYCODE_ENTER);
            if (enter) {
                clearFocusNow(et);
                return true;
            }
            return false;
        });
    }

    /** 焦点离开：停止倒计时。 */
    private void cancelFocusTimer(EditText et) {
        if (activeEt == et) {
            if (focusTimer != null) focusHandler.removeCallbacks(focusTimer);
            focusTimer = null;
            activeEt = null;
        }
    }

    /** 内容变化也算一次操作。 */
    private TextWatcher watch(final EditText et) {
        return new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int a, int b, int c) {}
            @Override public void onTextChanged(CharSequence s, int a, int b, int c) { onEditAction(et); }
            @Override public void afterTextChanged(Editable s) {}
        };
    }

    private EditText focusedEt() {
        if (edtNear != null && edtNear.hasFocus()) return edtNear;
        if (edtHold != null && edtHold.hasFocus()) return edtHold;
        return null;
    }

    private void normalizeOnBlur(EditText et) {
        try {
            String s = et.getText().toString().trim();
            if (s.isEmpty()) { et.setText(et == edtNear ? "0.00" : "0"); return; }
            if (et == edtNear) {
                double pct = Double.parseDouble(s);
                et.setText(fmtPct(pct));
            } else {
                int hold = Integer.parseInt(s);
                if (hold < 0) hold = 0;
                if (hold > 10) hold = 10;
                et.setText(String.valueOf(hold));
            }
        } catch (Exception ignored) {}
    }

    private void applyAlertParams() {
        if (ignoreEdit) return;
        try {
            double pct = Double.parseDouble(edtNear.getText().toString().trim());
            int hold = Integer.parseInt(edtHold.getText().toString().trim());
            if (pct < 0) pct = 0;
            if (pct > 20) pct = 20;
            if (hold < 0) hold = 0;
            if (hold > 10) hold = 10;
            store.setAlertParams(pct / 100.0, hold);
        } catch (Exception ignored) {}
    }

    private void togglePeriod(int i) {
        periodOn[i] = !periodOn[i];
        paintPeriodBtns();
        lastOrderKey = "";
        render();
    }

    private void paintPeriodBtns() {
        Button[] bs = {btnDay, btnWeek, btnMonth};
        for (int i = 0; i < 3; i++) {
            bs[i].setBackgroundColor(periodOn[i] ? ACCENT : Color.parseColor("#333844"));
            bs[i].setTextColor(periodOn[i] ? Color.WHITE : TEXT);
        }
    }

    /** 控制栏动作按钮着色（醒目蓝） */
    private void paintActionBtn(Button b, boolean on) {
        b.setBackgroundColor(on ? ACCENT : Color.parseColor("#333844"));
        b.setTextColor(on ? Color.WHITE : TEXT);
    }

    /** 提醒开关着色：开=红底白字醒目，关=深灰底灰字 */
    private void paintToggleBtn(ToggleButton b, boolean on) {
        b.setBackgroundColor(on ? Color.parseColor("#E0483C") : Color.parseColor("#3A404B"));
        b.setTextColor(on ? Color.WHITE : Color.parseColor("#C8CDD6"));
    }

    private void sendService(String action) {
        startService(new Intent(this, WatchService.class).setAction(action));
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (req == 10) {
            stocks = store.stocks();
            if (current >= stocks.size()) current = 0;
            buildTabs(); buildRows();
            refreshSnapshot(); render();
            sendService(WatchService.ACTION_CONFIG);
        }
    }

    /** 从服务读取最新快照（切换股票时立即调用，避免用几秒前的旧快照） */
    private void refreshSnapshot() {
        if (bound && service != null) {
            try { lastSnapshot = new JSONObject(WatchService.snapshotJson(service)); }
            catch (Exception e) {}
        }
    }

    /** 从服务快照渲染当前股票 */
    private void render() {
        if (stocks.isEmpty()) {
            txtName.setText("未设置股票");
            txtPrice.setText("—");
            txtStatus.setText("点右上角「设置」添加股票");
            txtStatus.setVisibility(View.VISIBLE);
            return;
        }
        txtStatus.setVisibility(View.GONE);
        if (current >= stocks.size()) current = 0;
        ConfigStore.Stock st = stocks.get(current);
        txtName.setText(st.name + "  " + st.code);

        JSONObject quotes = lastSnapshot.optJSONObject("quotes");
        JSONObject snaps = lastSnapshot.optJSONObject("snaps");
        JSONObject near = lastSnapshot.optJSONObject("near");
        JSONObject q = quotes == null ? null : quotes.optJSONObject(st.code);
        JSONObject snap = snaps == null ? null : snaps.optJSONObject(st.code);

        Double price = null, prev = null, high = null, low = null, open = null;
        String src = "";
        if (q != null) {
            price = optDouble(q, "price");
            prev = optDouble(q, "prev");
            high = optDouble(q, "high");
            low = optDouble(q, "low");
            open = optDouble(q, "open");
            src = q.optString("src", "");
        }
        // 头部
        if (price != null) {
            txtPrice.setText(String.format(Locale.US, "%.2f", price));
            Double chg = prev != null && prev > 0 ? price - prev : null;
            int c = chg == null ? FLAT : (chg > 0 ? UP : (chg < 0 ? DOWN : FLAT));
            normalPriceColor = c;
            txtPrice.setTextColor(c);
            if (chg != null && prev != null && prev > 0) {
                double pct = chg / prev * 100;
                txtChg.setText(String.format(Locale.US, "%+.2f  %+.2f%%", chg, pct));
                txtChg.setTextColor(c);
            } else { txtChg.setText(""); }
            txtDay.setText("高 " + fmt(high) + "  低 " + fmt(low) + (txDelayed(src) ? "  延迟" : ""));
        } else {
            txtPrice.setText("—"); txtPrice.setTextColor(TEXT);
            txtChg.setText(""); txtDay.setText("");
        }
        txtNote.setText(lastSnapshot.optString("note", ""));
        txtNote.setVisibility(lastSnapshot.optString("note", "").isEmpty() ? View.GONE : View.VISIBLE);

        // 压 / 现 / 支
        ParamCalc.Snap psnap = jsonToSnap(snap);
        ParamCalc.Level[] lv = price == null ? new ParamCalc.Level[]{null, null}
                : ParamCalc.nearestLevels(psnap, price);
        paintMini(txtRes, txtResP, "压↑", lv[0], DOWN);
        paintMini(txtSup, txtSupP, "支↓", lv[1], UP);
        txtMid.setText(price == null ? "—" : String.format(Locale.US, "%.2f", price));
        normalMidColor = price == null ? DIM : (prev != null && price > prev ? UP : (prev != null && price < prev ? DOWN : TEXT));
        txtMid.setTextColor(normalMidColor);
        flashTargetLv = lv[0]; flashTargetSup = lv[1];

        // K线信息：K线更新于M月D号HH:mm（拉取时刻，刷新会更新）
        String pt = "";
        JSONObject pullAt = lastSnapshot.optJSONObject("pullAt");
        if (pullAt != null) pt = pullAt.optString(st.code, "");
        txtKlineInfo.setText(formatKlineTime(pt));
        boolean nearNow = near != null && near.optBoolean(st.code, false);
        flashNear = nearNow;

        // 参数表（先渲染常态色，再叠加闪烁金色）
        renderParams(psnap, price, prev);
        applyFlash();
    }
    private boolean flashNear = false;
    private ParamCalc.Level flashTargetLv, flashTargetSup;

    private boolean txDelayed(String src) { return "tx".equals(src); }

    /** "yyyy-MM-dd HH:mm:ss" → "K线更新于M月D号HH:mm" */
    private String formatKlineTime(String pt) {
        if (pt == null || pt.length() < 16) return "K线 取数中";
        try {
            int month = Integer.parseInt(pt.substring(5, 7));
            int day = Integer.parseInt(pt.substring(8, 10));
            String hm = pt.substring(11, 16);
            return "K线更新于" + month + "月" + day + "号" + hm;
        } catch (Exception e) {
            return "K线 取数中";
        }
    }

    private String fmt(Double v) { return v == null ? "—" : String.format(Locale.US, "%.2f", v); }

    private Double optDouble(JSONObject o, String k) {
        if (o == null || !o.has(k) || o.isNull(k)) return null;
        try { return o.getDouble(k); } catch (Exception e) { return null; }
    }

    private void paintMini(TextView val, TextView p, String prefix, ParamCalc.Level lv, int normalBg) {
        if (lv == null) {
            val.setText(prefix + " —"); val.setTextColor(DIM); p.setText(""); return;
        }
        val.setText(prefix + " " + String.format(Locale.US, "%.2f", lv.value));
        val.setTextColor(Color.WHITE);
        val.setBackgroundColor(normalBg);
        p.setText(lv.period + lv.param);
    }

    /** JSON → ParamCalc.Snap（只还原界面需要的字段） */
    private ParamCalc.Snap jsonToSnap(JSONObject o) {
        if (o == null) return null;
        try {
            ParamCalc.Snap s = new ParamCalc.Snap();
            s.bars = o.optInt("bars", 0);
            s.date = o.optString("date", "");
            s.close = optDouble(o, "close");
            JSONObject periods = o.optJSONObject("periods");
            if (periods == null) return s;
            for (String p : ParamCalc.PERIODS) {
                JSONObject po = periods.optJSONObject(p);
                if (po == null) continue;
                ParamCalc.Result r = new ParamCalc.Result();
                r.period = p;
                r.n = po.optInt("n", 0);
                r.dropped = po.optInt("dropped", 0);
                r.date = po.optString("date", "");
                JSONObject vals = po.optJSONObject("params");
                if (vals != null) {
                    for (String nm : ParamCalc.PARAM_NAMES) {
                        Double v = optDouble(vals, nm);
                        if (v != null) r.params.put(nm, v);
                    }
                }
                s.periods.put(p, r);
            }
            return s;
        } catch (Exception e) { return null; }
    }

    /** 参数表：按值降序排序，改数字不挪行，跨档才重排 */
    private void renderParams(ParamCalc.Snap snap, Double price, Double prev) {
        for (Row r : rows) {
            if (r.live) {
                Double v = null;
                JSONObject quotes = lastSnapshot.optJSONObject("quotes");
                JSONObject q = quotes == null || stocks.isEmpty() ? null : quotes.optJSONObject(stocks.get(current).code);
                if (q != null) {
                    if ("price".equals(r.liveKey)) v = optDouble(q, "price");
                    else if ("avg".equals(r.liveKey)) v = optDouble(q, "avg");
                    else if ("avgRed".equals(r.liveKey)) v = optDouble(q, "avgRed");
                    else if ("avgGreen".equals(r.liveKey)) v = optDouble(q, "avgGreen");
                    else if ("high".equals(r.liveKey)) v = optDouble(q, "high");
                    else if ("low".equals(r.liveKey)) v = optDouble(q, "low");
                    else if ("open".equals(r.liveKey)) v = optDouble(q, "open");
                }
                r.val = v;
            } else {
                ParamCalc.Result result = snap == null ? null : snap.periods.get(r.period);
                r.val = result == null ? null : result.params.get(r.name);
                if (current < stocks.size()) {
                    boolean on = store.alertOn(stocks.get(current).code, r.period, r.name, true);
                    if (r.check.isChecked() != on) r.check.setChecked(on);
                }
            }
            r.value.setText(fmt(r.val));
            Double pct = (r.val != null && prev != null && prev > 0 && r.val > 0)
                    ? (r.val - prev) / prev * 100 : null;
            r.pct.setText(pct == null ? "—" : String.format(Locale.US, "%+.2f%%", pct));
            r.pct.setTextColor(pct == null ? DIM : (pct > 0 ? UP : (pct < 0 ? DOWN : FLAT)));
            int rowColor = rowNormalColor(r);
            r.label.setTextColor(r.val == null ? DIM : rowColor);
            r.value.setTextColor(r.val == null ? DIM : rowColor);
        }
        // 排序：周期关掉的、空项的不显示；其余按值降序；实时价/高/低/开始终保留
        // 均价三行（美股/指数取不到）值为空时不显示
        List<Row> shown = new ArrayList<>();
        for (Row r : rows) {
            if (!r.live && !periodOn[Arrays.asList(ParamCalc.PERIODS).indexOf(r.period)]) continue;
            if (!r.live && r.val == null) continue;
            if (r.live && isAvgRow(r) && r.val == null) continue;
            shown.add(r);
        }
        Collections.sort(shown, (a, b) -> {
            boolean av = a.val != null, bv = b.val != null;
            if (av != bv) return av ? -1 : 1;
            if (av && bv) {
                int c = Double.compare(b.val, a.val);
                if (c != 0) return c;
            }
            return Integer.compare(b.idx, a.idx);
        });
        // 全部行都放进列表（滚动能看到实时价上下所有参数），默认把实时价定位到第 9 行
        StringBuilder key = new StringBuilder();
        for (Row r : shown) key.append(r.idx).append(',');
        String k = key.toString();
        if (!k.equals(lastOrderKey)) {
            paramList.removeAllViews();
            for (Row r : shown) paramList.addView(r.view);
            lastOrderKey = k;
            needCenter = true;  // 排序变了，重新定位
        }
        if (needCenter) {
            // 视图刚重建时高度可能未定，排到下一帧再定位
            scroll.post(() -> { if (needCenter) centerPrice(); });
        }
    }

    /** 把「实时价格」行滚到可视区第 9 行（上方留 8 行） */
    private void centerPrice() {
        Row priceRow = null;
        for (Row r : rows) {
            if (r.live && "实时价格".equals(r.name)) { priceRow = r; break; }
        }
        if (priceRow == null || priceRow.view.getParent() == null) return;
        int rowH = priceRow.view.getHeight();
        if (rowH <= 0) return;
        // 让股价行处于第 9 行：scrollY = 股价行顶部 - 8*行高
        int target = priceRow.view.getTop() - 8 * rowH;
        if (target < 0) target = 0;
        programmaticScroll = true;
        scroll.scrollTo(0, target);
        programmaticScroll = false;
        needCenter = false;
    }

    /** 用户滑动后 5 秒自动回到居中；每次滑动重置计时 */
    private void scheduleRecenter() {
        scroll.removeCallbacks(recenterRunnable);
        scroll.postDelayed(recenterRunnable, 5000);
    }
    private final Runnable recenterRunnable = () -> {
        needCenter = true;
        centerPrice();
    };

    /** 闪烁相位：现价 + 被接近那档闪金；相位回去恢复常态色 */
    private int normalPriceColor = TEXT;
    private void applyFlash() {
        boolean active = tglAlert.isChecked() && flashNear && flashOn;
        txtPrice.setTextColor(active ? GOLD : normalPriceColor);
        txtMid.setTextColor(active ? GOLD : normalMidColor);
        for (Row r : rows) {
            boolean target = (r.live && "实时价格".equals(r.name))
                    || (!r.live && flashTargetLv != null && r.period.equals(flashTargetLv.period) && r.name.equals(flashTargetLv.param))
                    || (!r.live && flashTargetSup != null && r.period.equals(flashTargetSup.period) && r.name.equals(flashTargetSup.param));
            int normalColor = rowNormalColor(r);
            r.label.setTextColor(active && target ? GOLD : normalColor);
            r.value.setTextColor(active && target ? GOLD : normalColor);
        }
    }
    /** 均价三行：实时均价 / 红均 / 绿均 */
    private boolean isAvgRow(Row r) {
        return r.live && ("avg".equals(r.liveKey) || "avgRed".equals(r.liveKey)
                || "avgGreen".equals(r.liveKey));
    }
    private int normalMidColor = TEXT;
    private int rowNormalColor(Row r) {
        if (r.val == null) return DIM;
        if (r.live) {
            if ("实时价格".equals(r.name)) return LIVE_RED;
            if ("红均".equals(r.name)) return LIVE_RED;
            if ("绿均".equals(r.name)) return LIVE_GREEN;
            if ("实时均价".equals(r.name)) return LIVE_YELLOW;
            if ("当天最高".equals(r.name)) return LIVE_PINK;
            if ("当天最低".equals(r.name)) return LIVE_GREEN;
            if ("开盘价".equals(r.name)) return LIVE_YELLOW;
        }
        if (!r.live && r.check.isChecked()) return CHECK_BLUE;
        return TEXT;
    }

    @Override
    protected void onPause() {
        if (focusTimer != null) focusHandler.removeCallbacks(focusTimer);
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        unregisterReceiver(receiver);
        if (bound) unbindService(conn);
        focusHandler.removeCallbacksAndMessages(null);
        super.onDestroy();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (bound && service != null) {
            try { lastSnapshot = new JSONObject(WatchService.snapshotJson(service)); }
            catch (Exception e) {}
        }
        render();
        EditText et = focusedEt();
        if (et != null) {
            activeEt = et;
            focusStartedAt = System.currentTimeMillis();
            focusExtended = false;
            armFocusTimer(et);
        }
    }
}
