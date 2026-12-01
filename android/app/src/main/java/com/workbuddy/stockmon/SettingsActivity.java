package com.workbuddy.stockmon;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.*;
import android.widget.*;

import java.util.*;

/** 股票设置：搜索添加（代码/名称/拼音）+ 删除，保留各股提醒勾选。 */
public class SettingsActivity extends Activity {
    private ConfigStore store;
    private List<ConfigStore.Stock> stocks;
    private LinearLayout rows;
    private EditText edtCode;
    private TextView tvCount;
    private final Handler main = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_settings);
        setTitle("股票设置");
        store = new ConfigStore(getFilesDir());
        stocks = store.stocks();
        rows = findViewById(R.id.stockRows);
        edtCode = findViewById(R.id.edtCode);
        tvCount = findViewById(R.id.tvCount);

        findViewById(R.id.btnAdd).setOnClickListener(v -> doSearch());
        // 选择股票时已即时保存，这里只负责退出
        findViewById(R.id.btnDone).setOnClickListener(v -> finish());
        renderRows();
        updateCount();
    }

    /** 实时显示当前数量，如 9/10；满额时变红提示 */
    private void updateCount() {
        if (tvCount == null) return;
        tvCount.setText(stocks.size() + "/" + ConfigStore.MAX_STOCKS);
        tvCount.setTextColor(stocks.size() >= ConfigStore.MAX_STOCKS ? 0xFFE0483C : 0xFFFFD166);
    }

    /** 后台搜索 → 主线程弹候选列表 */
    private void doSearch() {
        String kw = edtCode.getText().toString().trim();
        if (kw.isEmpty()) { Toast.makeText(this, "请输入代码或名称", Toast.LENGTH_SHORT).show(); return; }
        Button btn = (Button) findViewById(R.id.btnAdd);
        btn.setEnabled(false);
        btn.setText("搜索中");
        final String query = kw;
        new Thread(() -> {
            final List<StockSearch.Item> found = StockSearch.search(query, 8000);
            main.post(() -> {
                btn.setEnabled(true);
                btn.setText("搜索");
                if (found.isEmpty()) {
                    Toast.makeText(this, "没找到匹配的股票", Toast.LENGTH_SHORT).show();
                    return;
                }
                showPickDialog(found);
            });
        }).start();
    }

    /** 候选列表：名称 + 代码 + 市场，点选即添加 */
    private void showPickDialog(final List<StockSearch.Item> found) {
        String[] labels = new String[found.size()];
        for (int i = 0; i < found.size(); i++) {
            StockSearch.Item it = found.get(i);
            labels[i] = it.name + "   " + it.rawCode + "   (" + it.market + ")";
        }
        new AlertDialog.Builder(this)
                .setTitle("选择要添加的股票")
                .setItems(labels, (d, which) -> addStock(found.get(which)))
                .setNegativeButton("取消", null)
                .show();
    }

    private void addStock(StockSearch.Item it) {
        for (ConfigStore.Stock s : stocks) {
            if (s.code.equalsIgnoreCase(it.code)) {
                Toast.makeText(this, "已存在：" + it.name, Toast.LENGTH_SHORT).show();
                return;
            }
        }
        if (stocks.size() >= ConfigStore.MAX_STOCKS) {
            Toast.makeText(this, "已达上限 10/10，请先删除一只", Toast.LENGTH_SHORT).show();
            return;
        }
        ConfigStore.Stock s = new ConfigStore.Stock();
        s.code = it.code;
        s.name = it.name;
        for (String per : ParamCalc.PERIODS) {
            Map<String, Boolean> pm = new LinkedHashMap<>();
            for (String param : ParamCalc.PARAM_NAMES) pm.put(param, true);
            s.alerts.put(per, pm);
        }
        stocks.add(s);
        // 选中即写入配置，不必再按「完成」
        store.setStocks(stocks);
        notifyConfigChanged();
        edtCode.setText("");
        renderRows();
        updateCount();
        Toast.makeText(this, "已添加：" + it.name + "（" + stocks.size() + "/10）", Toast.LENGTH_SHORT).show();
    }

    /** 通知后台服务配置已变：清空旧快照、重新拉数据 */
    private void notifyConfigChanged() {
        try {
            startService(new Intent(this, WatchService.class).setAction(WatchService.ACTION_CONFIG));
        } catch (Exception ignored) {}
    }

    /** 交换两只股票的位置，立即保存并通知主界面/服务 */
    private void moveStock(int from, int to) {
        if (from < 0 || to < 0 || from >= stocks.size() || to >= stocks.size() || from == to) return;
        Collections.swap(stocks, from, to);
        store.setStocks(stocks);
        notifyConfigChanged();
        renderRows();
        Toast.makeText(this, "已移动到第 " + (to + 1) + " 位", Toast.LENGTH_SHORT).show();
    }

    private void renderRows() {
        rows.removeAllViews();
        for (int i = 0; i < stocks.size(); i++) {
            final int idx = i;
            final ConfigStore.Stock s = stocks.get(i);
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(android.view.Gravity.CENTER_VERTICAL);
            row.setBackgroundColor(0xFF23262D);
            int p = dp(10);
            row.setPadding(p, dp(9), p, dp(9));
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0,
                    LinearLayout.LayoutParams.WRAP_CONTENT, 1f);

            LinearLayout info = new LinearLayout(this);
            info.setOrientation(LinearLayout.VERTICAL);
            TextView name = new TextView(this);
            name.setText(s.name);
            name.setTextColor(0xFFE8E9EC);
            name.setTextSize(14);
            name.setSingleLine(true);
            info.addView(name);
            TextView code = new TextView(this);
            code.setText(s.code);
            code.setTextColor(0xFF8D95A3);
            code.setTextSize(11);
            code.setSingleLine(true);
            info.addView(code);
            info.setLayoutParams(lp);
            row.addView(info);

            // 上移 / 下移：调整股票在顶部选项卡中的顺序
            Button up = new Button(this);
            up.setText("↑");
            up.setTextSize(15);
            up.setTextColor(0xFFFFFFFF);
            up.setBackgroundResource(R.drawable.btn_blue);
            up.setMinWidth(0); up.setMinimumWidth(0);
            up.setMinHeight(0); up.setMinimumHeight(0);
            up.setPadding(dp(8), 0, dp(8), 0);
            up.setGravity(android.view.Gravity.CENTER);
            up.setIncludeFontPadding(false);
            LinearLayout.LayoutParams uplp = new LinearLayout.LayoutParams(
                    dp(40), dp(38));
            uplp.gravity = android.view.Gravity.CENTER_VERTICAL;
            uplp.leftMargin = dp(4);
            up.setLayoutParams(uplp);
            up.setEnabled(i > 0);
            up.setAlpha(i > 0 ? 1f : 0.4f);
            up.setOnClickListener(v -> moveStock(idx, idx - 1));
            row.addView(up);

            Button down = new Button(this);
            down.setText("↓");
            down.setTextSize(15);
            down.setTextColor(0xFFFFFFFF);
            down.setBackgroundResource(R.drawable.btn_blue);
            down.setMinWidth(0); down.setMinimumWidth(0);
            down.setMinHeight(0); down.setMinimumHeight(0);
            down.setPadding(dp(8), 0, dp(8), 0);
            down.setGravity(android.view.Gravity.CENTER);
            down.setIncludeFontPadding(false);
            LinearLayout.LayoutParams dnlpl = new LinearLayout.LayoutParams(
                    dp(40), dp(38));
            dnlpl.gravity = android.view.Gravity.CENTER_VERTICAL;
            dnlpl.leftMargin = dp(4);
            down.setLayoutParams(dnlpl);
            down.setEnabled(i < stocks.size() - 1);
            down.setAlpha(i < stocks.size() - 1 ? 1f : 0.4f);
            down.setOnClickListener(v -> moveStock(idx, idx + 1));
            row.addView(down);

            Button del = new Button(this);
            del.setText("删除");
            del.setTextSize(12);
            del.setTextColor(0xFFFFFFFF);
            del.setBackgroundResource(R.drawable.btn_red);
            del.setMinWidth(0);
            del.setMinimumWidth(0);
            del.setMinHeight(0);
            del.setPadding(dp(12), 0, dp(12), 0);
            del.setMinimumHeight(0);
            LinearLayout.LayoutParams dlp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT, dp(38));
            dlp.gravity = android.view.Gravity.CENTER_VERTICAL;
            dlp.leftMargin = dp(4);
            del.setLayoutParams(dlp);
            del.setOnClickListener(v -> {
                stocks.remove(idx);
                if (stocks.isEmpty()) {
                    ConfigStore.Stock d = new ConfigStore.Stock();
                    d.code = "usGOOG.OQ"; d.name = "谷歌C";
                    for (String per : ParamCalc.PERIODS) {
                        Map<String, Boolean> pm = new LinkedHashMap<>();
                        for (String param : ParamCalc.PARAM_NAMES) pm.put(param, true);
                        d.alerts.put(per, pm);
                    }
                    stocks.add(d);
                }
                // 删除同样即时保存并刷新计数
                store.setStocks(stocks);
                notifyConfigChanged();
                renderRows();
                updateCount();
            });
            row.addView(del);
            rows.addView(row);
            LinearLayout gap = new LinearLayout(this);
            gap.setLayoutParams(new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, dp(8)));
            rows.addView(gap);
        }
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }
}
