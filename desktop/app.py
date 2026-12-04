# -*- coding: utf-8 -*-
"""盯盘（桌面版）—— 多股票实时参数监控（对齐安卓版 v0.12）

单列布局 + 顶部选项卡，最多 10 只股票可搜索添加/删除/排序，支持
沪深 A 股（含科创板）、港股、美股。它干三件事：
  1. 每 5 秒拉一次所有股票的实时价（新浪 → 东财 → 腾讯 接力，港股走新浪
     实时源，见 quotes.py），并算 VWAP 三行（实时均价/红均/绿均）；
  2. 日K（腾讯前复权，按换日缓存）→ params 算 19 项参数（日K/周K/月K）；
  3. 参数表按实时价距离排序、实时价居中、空闲 5 秒回中（交互重置），每行【提醒】勾选，
     贴价金色闪烁+响铃。点选项卡或在参数表区域左右滑动切换股票。

参数体系为王斌方法论原创（见 README）。界面规矩：极简、紧凑、不弹告知框；
异常写 data/run.log。窗口全高、水平居中，不可缩放（只能最小化和关闭）。
刷新间隔 5 秒（用户指定）。
"""
import ctypes
import datetime
import os
import queue
import threading
import time
import tkinter as tk
import traceback

import config_store as cfgmod
import autofetch as af             # 每日定点自动拉取的判定（09:30）
import kline as kl
import params as pm
import quotes as qs
import us_session as sess          # 三市场交易时段（us/hk/cn）

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
LOG = os.path.join(DATA, "run.log")
LOG_MAX = 512 * 1024      # 超过 512KB 就轮转成 run.log.old（只留一份），防长期运行膨胀

# ---------------- 外观（与「股票实时监控」同一套，看着是一家人） ----------------
BG = "#1B1D22"
PANEL = "#23262D"
CELL = "#2A2E36"
CELL_ALT = "#252931"
TEXT = "#E8E9EC"
MUTED = "#8D95A3"        # 次要文字
HEAD = "#9BA2AF"         # 表头
LINE = "#383D48"
BTN_BG = "#333844"
BTN_HOVER = "#3E4453"
ACCENT = "#3D7EFF"
UP = "#F0553D"          # 涨 = 红（A股/港股习惯）
DOWN = "#3FBF7F"        # 跌 = 绿
FLAT = "#A8AEB8"
WARN = "#E8A33D"
GOLD = "#F5C542"         # 「提醒」贴近时现价的闪烁色
LIVE_PX_RED = "#FF4B4B"  # 参数表「实时价格」行固定红色（与涨跌无关）
CHECK_BLUE = "#5AA2FF"   # 参数行勾了【提醒】就染蓝
DIM = "#4A505C"          # 占位「—」
NOTICE_BG = "#43371A"
NOTICE_FG = "#F2C46B"
# 实时行配色（对齐安卓版）：当天最高粉、当天最低绿、开盘价/均价黄、红均红、绿均绿
LIVE_PINK = "#FF80AB"
LIVE_GREEN = "#4ADE80"
LIVE_YELLOW = "#FFD54F"
# 实时行「数值」列的常态前景色（多处共用一份，别再复制粘贴改漏）
LIVE_FG = {
    "实时价格": LIVE_PX_RED, "红均": LIVE_PX_RED,
    "绿均": LIVE_GREEN, "实时均价": LIVE_YELLOW,
    "当天最高": LIVE_PINK, "当天最低": LIVE_GREEN,
    "开盘价": LIVE_YELLOW,
}
TAB_ON = "#E0483C"       # 选中的股票选项卡红底（对齐安卓版）
ALERT_ON = "#E0483C"     # 提醒开关打开=红底（对齐安卓版：开红关灰）

WINDOW_TITLE = "盯盘"
MUTEX_NAME = "Dingpan_Desktop_SingleInstance"
_MUTEX_HANDLE = None          # 故意持有到进程结束 —— 句柄一被回收，锁就没了

FAMILY = "Microsoft YaHei UI"

# 界面缩放（2026-10-16 用户要求「文字放大一倍，界面相应调整」）：
#   字号 × FONT_MULT；行高/列宽/间距 × LAYOUT_MULT。
# 关键：字号**不**再手动乘系统 DPI 因子（scale）—— 进程已 DPI-aware，
# Tk 的 point 字号会自动按系统显示缩放放大（125% 下放大 1.25 倍，恰好 == scale），
# 所以字体和布局同步跟随 DPI、比例恒定；若再手动乘 scale 会变成双重放大。
FONT_MULT = 1.6
LAYOUT_MULT = 1.3

# 「提醒」开关响铃/闪烁的默认阈值（2026-10-22 用户要求）：现价距压力/支撑
# 0.2% 以内算「贴近」，提醒态 5 秒响一次；实时股价与被接近的目标价
# 1 秒闪一次金色（文字不消失）。比例可在主窗口顶行【接近%】里改。
ALERT_NEAR_PCT = 0.002


# ============================================================ 小工具
def enable_dpi_awareness():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def dpi_scale():
    try:
        v = ctypes.windll.shcore.GetScaleFactorForDevice(0)
        if v:
            return v / 100.0
    except Exception:
        pass
    try:
        hdc = ctypes.windll.user32.GetDC(0)
        try:
            dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)
        finally:
            ctypes.windll.user32.ReleaseDC(0, hdc)   # ReleaseDC(hWnd, hdc)：漏了 hWnd 会漏掉句柄
        if dpi:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def work_area():
    """Windows 工作区矩形 (x, y, w, h)（不含任务栏）；拿不到返回 None。"""
    class _RECT(ctypes.Structure):
        _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long),
                    ("r", ctypes.c_long), ("b", ctypes.c_long)]
    try:
        rc = _RECT()
        # SPI_GETWORKAREA = 0x0030（DPI-aware 进程拿到的是物理像素）
        if ctypes.windll.user32.SystemParametersInfoW(
                0x0030, 0, ctypes.byref(rc), 0):
            return rc.l, rc.t, rc.r - rc.l, rc.b - rc.t
    except Exception:
        pass
    return None


def single_instance():
    """已经开着一个就不再开第二个（两个程序会互相盖配置）。

    双保险：① FindWindowW 查已有窗口标题（最可靠，跨 Python 解释器）；
    ② 内核 Mutex 兜底。任一命中即视为已有实例。
    """
    global _MUTEX_HANDLE
    # ① 先看有没有同标题的窗口开着
    try:
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.FindWindowW.restype = ctypes.c_void_p
        if u.FindWindowW(None, WINDOW_TITLE):
            return None, False
    except Exception:
        pass
    # ② Mutex 兜底（CreateMutexW 后立即用 GetLastError 判断）
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ctypes.set_last_error(0)                       # 先清零，避免旧值干扰
        k32.CreateMutexW.restype = ctypes.c_void_p
        _MUTEX_HANDLE = k32.CreateMutexW(None, False, MUTEX_NAME)
        already = (ctypes.get_last_error() == 183)     # ERROR_ALREADY_EXISTS
        return _MUTEX_HANDLE, not already
    except Exception:
        return None, True


# ---- 界面通知总线（2026-12-01 用户要求：所有提示/错误都显示到参数表下方）----
# App.__init__ 里把 _UI_Q 设为 self.q；任意线程都能安全 put，主线程 _drain
# 取出后写进参数表下方的提示条。窗口没建好时 _UI_Q 为 None，只写日志不报错。
_UI_Q = None


def ui_notify(text, sec=8.0):
    """把一条提示（含错误）投递到主界面提示条。任意线程可调用。

    长文本（如完整 traceback）截断到 180 字符：完整内容仍完整写在 run.log，
    提示条只给个开头，免得撑高提示条把参数表挤没。
    """
    q = _UI_Q
    if q is None or not text:
        return
    s = str(text)
    if len(s) > 180:
        s = s[:180] + " …（详见 data/run.log）"
    try:
        q.put({"ui_note": s, "ui_sec": float(sec)})
    except Exception:
        pass


def log(msg):
    """写 data/run.log，并把错误同步到参数表下方的提示条。

    消息里的换行压成空格（2026-11-30 对抗审查：异常文本可能带换行，直接
    拼接会让一条日志变成多行，伪造日志结构）。
    """
    flat = " ".join(str(msg).splitlines()) or str(msg)
    try:
        os.makedirs(DATA, exist_ok=True)
        if os.path.exists(LOG) and os.path.getsize(LOG) > LOG_MAX:
            os.replace(LOG, LOG + ".old")   # 原子轮转，旧日志只留最近一份
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {flat}\n")
    except Exception:
        pass
    # 错误不再只躺在日志文件里：同时送到界面提示条（带持续时间防被行情帧冲掉）。
    ui_notify(flat)


def color_of(chg):
    if chg is None:
        return FLAT
    if chg > 0:
        return UP
    if chg < 0:
        return DOWN
    return FLAT


def fmt(v, nd=3, dash="—"):
    if v is None:
        return dash
    return f"{v:.{nd}f}"


_MISSING = object()      # 控件状态缓存哨兵：从未设置过的选项


class ParamPanel(tk.Frame):
    """日K/周K/月K 参数混排成一张「总参数表」，四个实时值同列参与排序。

    2026-11-24 用户第 3 轮：
      · 三周期 19 项 = 57 行 + 4 个实时值，按数值从高到低排成一张总表；
      · 顶部【日K】【周K】【月K】三个按钮各自开关该周期是否显示；
      · 实时价格 / 当天最高 / 当天最低 / 开盘价 的数值与参数共用「数值」列；
      · 最右「涨跌幅」= (该行值 − 昨收)/昨收，红涨绿跌。
    2026-11-24 第 5 轮：每行末尾恢复【提醒】勾选框（原「股票实时监控」
    参数表的那一套）——勾上染蓝、只有勾上的档位才高亮响铃；没勾照样显示
    压/支，只是不提醒。实时值行没有勾选框（现价不是参数）。
    """

    HEADS = ("参数", "数值", "涨跌幅", "提醒")
    # 2026-12-01 用户要求（只改宽度、高度不动）：参数列减 3、数值列减 2、
    # 提醒列减 2；涨跌幅列不变。表头与每行共用，勾选框仍正对「提醒」。
    COL_W = (5, 5, 7, 3)
    # 四列不再 weight=1 等宽均分（那样 COL_W 字符数被均分吃掉、不起作用）。
    # 按目标像素宽分配：参数/数值/提醒各比原均分(约182px)减 3/2/2 个「字符」
    # （单字符≈13px），省出的横向空间归未减的涨跌幅列；总宽不变、与表头对齐。
    COL_WEIGHT = (143, 156, 273, 156)
    VISIBLE_ROWS = 19      # 2026-12-01 用户要求：一屏最多 19 行，实时价居中（第10行）
    CENTER_MS = 5000       # 2026-12-01：空闲 5 秒回中，滚轮/点勾选框会重置倒计时
    # (行名, 快照键)；快照键前面加 ul_ 存于 worker 的 snaps[u]
    # VWAP 三行（实时均价/红均/绿均）对齐安卓版；无值（美股/指数）时自动隐藏
    LIVE = (("实时价格", "price"), ("实时均价", "avg"), ("红均", "avgRed"),
            ("绿均", "avgGreen"), ("当天最高", "high"),
            ("当天最低", "low"), ("开盘价", "open"))

    def __init__(self, master, scale, fontfn, on_alert_change=None):
        super().__init__(master, bg=BG)
        self.scale = scale
        self.fontfn = fontfn
        self.on_alert_change = on_alert_change   # App：改一格就地存盘
        self.cells = {}          # 显示名 -> {"参数","数值","涨跌幅": Label}
        self.alert_vars = {}     # (周期, 参数名) -> BooleanVar
        self.items = []
        self._order_keys = None
        self._wid_state = {}     # 控件 -> 最近一次 configure 的选项（跳过无变化的 Tk 调用）
        self._alert_flash = False        # 到价金色相位：参数表里的文字跟着闪
        self._flash_targets = set()      # 被接近的那几行 (周期, 参数名)
        self.period_on = {p: True for p in pm.PERIODS}

        pad = max(2, int(round(2 * scale * LAYOUT_MULT)))
        self._pad = pad          # 表头与数据行共用，保证四列一一对齐
        # 第 3 列（提醒）统一像素宽基准：勾选框自带选择方块、比同 width 的
        # 空标签宽，表头「提醒」又是常规标签——三种控件请求宽度不同，多余的
        # 宽度会被 weight 列吸收，列宽不齐居中文本就错位（2026-11-24
        # 用户反馈实时 4 行涨跌幅/数值没对齐其他参数）。minsize 要含格子两侧
        # padx（列宽 = max(minsize, 控件请求宽+2*padx)），不然勾选框行仍会
        # 撑宽 2*pad，残余错位。取三种控件实测请求宽的最大值 + 2*pad。
        _p_cb = tk.Checkbutton(self, width=self.COL_W[3], bd=0,
                               highlightthickness=0)
        _p_lb = tk.Label(self, text="", width=self.COL_W[3])
        _p_hd = tk.Label(self, text="提醒", font=fontfn(8),
                         width=self.COL_W[3])
        self._col3_px = max(_p_cb.winfo_reqwidth(), _p_lb.winfo_reqwidth(),
                            _p_hd.winfo_reqwidth()) + 2 * pad
        for _p in (_p_cb, _p_lb, _p_hd):
            _p.destroy()
        f = fontfn(8)
        fb = fontfn(9, True)
        top = tk.Frame(self, bg=BG)
        top.grid(row=0, column=0, columnspan=len(self.HEADS), sticky="ew",
                 pady=(0, pad))
        tk.Label(top, text="总参数表", bg=BG, fg=HEAD, font=fb).pack(
            side="left", padx=(0, pad * 2))
        self.period_btns = {}
        for p in pm.PERIODS:
            b = tk.Button(top, text=p, font=fontfn(8, True), bd=0,
                          padx=pad * 2, pady=1, cursor="hand2",
                          command=lambda pp=p: self._toggle_period(pp))
            b.pack(side="left", padx=(0, pad))
            self.period_btns[p] = b
        # 【全选/全不选】：只管参数表这 57 个提醒勾选框（与原项目同口径）
        self.btn_all = tk.Button(top, text="全选", font=fontfn(8, True), bd=0,
                                 padx=pad * 2, pady=1, cursor="hand2",
                                 command=self._toggle_all)
        self.btn_all.pack(side="left", padx=(pad, 0))
        self._paint_period_btns()
        for ci, h in enumerate(self.HEADS):
            # 2026-12-01 用户要求：表头「参数」也居中（与其它三列一致），
            # 数据行参数名改右对齐贴第二列，减少两列间的视觉留白。
            tk.Label(self, text=h, bg=PANEL, fg=HEAD, font=f,
                     width=self.COL_W[ci], anchor="center").grid(
                         row=1, column=ci, sticky="ew", padx=pad, pady=pad)
        for ci in range(len(self.HEADS)):
            self.grid_columnconfigure(
                ci, weight=self.COL_WEIGHT[ci],
                minsize=self._col3_px if ci == 3 else 0)
        self.grid_rowconfigure(2, weight=1)

        body = tk.Frame(self, bg=BG)
        body.grid(row=2, column=0, columnspan=len(self.HEADS), sticky="nsew")
        # 60 行一屏装不下，参数表自己带一块可滚轮区域（两只各滚各的）。
        # 2026-11-24 用户要求加大显示空间：由原来最多 560 设计 px / 半屏
        # 放大到 1100 设计 px / 八成屏高，一屏能看到约 40 行（原来约 20 行）。
        # 2026-12-01 用户要求：一屏固定 19 行（奇数 → 现价正好居中）。
        # 行高由 fontfn(8) 决定，用临时 Label 实测（构造时窗口未映射，
        # winfo_height 返回 1，不能用；Label 请求高度此时是准的）。
        _probe_lb = tk.Label(self, text="测", font=fontfn(8))
        _row_px = _probe_lb.winfo_reqheight()
        _probe_lb.destroy()
        self._row_px = _row_px
        h = int(round(_row_px * self.VISIBLE_ROWS))
        self._view_h = h
        self.canvas = tk.Canvas(body, bg=BG, highlightthickness=0, bd=0,
                                height=h)
        # 2026-12-01：高度固定为 19 行（由构造末尾按实测行高设定），
        # 不能 expand 否则被父容器撑满、行数随窗口高变化。
        self.canvas.pack(fill="x")
        self.list = tk.Frame(self.canvas, bg=BG)
        self.list.grid_columnconfigure(0, weight=1)  # 行框铺满画布宽 → 四列才对得齐表头
        self._win = self.canvas.create_window(
            (0, 0), window=self.list, anchor="nw")
        self.list.bind("<Configure>", self._on_list_cfg)
        self.canvas.bind("<Configure>", self._on_canvas_cfg)
        self._bind_row_wheel(self.canvas)
        self._bind_row_wheel(self.list)

        idx = 0
        for p in pm.PERIODS:
            for name in pm.PARAM_NAMES:
                self.items.append(self._mk_item(idx, p, name,
                                                f"{p}{name}", False, None))
                idx += 1
        for label, key in self.LIVE:
            self.items.append(self._mk_item(idx, "实时", label, label,
                                            True, key))
            idx += 1
        self._regrid(self._sorted_items())
        # 空闲 CENTER_MS 后把实时价拉回视口中间；每次交互（滚轮/点勾选框）
        # 都重置倒计时，用户边滚边点选项时不会被强行拉回（2026-12-01 要求）。
        self._center_job = None
        self._arm_center()

    def _arm_center(self):
        """(重新)启动回中倒计时：空闲 CENTER_MS 后才回中。

        每次用户交互调一次——取消旧定时器、重新计时（防抖）。窗口销毁后
        after_cancel 会抛 TclError，吞掉即可。
        """
        try:
            if self._center_job is not None:
                self.after_cancel(self._center_job)
        except tk.TclError:
            pass
        try:
            self._center_job = self.after(self.CENTER_MS, self._center_fire)
        except tk.TclError:
            self._center_job = None

    def _cfg(self, w, **opts):
        """只在选项真的变化时才调用 Tk configure。

        一帧 64 行 × 2 列就是上百次 Tcl 调用；数值没变时这些调用全是
        白费。缓存每个控件最近一次写入的 text/fg/bg，直接跳过重复写。
        """
        st = self._wid_state.get(w)
        if st is None:
            st = {}
            self._wid_state[w] = st
        changes = {}
        for k, v in opts.items():
            if st.get(k, _MISSING) != v:
                changes[k] = v
        if not changes:
            return
        try:
            w.configure(**changes)
        except tk.TclError:
            return
        st.update(changes)

    def _center_fire(self):
        """倒计时到点：回中一次；不再自动续接，下次交互才重新计时。"""
        self._center_job = None
        try:
            if self.winfo_exists():
                self._center_live_price()
        except tk.TclError:
            return

    # ---------- 三周期显示开关 ----------
    def _paint_period_btns(self):
        for p, b in self.period_btns.items():
            on = self.period_on[p]
            b.configure(bg=ACCENT if on else BTN_BG,
                        fg="#FFFFFF" if on else TEXT,
                        activebackground=ACCENT if on else BTN_HOVER,
                        activeforeground="#FFFFFF",
                        relief="sunken" if on else "raised")

    def _toggle_period(self, p):
        self.period_on[p] = not self.period_on[p]
        self._paint_period_btns()
        self._regrid(self._sorted_items())

    # ---------- 参数表提醒开关（原股票监控项目那一套） ----------
    def set_alerts(self, alerts):
        """从配置初始化 57 个勾选框；没存过一律默认全开。"""
        for it in self.items:
            v = it.get("alert_var")
            if v is None:
                continue
            on = bool((alerts or {}).get(it["period"], {}).get(it["name"], True))
            v.set(on)
            it["alert_on"] = on
        self.paint_alerts()
        self._sync_all_btn()

    def set_alert_flash(self, on, targets=None):
        """到价金色相位：参数表里「实时价格」+「被接近的目标价」那一行闪金。

        targets 是 (周期, 参数名) 的集合 —— 用户 2026-11-24 复核时明确：
        要变色的是**参数表中的文字**，不是正股头那几个小字。文字常显，只
        换颜色；相位回去后由 paint_alerts 恢复到蓝色/红色/白色的常态配色。
        """
        on = bool(on)
        targets = set(targets or ())
        if self._alert_flash == on and self._flash_targets == targets:
            return
        self._alert_flash = on
        self._flash_targets = targets
        self.paint_alerts()

    def paint_alerts(self):
        """常态：勾上染蓝 / 未勾白字 / 实时价红；到价相位：目标行与现价行染金。

        金色优先级最高，但只动 fg，文字一个不少；离开相位立刻按常态配色
        恢复，原来的勾选蓝、现价红都不丢。颜色没变就不碰 Tk。
        """
        for it in self.items:
            cs = it["cells"]
            if it["live"]:
                if it["label"] == "实时价格":
                    fg = GOLD if self._alert_flash else LIVE_PX_RED
                    self._cfg(cs["参数"], fg=fg)
                    if it.get("val_text", "—") != "—":
                        self._cfg(cs["数值"], fg=fg)
                continue
            on = bool(it.get("alert_on", True))
            flash = (self._alert_flash
                     and (it["period"], it["name"]) in self._flash_targets)
            txt = it.get("val_text", "—")
            base_n = CHECK_BLUE if on else TEXT
            base_v = (CHECK_BLUE if on and txt != "—" else
                      (DIM if txt == "—" else TEXT))
            self._cfg(cs["参数"], fg=GOLD if flash else base_n)
            self._cfg(cs["数值"], fg=GOLD if flash else base_v)

    def _on_alert_click(self, item=None):
        """点单个提醒勾选框：重置回中倒计时，再照常落盘。"""
        self._arm_center()
        if item is not None and item.get("alert_var") is not None:
            item["alert_on"] = bool(item["alert_var"].get())
        else:
            for it in self.items:
                if it.get("alert_var") is not None:
                    it["alert_on"] = bool(it["alert_var"].get())
        self._alerts_changed()

    def _alerts_changed(self):
        self.paint_alerts()
        self._sync_all_btn()
        if self.on_alert_change:
            self.on_alert_change()

    def set_all(self, on):
        for it in self.items:
            v = it.get("alert_var")
            if v is None:
                continue
            v.set(bool(on))
            it["alert_on"] = bool(on)
        self.paint_alerts()
        self._sync_all_btn()
        if self.on_alert_change:
            self.on_alert_change()

    def _toggle_all(self):
        self._arm_center()          # 点全选/全不选同样重置回中倒计时
        vs = [it["alert_on"] for it in self.items
              if it.get("alert_var") is not None]
        self.set_all(not all(vs))

    def _sync_all_btn(self):
        vs = [it.get("alert_on", True) for it in self.items
              if it.get("alert_var") is not None]
        all_on = bool(vs) and all(vs)
        self.btn_all.configure(text="全不选" if all_on else "全选")

    # ---------- 参数表自身的滚轮 ----------
    def _on_list_cfg(self, _e=None):
        try:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        except tk.TclError:
            pass

    def _on_canvas_cfg(self, e):
        try:
            self.canvas.itemconfigure(self._win, width=e.width)
        except tk.TclError:
            pass
        # 窗口被拉伸/缩放 → 可视高度变了 → 现价上下能放的档位数跟着重算
        if getattr(e, "height", 0) > 1 and abs(e.height - self._view_h) >= 2:
            self._view_h = e.height
            if self.items:
                self._regrid(self._sorted_items())

    def _on_wheel(self, e, up=None):
        # yview_scroll(number) 正数=往内容下方看、负数=往上方看。
        # 2026-12-01 修复：Windows MouseWheel 的 delta>0 是「上滚」，应当
        # 往上看（给负数），原代码取 d=-1 再取反成 +3，方向整体颠倒——
        # 下滚跑到顶、上滚跑到底。现与 X11 Button-4(上)/Button-5(下) 统一：
        # up=1 上滚→d=1→-3 往上看；up=-1 下滚→d=-1→+3 往下看。
        d = up if up is not None else (1 if getattr(e, "delta", 0) > 0 else -1)
        self.canvas.yview_scroll(-d * 3, "units")
        self._arm_center()          # 每滚一次都重置回中倒计时
        return "break"

    def _bind_row_wheel(self, w):
        w.bind("<MouseWheel>", self._on_wheel)
        w.bind("<Button-4>", lambda e: self._on_wheel(e, 1))
        w.bind("<Button-5>", lambda e: self._on_wheel(e, -1))

    def _mk_item(self, idx, period, name, label, live, key):
        # 行框一律 BG：列间「隔离」就是 padx 缝隙透出行框底色——实时行原来
        # 行框与格子同为 CELL_ALT，缝隙同色，列粘成一片（2026-11-25 用户
        # 截图反馈）。格子保留 CELL_ALT 高亮带，只把缝隙染回深色。
        fr = tk.Frame(self.list, bg=BG)
        fr.grid(row=idx, column=0, sticky="ew")
        # 实时行配色对齐安卓版：现价/红均红、绿均绿、均价/开盘黄、最高粉、最低绿
        if live:
            name_fg = LIVE_FG.get(name, GOLD)
        else:
            name_fg = TEXT
        # 行内也用和表头一样的四列 grid（列宽/权重/padx 全部共用），
        # 不然勾选框靠 side="right" 吸附，会跟表头的「提醒」差出半列。
        # 第 3 列（提醒）锁等宽：参数行放勾选框、实时行放空占位标签，两者
        # 请求宽度不同，列宽不齐居中文本就错位（2026-11-24 实时 4 行没对齐）。
        # 四列按 COL_WEIGHT 分配（2026-12-01 减宽）：表头与行同一套权重才对齐。
        for ci in range(len(self.HEADS)):
            fr.grid_columnconfigure(
                ci, weight=self.COL_WEIGHT[ci],
                minsize=self._col3_px if ci == 3 else 0)
        # 参数名统一用常规字体：粗体的字符宽度比常规宽（同为 width=11 时
        # 实测 127px vs 116px），会把实时行的数值/涨跌幅整体右推一列，
        # 看起来「没和其他参数对齐」。实时行靠颜色（红/金）区分即可。
        # 2026-12-01 用户要求：参数名居中（右对齐看着不舒服）；
        # sticky="ew" 让灰底铺满整列（原 sticky="w" 只占文字宽，右侧露深底
        # 造成空隙），与表头第一列的铺满对齐一致。
        lb_n = tk.Label(fr, text=label, bg=CELL_ALT if live else PANEL,
                        fg=name_fg, font=self.fontfn(8),
                        width=self.COL_W[0], anchor="center")
        lb_v = tk.Label(fr, text="—", bg=CELL_ALT if live else CELL,
                        fg=DIM, font=self.fontfn(8), width=self.COL_W[1],
                        anchor="center")
        lb_p = tk.Label(fr, text="—", bg=CELL_ALT if live else CELL,
                        fg=DIM, font=self.fontfn(8), width=self.COL_W[2],
                        anchor="center")
        lb_n.grid(row=0, column=0, sticky="ew", padx=self._pad)
        lb_v.grid(row=0, column=1, sticky="ew", padx=self._pad)
        lb_p.grid(row=0, column=2, sticky="ew", padx=self._pad)
        alert_var = cb = None
        if live:
            # 实时价/高/低不是参数，没有「参不参与提醒」可言；同宽占位对齐
            ph = tk.Label(fr, text="", bg=CELL_ALT, width=self.COL_W[3])
            ph.grid(row=0, column=3, sticky="ew", padx=self._pad)
        else:
            alert_var = tk.BooleanVar(value=True)
            cb = tk.Checkbutton(fr, variable=alert_var, bg=PANEL,
                                activebackground=PANEL, selectcolor=CELL,
                                fg=TEXT, bd=0, highlightthickness=0,
                                cursor="hand2", anchor="center",
                                width=self.COL_W[3])
            cb.grid(row=0, column=3, sticky="ew", padx=self._pad)
            self.alert_vars[(period, name)] = alert_var
        for w in (fr, lb_n, lb_v, lb_p, cb):
            if w is not None:
                self._bind_row_wheel(w)
        item = {"idx": idx, "period": period, "name": name, "label": label,
                "live": live, "key": key, "value": None, "frame": fr,
                "alert_var": alert_var, "alert_on": True, "cb": cb,
                "val_text": "—", "pct_text": "—",
                "cells": {"参数": lb_n, "数值": lb_v, "涨跌幅": lb_p}}
        if cb is not None:
            cb.configure(command=lambda it=item: self._on_alert_click(it))
        self.cells[label] = item["cells"]
        return item

    def _sorted_items(self):
        """照原项目 _SortedPanel._items：空参数不进排序，其余全部按值降序。

        · 周期关掉的参数不出来；
        · 算不出值的参数（空项）不出来 —— 没东西可勾，摆着只是干扰；
        · 四行实时数据始终保留作参照（即使暂时无值也显示 —）。
        """
        shown = []
        for it in self.items:
            if not it["live"] and not self.period_on.get(it["period"]):
                continue
            if not it["live"] and it["value"] is None:
                continue
            # VWAP 三行（均价/红均/绿均）无值时隐藏（美股/指数取不到成交额量）
            if it["live"] and it["key"] in ("avg", "avgRed", "avgGreen") \
                    and it["value"] is None:
                continue
            shown.append(it)
        return sorted(shown, key=lambda it: (
            it["value"] is not None,
            it["value"] if it["value"] is not None else 0.0,
            -it["idx"]), reverse=True)

    def _regrid(self, order, recenter=True):
        """全部行都 grid 出来（原项目口径），不 grid_forget 任何有效行。

        recenter=False 用于每帧行情刷新：数字原地变、行序没变时不重定位，
        免得用户滚轮翻看时被拽回（原项目 set_price 也是这个口径；回中交给
        空闲 5 秒定时器）。
        """
        keys = tuple(it["idx"] for it in order)
        if keys == self._order_keys:
            if recenter:
                self._center_live_price()
            return
        for i, it in enumerate(order):
            it["frame"].grid(row=i, column=0, sticky="ew")
        shown = set(keys)
        for it in self.items:
            if it["idx"] not in shown:
                it["frame"].grid_forget()
        self._order_keys = keys
        self._on_list_cfg()
        # 行序变了（现价穿档/切周期）必回中，让高低段重新落在视口中间
        self._center_live_price()

    def _center_live_price(self, view_h=None):
        """装得下全显示（回顶），装不下把「实时价格」那一行滚到视口正中。

        2026-12-01 用户要求：一屏固定 19 行（奇数），实时价格行正好是视口
        第 10 行——它上面 9 行、下面 9 行，即 yview 把现价行放在正中。
        行本身一个不少地建出来了；这里只动 yview（滚动位置）。
        view_h 显式传入时用它当可视高度（测试模拟缩放用）。
        """
        try:
            order = self._sorted_items()
            price = next((it for it in order if it["label"] == "实时价格"), None)
            if price is None:
                return
            ch = view_h if view_h and view_h > 1 else self._view_h
            if ch <= 1:
                ch = self.canvas.winfo_height()
            n = len(order)
            # 行高直接用构造时实测值，不再 update_idletasks + bbox 现算：
            # 那两次 Tk 布局刷新在启动/每次回中都白等，实测占启动 0.2 秒。
            row_h = getattr(self, "_row_px", 0) or 1
            total_h = row_h * n
            visible = max(1, min(n, int(ch // row_h))) if ch > 1 else min(n, 20)
            if total_h <= ch:            # 一屏装得下 → 全部可见，回顶部
                self.canvas.yview_moveto(0.0)
                return
            # 装不下 → 实时价格行落在视口正中（上面 (visible-1)/2 行）
            mid = float(order.index(price))
            top = mid - (visible - 1) / 2.0
            top = max(0, min(top, n - visible))
            self.canvas.yview_moveto(top / n)
        except (tk.TclError, ValueError, TypeError, ZeroDivisionError):
            pass

    def update(self, snap, quote):
        """57 行周期参数 + 7 行实时值一起排序；每帧只改变化的控件。"""
        q = quote or {}
        # 昨收：优先行情源直接给的 prev；没有时用「现价 /(1+涨跌幅)」倒推
        prev = q.get("ul_prev")
        if prev is None:
            prev = q.get("prev")
        if prev is None:
            S0 = q.get("ul_price")
            chg0 = q.get("ul_chg")
            if S0 and chg0 is not None and chg0 > -1:
                prev = S0 / (1 + chg0)
        try:
            prev = float(prev) if prev is not None else None
        except (TypeError, ValueError):
            prev = None
        if prev is not None and prev <= 0:
            prev = None

        for it in self.items:
            if it["live"]:
                v = q.get("ul_" + it["key"])
                if v is None:
                    v = q.get("S") if it["key"] == "price" else q.get(it["key"])
            else:
                v = pm.pick_value(snap, it["period"], it["name"])
            it["value"] = v
            cs = it["cells"]
            # 实时行数值配色对齐安卓版；到价金色相位时现价行跟正股大字一起闪金
            is_live_px = it["label"] == "实时价格"
            live_fg = LIVE_FG.get(it["label"], TEXT) if it["live"] else TEXT
            val_fg = (GOLD if (is_live_px and self._alert_flash)
                      else live_fg if v is not None else DIM)
            val_txt = fmt(v, 2)
            it["val_text"] = val_txt
            self._cfg(cs["数值"], text=val_txt, fg=val_fg)
            pct = ((v - prev) / prev * 100.0
                   if (v is not None and prev and float(v) > 0) else None)
            # 涨跌幅仍按红涨绿跌着色（它是幅度，不是价格本身）
            pct_txt = f"{pct:+.2f}%" if pct is not None else "—"
            it["pct_text"] = pct_txt
            self._cfg(cs["涨跌幅"],
                      text=pct_txt,
                      fg=color_of(pct / 100.0) if pct is not None else DIM)
        # 每帧只改数字；行序没变就不重定位视口（用户滚轮翻看不被拽回），
        # 现价穿档时 _regrid 内部会回中（高低段居中），另有空闲 5 秒定时器兜底
        self._regrid(self._sorted_items(), recenter=False)
        self.paint_alerts()   # 数值补齐/缺项变化时，蓝色勾选项跟着刷新

# ============================================================ 主程序
class App:
    def __init__(self, root):
        self.root = root
        self.cfg = cfgmod.load()
        self.scale = dpi_scale()
        self.q = queue.Queue()
        global _UI_Q
        _UI_Q = self.q          # 让 log()/ui_notify() 能把错误送进界面提示条
        cfgmod.UI_NOTIFY = ui_notify   # 配置读/写失败也送到提示条
        self.stop = threading.Event()
        self.refresh_evt = threading.Event()   # 手动【刷新数据】的旗子
        self.refreshing = False
        self.params_evt = threading.Event()    # 【重算】全量 force 重拉日K（手动刷新/定时）
        # 2026-12-01：新增股票只补拉新股、走缓存优先，不 force 全部（否则
        # 已有股票也被强制联网、最长 12 秒×N，界面干等）。与 params_evt 分流，
        # 避免一次新增拖慢全部。
        self.params_soft_evt = threading.Event()   # 【软补拉】缓存优先
        self.params_snaps = {}                 # u -> 参数快照（pm.compute_all）
        self.params_errs = {}
        self._auto_try_kline = None
        self.last = None
        self.top_on = False
        self._flash_text = None
        self._flash_until = 0.0
        self._flash_seq = 0
        self._flash_job = None
        # 提醒（贴价闪烁 + 响铃）状态
        self.alert_on = False
        self.alert_near_pct = float(self.cfg.get("alert_near_pct", ALERT_NEAR_PCT))
        self._alert_near = {}        # u -> 当前是否贴近
        self._alert_side = {}        # u -> 被接近的档位侧（res/sup，取更近的）
        self._alert_target = {}      # u -> 被接近那行的 (周期, 参数名)
        self._blink_on = False       # 金色闪相位（提醒态 500ms 翻转 = 1 秒一闪）
        self._alert_last_beep = 0.0
        self._mid_text = {}          # u -> 现价小字文本
        self._mid_fg = {}            # u -> 现价小字常态颜色
        self._px_fg = {}             # u -> 头部现价大字常态色
        self._lvl_fg = {}            # u -> 压/支小字的常态颜色
        # 每只股票的日K拉取时刻（08:30 自动拉取的判据，按股票各记各的）
        self.kline_pull_at = {qs.short_code(st["code"]): kl.pull_time(st["code"])
                              for st in self.cfg["stocks"]}

        root.title(WINDOW_TITLE)
        root.configure(bg=BG)
        # 主窗口锁定（2026-11-25 用户要求）：宽度 = 内容最小需求宽（尽量小）、
        # 全高、居中；不可缩放/改大小，标题栏只留「最小化」和「关闭」。
        root.resizable(False, False)
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._params_worker, daemon=True).start()
        root.after(120, self._drain)
        root.after(500, self._alert_loop)   # 提醒心跳：响铃节流 + 现价闪烁相位

    # ---------------- 尺寸/字体 ----------------
    def px(self, size, bold=False):
        return (FAMILY, max(7, int(round(size * FONT_MULT))),
                "bold" if bold else "normal")

    def sp(self, v):
        return int(round(v * self.scale * LAYOUT_MULT))

    def stocks(self):
        return list(self.cfg.get("stocks") or [])

    def u_of(self, st):
        return qs.short_code(st["code"])

    def _fit_name(self, name):
        """股票名完整显示 + ▾；宽度由固定宽度容器裁剪，超出部分自然不显示。"""
        return str(name or "") + "  ▾"

    # ---------------- 界面 ----------------
    def _build(self):
        # root 走 grid：控制行 / 选项卡 / 主区 / 提示条，主区撑满
        self.root.rowconfigure(2, weight=1)
        self.root.columnconfigure(0, weight=1)
        self.current = -1         # 当前显示的股票下标（-1 = 尚未显示）
        self.blocks = []

        # ---- 控制行：刷新 / 接近% / 间隔 / 提醒 / 设置 / 置顶，全部靠左 ----
        # （2026-12-01 用户要求：去掉「盯盘」二字，右侧按钮全部移到最左边）
        ctl = tk.Frame(self.root, bg=BG)
        ctl.grid(row=0, column=0, sticky="ew",
                 padx=self.sp(12), pady=(self.sp(10), 0))
        self.var_alert_pct = tk.StringVar(
            value=f"{float(self.cfg.get('alert_near_pct', ALERT_NEAR_PCT)) * 100:g}")
        self.var_alert_hold = tk.StringVar(value=str(self.cfg.get("alert_hold", 5)))
        self.btn_fetch = self._mk_btn(ctl, "刷新", self._do_refresh, accent=True)
        self.e_hold = self._mk_entry(ctl, self.var_alert_hold, width=4)
        self.lbl_hold = self._mk_label(ctl, "间隔")
        self.e_pct = self._mk_entry(ctl, self.var_alert_pct, width=5)
        self.lbl_pct = self._mk_label(ctl, "接近")
        self.btn_alert = self._mk_toggle(ctl, "提醒", self._toggle_alert)
        self.btn_settings = self._mk_btn(ctl, "设置", self._open_settings)
        self.btn_top = self._mk_toggle(ctl, "置顶", self._toggle_top)
        # 2026-12-01 用户要求：% 放到 0.2 录入框后、间隔值后加「秒」
        self.lbl_pct_unit = tk.Label(ctl, text="%", bg=BG, fg=MUTED,
                                     font=self.px(9))
        self.lbl_hold_unit = tk.Label(ctl, text="秒", bg=BG, fg=MUTED,
                                      font=self.px(9))
        for e in (self.e_pct, self.e_hold):
            e.bind("<Return>", lambda ev: self._apply_alert_cfg())
            e.bind("<FocusOut>", lambda ev: self._apply_alert_cfg())
        # 先全部撤下再按视觉顺序靠左 pack（确保控件建好顺序不影响排列）
        for w in (self.btn_fetch, self.lbl_pct, self.e_pct, self.lbl_pct_unit,
                  self.lbl_hold, self.e_hold, self.lbl_hold_unit,
                  self.btn_alert, self.btn_settings, self.btn_top):
            w.pack_forget()
        self.btn_settings.pack(side="left")
        self.btn_fetch.pack(side="left", padx=(self.sp(6), 0))
        self.lbl_pct.pack(side="left", padx=(self.sp(10), self.sp(4)))
        self.e_pct.pack(side="left", ipady=self.sp(2))
        self.lbl_pct_unit.pack(side="left", padx=(self.sp(2), 0))
        self.lbl_hold.pack(side="left", padx=(self.sp(8), self.sp(4)))
        self.e_hold.pack(side="left", ipady=self.sp(2))
        self.lbl_hold_unit.pack(side="left", padx=(self.sp(2), 0))
        self.btn_alert.pack(side="left", padx=(self.sp(8), 0))
        self.btn_top.pack(side="left", padx=(self.sp(6), 0))

        # ---- 表头行：当前 1 只股票 + 右边两个左右切换键 ----
        # 宽度固定，不再像原来 10 个选项卡那样随股票数量把窗口撑宽。
        self.tab_bar = tk.Frame(self.root, bg=BG)
        self.tab_bar.grid(row=1, column=0, sticky="ew",
                          padx=self.sp(12), pady=(self.sp(6), 0))

        # ---- 主区：单列，一次只显示当前股票 = 正股头 + 总参数表 ----
        # 2026-12-01 对抗审查：N 只股票各建一张 64 行参数表是纯冗余——
        # 同屏永远只见 1 张。改成 1 张共享参数表 + N 个轻量股票头，
        # 启动/切换只渲染当前股票，10 只股票时 UI 构建从约 2 秒降到约 0.2 秒。
        main = tk.Frame(self.root, bg=BG)
        main.grid(row=2, column=0, sticky="nsew")
        main.rowconfigure(1, weight=1)
        main.columnconfigure(0, weight=1)
        self.main_area = main
        self.head_slot = tk.Frame(main, bg=BG)
        self.head_slot.grid(row=0, column=0, sticky="ew")
        self.panel_host = tk.Frame(main, bg=BG)
        self.panel_host.grid(row=1, column=0, sticky="nsew")
        self.panel = None                 # 共享参数表（_build_blocks 里创建一次）
        self._build_blocks()
        self._build_tabs()

        # ---- 提示条（2026-12-01 用户要求：所有提示/错误都显示到参数表下面）----
        # 只在真有事时才出现，不弹窗。放在独立 row=3（参数表主区 main 在 row=2），
        # 不再和 main 挤在同一格浮在参数表上。wraplength 防止长错误文本撑宽窗口。
        self.frm_note = tk.Frame(self.root, bg=NOTICE_BG)
        self.lbl_note = tk.Label(self.frm_note, text="", bg=NOTICE_BG,
                                 fg=NOTICE_FG, font=self.px(9),
                                 anchor="w", justify="left",
                                 wraplength=self.sp(700))
        self.lbl_note.pack(fill="x", padx=self.sp(8), pady=self.sp(3))

        self._geometry()
        # 快捷键：F5 = 刷新数据（与按钮同一条路）。
        self.root.bind("<F5>", lambda e: self._do_refresh())
        # 左右方向键 = 切上一只/下一只（桌面版对应安卓的左右滑）
        self.root.bind("<Left>", lambda e: self.select_stock(self.current - 1))
        self.root.bind("<Right>", lambda e: self.select_stock(self.current + 1))
        # 鼠标在参数表区域左右拖动切换（对齐安卓版左右滑）；
        # 只认明显的水平拖动，避免与表格纵向滚动/点击冲突
        self._drag_x = None
        self._drag_y = None
        main.bind("<ButtonPress-1>", self._on_drag_start)
        main.bind("<ButtonRelease-1>", self._on_drag_end)
        # 初始显示第一只
        self.select_stock(0)

    def _on_drag_start(self, ev):
        self._drag_x, self._drag_y = ev.x_root, ev.y_root

    def _on_drag_end(self, ev):
        if self._drag_x is None:
            return
        dx = ev.x_root - self._drag_x
        dy = ev.y_root - self._drag_y
        self._drag_x = self._drag_y = None
        if abs(dx) < 90 or abs(dx) < abs(dy) * 1.5:
            return                      # 位移不够/偏纵向 → 不当成切票
        # 参数表里的勾选/按钮点击位移很小，不会误触发
        self.select_stock(self.current + (-1 if dx > 0 else 1))

    def _build_blocks(self):
        """为每只股票建轻量股票头；参数表全程序只建一张（当前股票共用）。

        旧版每只股票都塞一张 64 行参数表，10 只就是 640 行 × 4 控件，构建
        和每帧刷新都慢一个数量级；而 UI 一次只显示一只，其余全是死重量。
        """
        for w in list(self.head_slot.winfo_children()):
            w.destroy()
        if self.panel is None:
            self.panel = ParamPanel(
                self.panel_host, self.scale, self.px, self._current_alert_changed)
            self.panel.pack(fill="both", expand=True)
        self.blocks = []
        for st in self.stocks():
            col = tk.Frame(self.head_slot, bg=BG)
            b = self._mk_head(col, st)
            u = self.u_of(st)
            b["panel"] = self.panel       # 兼容旧字段：同一张共享表
            b["col"] = col
            self.blocks.append(b)

    def _current_alert_changed(self):
        """共享参数表的勾选变化：按当前股票落盘。"""
        if 0 <= self.current < len(self.blocks):
            self._param_alert_changed(self.blocks[self.current]["u"])

    def _rebuild_blocks_incremental(self):
        """增量重建股票头：复用未变化的、只新建新增的、销毁已删的。

        参数表是共享的、不随股票增删重建；这里只动轻量股票头。
        """
        ss = self.stocks()
        want = {self.u_of(st): st for st in ss}
        old = {b["u"]: b for b in self.blocks}
        for u, b in old.items():
            if u not in want:
                try:
                    b["col"].destroy()
                except tk.TclError:
                    pass
        new_blocks = []
        for st in ss:
            u = self.u_of(st)
            b = old.get(u)
            if b is None:
                col = tk.Frame(self.head_slot, bg=BG)
                b = self._mk_head(col, st)
                b["panel"] = self.panel
                b["col"] = col
                col.pack_forget()
            else:
                b["st"] = st
            new_blocks.append(b)
        self.blocks = new_blocks

    def _build_tabs(self):
        """表头 = 单行（2026-12-01 用户最终要求），宽度固定不随股票数变。

        一行从左到右：股票名下拉 ▾ | ◀ ▶ | n/10 | 参数名 压↑ / 现价 / 支↓ 参数名
        用户已删掉：高低、现价/涨跌额/涨跌幅（不再显示）。
        正股头(r0~r3)全部隐藏，控件保留、渲染链不动，由这里的标签顶上显示。
        """
        for w in list(self.tab_bar.winfo_children()):
            w.destroy()
        # 左列 weight=1 吸收弹性空白，把右列（压/现/支）推到最右边
        self.tab_bar.columnconfigure(0, weight=1)
        self.tab_bar.columnconfigure(1, weight=0)
        # ============ 左组：股票名(固定宽) + ◀ ▶ + 计数 ============
        left = tk.Frame(self.tab_bar, bg=BG)
        left.grid(row=0, column=0, sticky="w")
        # 股票名固定宽度容器：以能容纳 6 个字符 + ▾ 为基准，名字长短/字数
        # 变化时占位不变，右侧箭头与压/支不会跟着晃动（2026-12-01 用户要求）。
        import tkinter.font as _tf
        _f = _tf.Font(font=self.px(9, True))
        # 基准 6 字符 + 用户追加 3 字符（2026-12-01）：股票名占位加宽，
        # ◀▶ 与 1/10 计数随之右移三个字符，压/支贴右不动。
        name_px = _f.measure("六个字测") + _f.measure("字字字") + self.sp(20)
        name_box = tk.Frame(left, bg=BG, width=name_px)
        name_box.pack(side="left", fill="y")
        name_box.pack_propagate(False)
        self.lbl_stock_tab = tk.Label(
            name_box, text="", bg=TAB_ON, fg="#FFFFFF",
            font=self.px(9, True), padx=self.sp(6), pady=self.sp(3),
            anchor="w", cursor="hand2")
        self.lbl_stock_tab.pack(fill="both", expand=True)
        self.lbl_stock_tab.bind("<Button-1>", lambda e: self._show_stock_menu())
        self.stock_menu = tk.Menu(
            self.root, tearoff=0, bg=BTN_BG, fg=TEXT,
            activebackground=TAB_ON, activeforeground="#FFFFFF",
            font=self.px(9), bd=0)
        self.btn_prev = tk.Label(left, text="◀", bg=BTN_BG, fg=TEXT,
                                 font=self.px(9, True), padx=self.sp(6),
                                 pady=self.sp(3), cursor="hand2")
        self.btn_prev.pack(side="left", padx=(self.sp(4), 0))
        self.btn_prev.bind("<Button-1>", lambda e: self.select_stock(self.current - 1))
        self.btn_next = tk.Label(left, text="▶", bg=BTN_BG, fg=TEXT,
                                 font=self.px(9, True), padx=self.sp(6),
                                 pady=self.sp(3), cursor="hand2")
        self.btn_next.pack(side="left", padx=(self.sp(2), 0))
        self.btn_next.bind("<Button-1>", lambda e: self.select_stock(self.current + 1))
        # 计数按最长「10/10」预留固定宽度并左对齐：从 1/10 变 10/10 时
        # 标签宽度不再变化（2026-12-01 用户要求）。
        self.lbl_stock_no = tk.Label(left, text="", bg=BG, fg=MUTED,
                                     font=self.px(8), width=5, anchor="w")
        self.lbl_stock_no.pack(side="left", padx=(self.sp(6), 0))
        # ============ 右组：压↑ / 现价 / 支↓，贴窗口最右边 ============
        # 2026-12-01：压/支两侧的参数名注解（月K20均/日K30均）已按用户要求去掉
        right = tk.Frame(self.tab_bar, bg=BG)
        right.grid(row=0, column=1, sticky="e")
        # 压/现/支各自固定宽度格子：数值位数变化不再改变布局。
        # 以正常数值宽度为基准预留；超长数值按用户要求自然裁掉、不影响位置。
        # 用 place 精确指定宽高，避免 pack_propagate(False) 不设高度导致塌成细条。
        import tkinter.font as _tf
        _f8 = _tf.Font(font=self.px(8, True))
        _f9 = _tf.Font(font=self.px(9, True))
        _cell_px = {
            "res": _f8.measure("压↑ 293.01") + self.sp(4),
            "mid": _f9.measure("291.78") + self.sp(6),
            "sup": _f8.measure("支↓ 291.10") + self.sp(4),
        }
        _cell_h = self.sp(20)
        _grp_w = sum(_cell_px.values())
        grp = tk.Frame(right, bg=BG, width=_grp_w, height=_cell_h)
        grp.pack(side="right")
        grp.pack_propagate(False)
        _x = 0
        for _key, _txt, _fg, _font in (
                ("res", "压↑ —", FLAT, self.px(8, True)),
                ("mid", "—", TEXT, self.px(9, True)),
                ("sup", "支↓ —", FLAT, self.px(8, True))):
            _lab = tk.Label(grp, text=_txt, bg=BG, fg=_fg, font=_font)
            _lab.place(x=_x, y=0, width=_cell_px[_key], height=_cell_h)
            setattr(self, "head_" + _key, _lab)
            _x += _cell_px[_key]
        # 重建时 current 可能没变（select_stock 会提前返回），这里先把文字设好
        sts = self.stocks()
        if 0 <= self.current < len(sts):
            st = sts[self.current]
            self.lbl_stock_tab.configure(
                text=self._fit_name(st.get("name") or self.u_of(st)))
            self.lbl_stock_no.configure(text=f"{self.current + 1}/{len(sts)}")

    def _show_stock_menu(self):
        """点股票名下拉：列出当前全部股票，点选即切到该只。"""
        sts = self.stocks()
        if not sts:
            return
        m = self.stock_menu
        # 重建菜单项（增删股票后会变）
        m.delete(0, "end")
        for i, st in enumerate(sts):
            name = st.get("name") or self.u_of(st)
            m.add_command(label=f"{i + 1:>2}. {name}  {st.get('code')}",
                          command=lambda ii=i: self.select_stock(ii))
        # 在按钮正下方弹出
        x = self.lbl_stock_tab.winfo_rootx()
        y = self.lbl_stock_tab.winfo_rooty() + self.lbl_stock_tab.winfo_height()
        try:
            m.post(x, y)
        except tk.TclError:
            pass

    def select_stock(self, idx):
        """切换当前显示的股票（点选项卡 / 方向键），首尾循环。"""
        n = len(self.blocks)
        if n < 1:
            return
        idx = idx % n
        if idx == self.current and self.blocks:
            return
        # 先只有第一次显示时需要判断，之后 current 一定合法
        self.current = idx
        for i, b in enumerate(self.blocks):
            if i == idx:
                b["col"].pack(fill="x", padx=self.sp(4), pady=(self.sp(8), 0))
            else:
                b["col"].pack_forget()
        # 表头：更新当前股票名与计数（只改文字，不重建控件）
        st = self.stocks()[idx]
        self.lbl_stock_tab.configure(
            text=self._fit_name(st.get("name") or self.u_of(st)))
        self.lbl_stock_no.configure(text=f"{idx + 1}/{n}")
        # 共享参数表切到这只股票的勾选状态
        if self.panel is not None:
            self.panel.set_alerts(st.get("param_alerts"))
        # 切过去立刻用已有快照渲染，避免闪空
        self._render()

    def _open_settings(self):
        """股票设置弹窗：搜索候选添加、删除、上下排序（对齐安卓版设置页）。"""
        import stock_search
        # 打开时记录股票列表快照：点「完成」时若没变化，零等待直接关窗，
        # 不做任何重建/重拉（2026-12-01 性能优化：原来没改也卡 5 秒）。
        sig_before = [st.get("code") for st in self.stocks()]
        win = tk.Toplevel(self.root)
        win.title("盯盘 · 股票设置")
        win.configure(bg=BG)
        win.transient(self.root)
        win.resizable(False, False)

        # 标题 + 数量
        head = tk.Frame(win, bg=BG)
        head.pack(fill="x", padx=self.sp(12), pady=(self.sp(10), self.sp(4)))
        tk.Label(head, text="股票列表", bg=BG, fg=HEAD,
                 font=self.px(10, True)).pack(side="left")
        self.lbl_count = tk.Label(head, text="", bg=BG, fg=WARN, font=self.px(9))
        self.lbl_count.pack(side="right")

        list_frm = tk.Frame(win, bg=BG)
        list_frm.pack(fill="x", padx=self.sp(12))

        search_frm = tk.Frame(win, bg=BG)
        search_frm.pack(fill="x", padx=self.sp(12), pady=(self.sp(10), self.sp(4)))
        var_kw = tk.StringVar()
        e_kw = tk.Entry(search_frm, textvariable=var_kw, width=18, bg=CELL,
                        fg=TEXT, insertbackground=TEXT, relief="flat",
                        font=self.px(9), highlightthickness=1,
                        highlightbackground=LINE, highlightcolor=ACCENT)
        e_kw.pack(side="left", ipady=self.sp(2))

        cand_frm = tk.Frame(win, bg=BG)
        cand_frm.pack(fill="x", padx=self.sp(12))
        tk.Label(cand_frm, text="搜索：输入代码或名称，自动列出候选 → 点候选即添加",
                 bg=BG, fg=MUTED, font=self.px(8)).pack(anchor="w")
        res_frm = tk.Frame(cand_frm, bg=BG)
        res_frm.pack(fill="x")

        def refresh():
            for w in list(list_frm.winfo_children()):
                w.destroy()
            ss = self.stocks()
            self.lbl_count.configure(
                text=f"{len(ss)}/{cfgmod.MAX_STOCKS}",
                fg=ALERT_ON if len(ss) >= cfgmod.MAX_STOCKS else WARN)
            for i, st in enumerate(ss):
                row = tk.Frame(list_frm, bg=CELL if i % 2 == 0 else CELL_ALT)
                row.pack(fill="x", pady=1)
                tk.Label(row, text=f"{st.get('name')}  {st.get('code')}",
                         bg=row.cget("bg"), fg=TEXT, font=self.px(8),
                         anchor="w").pack(side="left", padx=self.sp(4))
                up = tk.Label(row, text="↑", bg=BTN_BG, fg=TEXT,
                              font=self.px(8), cursor="hand2", padx=self.sp(4))
                up.pack(side="right")
                dn = tk.Label(row, text="↓", bg=BTN_BG, fg=TEXT,
                              font=self.px(8), cursor="hand2", padx=self.sp(4))
                dn.pack(side="right")
                dele = tk.Label(row, text="删", bg=ALERT_ON, fg="#FFFFFF",
                                font=self.px(8), cursor="hand2", padx=self.sp(4))
                dele.pack(side="right")
                code = st.get("code")
                dele.bind("<Button-1>", lambda e, c=code: (self._cfg_remove(c), refresh()))
                up.bind("<Button-1>", lambda e, c=code: (self._cfg_move(c, -1), refresh()))
                dn.bind("<Button-1>", lambda e, c=code: (self._cfg_move(c, 1), refresh()))

        # 输入即搜（对齐安卓版）：防抖 + 后台线程 + 主线程轮询 + 看门狗。
        # 搜索走后台线程，界面永不阻塞；主线程 after 轮询结果队列渲染；
        # 看门狗保证即使网络 hang，也会在超时后退出"搜索中"，不会永远卡住。
        debounce = [None]    # 防抖定时器 id
        seq = [0]            # 搜索序号：丢弃过期结果
        res_q = queue.Queue()  # 后台 -> 主线程结果通道
        search_t0 = [0.0]    # 最近一次搜索发起时间（看门狗用）

        def _clear_res():
            for w in list(res_frm.winfo_children()):
                w.destroy()

        def _on_pick(code, name):
            """点选候选：立即添加、清空录入框与候选列表、取消待执行搜索。"""
            self._cfg_add(code, name)
            refresh()
            var_kw.set("")            # 录入框清空（会触发 trace）
            seq[0] += 1               # 丢弃在途搜索结果，避免回填刚清空的候选区
            if debounce[0] is not None:
                try:
                    win.after_cancel(debounce[0])
                except Exception:
                    pass
                debounce[0] = None
            _clear_res()

        def _render_res(items):
            _clear_res()
            if not items:
                tk.Label(res_frm, text="（无匹配股票或网络不可用）", bg=BG,
                         fg=MUTED, font=self.px(8), anchor="w").pack(anchor="w")
                return
            for it in items:
                cb = tk.Label(res_frm,
                              text=f"{it['name']}  {it['code']}  [{it['market']}]",
                              bg=BTN_BG, fg=TEXT, font=self.px(8),
                              cursor="hand2", anchor="w")
                cb.pack(fill="x", pady=1)
                cb.bind("<Button-1>",
                        lambda e, c=it["code"], nm=it["name"]: _on_pick(c, nm))

        def do_search():
            kw = var_kw.get().strip()
            seq[0] += 1
            my = seq[0]
            _clear_res()
            if not kw:
                return
            search_t0[0] = time.time()
            tk.Label(res_frm, text="搜索中…", bg=BG, fg=MUTED,
                     font=self.px(8), anchor="w").pack(anchor="w")

            def worker():
                try:
                    items = stock_search.search(kw, timeout=5)
                except Exception:
                    items = []
                res_q.put((my, items))   # 只入队，绝不碰 Tk 控件

            threading.Thread(target=worker, daemon=True).start()

        def poll_res():
            """主线程轮询：渲染结果 + 看门狗清理超时的'搜索中'。"""
            try:
                if not res_frm.winfo_exists() or not win.winfo_exists():
                    return
                got = None
                while True:
                    try:
                        got = res_q.get_nowait()
                    except queue.Empty:
                        break
                    my, items = got
                    if my == seq[0]:
                        _render_res(items)
                # 看门狗：超过 8 秒没结果，提示重试（不永久卡"搜索中"）
                texts = [w.cget("text") for w in res_frm.winfo_children()
                         if isinstance(w, tk.Label)]
                if ("搜索中…" in texts and time.time() - search_t0[0] > 8):
                    _clear_res()
                    tk.Label(res_frm, text="搜索超时，请点『搜索』重试",
                             bg=BG, fg=WARN, font=self.px(8),
                             anchor="w").pack(anchor="w")
            except Exception:
                pass
            win.after(200, poll_res)

        win.after(200, poll_res)

        def on_kw_change(*_):
            if debounce[0] is not None:
                try:
                    win.after_cancel(debounce[0])
                except Exception:
                    pass
            debounce[0] = win.after(400, do_search)

        var_kw.trace_add("write", on_kw_change)
        e_kw.bind("<Return>", lambda e: do_search())
        tk.Button(search_frm, text="搜索", font=self.px(8), bd=0, bg=ACCENT,
                  fg="#FFFFFF", cursor="hand2",
                  command=do_search).pack(side="left", padx=(self.sp(6), 0))

        def on_done():
            # 先销毁窗口：用户点「完成」后设置窗口立即消失，不再等重建。
            win.destroy()
            # 列表没变化（只是打开看了看）→ 直接返回，零等待。
            if [st.get("code") for st in self.stocks()] == sig_before:
                return
            # 真有增删/排序：放到空闲时做，让界面先刷新；重建后立即用
            # 现有快照渲染，不再傻等后台 force 重拉全部日K。
            self.root.after_idle(self._after_config_change)

        tk.Button(win, text="完成", font=self.px(9), bd=0, bg=ACCENT,
                  fg="#FFFFFF", cursor="hand2",
                  command=on_done).pack(pady=(self.sp(10), self.sp(10)))
        refresh()

    def _cfg_remove(self, code):
        self.cfg = cfgmod.remove_stock(self.cfg, code)

    def _cfg_move(self, code, delta):
        self.cfg, _ = cfgmod.move_stock(self.cfg, code, delta)

    def _cfg_add(self, code, name):
        self.cfg, msg = cfgmod.add_stock(self.cfg, code, name)
        if msg:
            self._flash(msg, 3)

    def _after_config_change(self):
        """增删排序后：增量重建 block、立刻渲染现有快照，只补拉新股票。"""
        ss = self.stocks()
        if not ss:
            self.current = -1
        elif self.current < 0 or self.current >= len(ss):
            self.current = 0
        # 清掉已删股票的快照/提醒态
        us = {self.u_of(st) for st in ss}
        for d in (self.params_snaps, self.params_errs, self._alert_near,
                  self._alert_side, self._alert_target):
            for k in list(d.keys()):
                if k not in us:
                    d.pop(k, None)
        old_us = {b["u"] for b in self.blocks}
        self._rebuild_blocks_incremental()
        self._build_tabs()
        # 显式 pack 当前股票头、撤下其余（current 可能因删除而变化）。
        for i, b in enumerate(self.blocks):
            if i == self.current:
                b["col"].pack(fill="x", padx=self.sp(4), pady=(self.sp(8), 0))
            else:
                b["col"].pack_forget()
        # 共享参数表切到当前股票的勾选状态
        if self.panel is not None and 0 <= self.current < len(ss):
            self.panel.set_alerts(ss[self.current].get("param_alerts"))
        # 立刻用现有快照渲染当前股票（新增的那只暂时为空属正常），
        # 不再让界面空等后台 force 重拉全部日K。
        self._render()
        # 同步表头：current 可能因删除而变化，强制刷新文字。
        if 0 <= self.current < len(ss):
            st = ss[self.current]
            self.lbl_stock_tab.configure(
                text=self._fit_name(st.get("name") or self.u_of(st)))
            self.lbl_stock_no.configure(text=f"{self.current + 1}/{len(ss)}")
        # 只有真正新增的股票才需要补拉日K；纯删除/排序直接复用缓存。
        new_us = {self.u_of(st) for st in ss} - old_us
        if new_us:
            # 软补拉：缓存优先，已有股票秒出，只新股票才联网拉日K。
            # 不用 params_evt（那会对全部股票 force 联网重拉，界面干等）。
            self.params_soft_evt.set()
        self.refresh_evt.set()
        self._geometry()

    def _mk_head(self, parent, st):
        """一只股票的正股头（**四行**，为最小宽窗口设计，2026-11-25）：
        行1 = 名称 代码 | 现价 大字 | 延迟（右）；
        行2 = 涨跌（居中）；行3 = 高/低（居中）；
        行4 = 压↑/现/支↓ 小字组（居中）——**值一行、参数名一行**
        （3 列 2 行网格，现价与两侧档位值同一水平线）。
        宽度账：涨跌与高低同行最坏要 378px、参数名与值同行要 565px，
        都比拆开后任何一行宽——拆行后单行最宽 ≈ 323px（压/现/支组），
        整窗最小宽由它决定，比 2/3 屏省约 580px。
        """
        u = self.u_of(st)
        head = tk.Frame(parent, bg=BG)
        head.pack(fill="x", padx=self.sp(8), pady=(self.sp(6), self.sp(2)))
        # 2026-12-01：名称/代码/现价/涨跌已合并到表头行，这两行不再显示。
        # 控件仍创建（渲染/闪烁逻辑照旧更新，只是不可见），避免大改渲染链。
        r0 = tk.Frame(head, bg=BG)
        # r0.pack(fill="x")  ← 已移到表头
        lbl_name = tk.Label(r0, text=st.get("name") or u, bg=BG, fg=TEXT,
                            font=self.px(10, True))
        lbl_name.pack(side="left")
        tk.Label(r0, text=u, bg=BG, fg=MUTED,
                 font=self.px(8)).pack(side="left", padx=(self.sp(4), 0))
        lbl_px = tk.Label(r0, text="—", bg=BG, fg=TEXT, font=self.px(14, True))
        lbl_px.pack(side="left", padx=(self.sp(8), 0))
        lbl_lag = tk.Label(r0, text="", bg=BG, fg=WARN, font=self.px(8))
        lbl_lag.pack(side="right")
        # 行2 涨跌已移到表头，不再显示；行3 高低保留
        r1 = tk.Frame(head, bg=BG)
        # r1.pack(fill="x")  ← 涨跌已移到表头
        r1.columnconfigure(0, weight=1)
        r1.columnconfigure(2, weight=1)
        lbl_chg = tk.Label(r1, text="", bg=BG, fg=FLAT, font=self.px(9, True))
        lbl_chg.grid(row=0, column=1)
        r2 = tk.Frame(head, bg=BG)
        # r2.pack(fill="x")  ← 2026-12-01 高低已移到表头行，不再显示
        r2.columnconfigure(0, weight=1)
        r2.columnconfigure(2, weight=1)
        lbl_day = tk.Label(r2, text="", bg=BG, fg=MUTED, font=self.px(8))
        lbl_day.grid(row=0, column=1)
        # 行4：压↑/现/支↓ 三格。3 列 2 行网格保证现价与两侧档位值同一水平线
        # 2026-12-01 整组移到表头行，这里不再显示（控件保留供渲染链更新）。
        r3 = tk.Frame(head, bg=BG)
        # r3.pack(fill="x")  ← 已移到表头行
        grp = tk.Frame(r3, bg=BG)
        # grp.pack(anchor="center")  ← 已移到表头行
        lv_res = tk.Label(grp, text="压↑ —", bg=BG, fg=FLAT,
                          font=self.px(8, True))
        lv_res.grid(row=0, column=0, padx=self.sp(2))
        lv_mid = tk.Label(grp, text="—", bg=BG, fg=TEXT,
                          font=self.px(8, True))
        lv_mid.grid(row=0, column=1, padx=self.sp(2))
        lv_sup = tk.Label(grp, text="支↓ —", bg=BG, fg=FLAT,
                          font=self.px(8, True))
        lv_sup.grid(row=0, column=2, padx=self.sp(2))
        res_p = tk.Label(grp, text="", bg=BG, fg=MUTED, font=self.px(8))
        res_p.grid(row=1, column=0, padx=self.sp(2))
        sup_p = tk.Label(grp, text="", bg=BG, fg=MUTED, font=self.px(8))
        sup_p.grid(row=1, column=2, padx=self.sp(2))
        return {"st": st, "u": u, "name_lb": lbl_name,
                "px": lbl_px, "chg": lbl_chg, "day": lbl_day, "lag": lbl_lag,
                "lv_res": lv_res, "lv_mid": lv_mid, "lv_sup": lv_sup,
                "res_p": res_p, "sup_p": sup_p}

    # ---------------- 小控件 ----------------
    def _mk_label(self, parent, text):
        lb = tk.Label(parent, text=text, bg=BG, fg=MUTED, font=self.px(9))
        lb.pack(side="left", padx=(self.sp(10), self.sp(4)))
        return lb

    def _mk_entry(self, parent, var, width=10):
        e = tk.Entry(parent, textvariable=var, width=width, bg=CELL, fg=TEXT,
                     insertbackground=TEXT, relief="flat", font=self.px(9),
                     highlightthickness=1, highlightbackground=LINE,
                     highlightcolor=ACCENT)
        e.pack(side="left", ipady=self.sp(2))
        return e

    def _mk_btn(self, parent, text, cmd, accent=False):
        b = tk.Label(parent, text=text, bg=ACCENT if accent else BTN_BG, fg=TEXT,
                     font=self.px(9), padx=self.sp(9), pady=self.sp(3),
                     cursor="hand2")
        b.pack(side="left", padx=(self.sp(6), 0))
        rest = ACCENT if accent else BTN_BG
        hover_bg = "#5A93FF" if accent else BTN_HOVER
        down_bg = "#2F62D9" if accent else "#272C36"   # 按下比常态更深一档

        def on_down(e, b=b, cmd=cmd, down_bg=down_bg, rest=rest):
            b.configure(bg=down_bg)
            cmd()

            def undo(b=b, down_bg=down_bg, rest=rest):
                try:
                    if b.winfo_exists() and str(b.cget("bg")) == down_bg:
                        b.configure(bg=rest)
                except tk.TclError:
                    pass
            b.after(120, undo)

        def on_enter(_e, b=b, hover_bg=hover_bg):
            b.configure(bg=hover_bg)

        def on_leave(_e, b=b, rest=rest):
            b.configure(bg=rest)

        b.bind("<Button-1>", on_down)
        b.bind("<Enter>", on_enter)
        b.bind("<Leave>", on_leave)
        return b

    def _mk_toggle(self, parent, text, cmd):
        """开关按钮：常态 BTN_BG，打开后整颗变 ACCENT 色（不自 pack）。"""
        b = tk.Label(parent, text=text, bg=BTN_BG, fg=TEXT,
                     font=self.px(9), padx=self.sp(9), pady=self.sp(3),
                     cursor="hand2")
        b.bind("<Button-1>", lambda e, b=b, cmd=cmd: cmd())
        return b

    def _set_toggle(self, b, on):
        # 提醒开关：开=红底（对齐安卓版），置顶开关开=蓝底
        if b is getattr(self, "btn_alert", None):
            b.configure(bg=ALERT_ON if on else BTN_BG)
        else:
            b.configure(bg=ACCENT if on else BTN_BG)

    def _toggle_top(self):
        """置顶开关：打开时主窗口永远在最上层。"""
        self.top_on = not getattr(self, "top_on", False)
        self._set_toggle(self.btn_top, self.top_on)
        try:
            self.root.wm_attributes("-topmost", bool(self.top_on))
        except Exception:
            pass

    def _toggle_alert(self):
        """提醒开关：关掉时清贴近状态、现价恢复常色。"""
        self.alert_on = not self.alert_on
        self._set_toggle(self.btn_alert, self.alert_on)
        if not self.alert_on:
            self._alert_near.clear()
            self._blink_on = False
            self._paint_blink()

    # ---------------- 参数表提醒开关（每只股票一套） ----------------
    def _param_alert_changed(self, u):
        """某只股票的参数表【提醒】勾选框变了：整份落盘，下一帧按新勾选判定到价。"""
        for b in self.blocks:
            if b["u"] != u:
                continue
            st = b["st"]
            st["param_alerts"] = {
                p: {name: bool(v.get())
                    for (pp, name), v in b["panel"].alert_vars.items()
                    if pp == p}
                for p in pm.PERIODS}
            break
        cfgmod.save(self.cfg)

    def _param_alert_on(self, u, item):
        """这一个档位（周期+参数）是否勾了提醒；没勾只显示、不响铃。"""
        if not item:
            return False
        st = next((b["st"] for b in self.blocks if b["u"] == u), None)
        if not st:
            return False
        return bool((st.get("param_alerts") or {}).get(
            item.get("period"), {}).get(item.get("param"), True))

    def _apply_alert_cfg(self):
        """顶行两项提醒参数（接近% / 响铃秒）：改完即校验、落盘、生效。

        2026-11-30 用户要求去掉【提醒设置】弹窗，参数直接摆在主窗口顶行。
        <Return>/<FocusOut> 触发；输入非法时**静默回退**到已存值（界面规矩：
        不弹告知框、不打断），只对合法值落盘。alert_near_pct 同步进内存
        self.alert_near_pct（_alert_check 每帧读它），alert_hold 每次响铃时
        从 cfg 现读，改完下一帧自然生效。
        """
        def revert():
            try:
                self.var_alert_pct.set(
                    f"{float(self.cfg.get('alert_near_pct', ALERT_NEAR_PCT)) * 100:g}")
                self.var_alert_hold.set(str(self.cfg.get("alert_hold", 5)))
            except tk.TclError:
                pass
        try:
            pct = float((self.var_alert_pct.get() or "").strip().rstrip("%"))
        except ValueError:
            revert()
            return
        if not (0 <= pct <= 20):       # 对齐安卓版 0~20%
            pct = max(0.0, min(20.0, pct))
        try:
            hold = int(float((self.var_alert_hold.get() or "").strip()))
        except ValueError:
            revert()
            return
        if not (0 <= hold <= 10):      # 对齐安卓版 0~10 秒
            hold = max(0, min(10, hold))
        self.var_alert_pct.set(f"{pct:g}")
        self.var_alert_hold.set(str(hold))
        self.cfg["alert_near_pct"] = pct / 100.0
        self.cfg["alert_hold"] = hold
        self.alert_near_pct = pct / 100.0
        cfgmod.save(self.cfg)

    # ---------------- 提醒心跳（贴价金色闪烁 + 响铃） ----------------
    def _alert_check(self, u, S, above, below):
        """记录这一帧现价是否贴近压力/支撑（比例可设，默认 0.2%）。

        心跳会在贴近期间响铃、金色相位闪现价与压/支中更近的那一档；
        另外记下那一行在参数表里的 (周期, 参数名)，让参数表里的现价行和
        目标价行也跟着闪。
        """
        near = False
        side = None
        target = None
        if S:
            best = None
            for s_key, item in (("res", above), ("sup", below)):
                if not item or not self._param_alert_on(u, item):
                    continue   # 没勾提醒的档位照常显示压/支，但不参与高亮/响铃
                d = abs(item["value"] - S)
                key = (item["period"], item["param"])
                if best is None or d < best[0]:
                    best = (d, s_key, key)
                if d / S <= self.alert_near_pct:
                    near = True
            if best:
                side = best[1]
                target = best[2]
        self._alert_near[u] = near
        self._alert_side[u] = side
        self._alert_target[u] = target

    def _alert_loop(self):
        """提醒心跳（500ms 一跳，提出来便于离屏测试走 _alert_pulse）。"""
        try:
            if not self.root.winfo_exists():
                return
        except Exception:
            return
        if not self.stop.is_set():
            self.root.after(500, self._alert_loop)
        try:
            self._alert_pulse(time.time())
        except tk.TclError:
            return

    def _alert_pulse(self, now):
        """心跳主体：贴近区间里现价 1 秒闪一次金色、5 秒响一次。"""
        active = self.alert_on and any(self._alert_near.values())
        if active:
            self._blink_on = not self._blink_on
            self._paint_blink()
            hold = max(1.0, float(self.cfg.get("alert_hold", 5)))
            if now - self._alert_last_beep >= hold:
                self._alert_last_beep = now
                self._beep()
        elif self._blink_on:
            # 刚离开提醒态：金色相位清掉（哪怕没等到下一次 _render 也马上回常色）
            self._blink_on = False
            self._paint_blink()

    def _paint_blink(self):
        """刷现价与被接近档位的颜色：提醒态下常态色↔金色随相位交替。

        文字常显，只换颜色；参数表的实时价格行 + 被接近那档参数行接进
        同一个相位（2026-11-24 用户复核：要变色的是参数表中的文字）。
        2026-12-01：只刷当前股票——不可见的股票头/参数表刷了也没人看。
        """
        if not (0 <= self.current < len(self.blocks)):
            return
        idx = self.current
        b = self.blocks[idx]
        u = b["u"]
        near = self._alert_near.get(u)
        flash = bool(self.alert_on and near and self._blink_on)
        tgt = self._alert_side.get(u)
        try:
            b["px"].configure(
                fg=GOLD if flash else self._px_fg.get(u, TEXT))
            b["lv_mid"].configure(
                text=self._mid_text.get(u, ""),
                fg=GOLD if flash else self._mid_fg.get(u, TEXT))
            lf = self._lvl_fg.get(u) or {}
            for side, key in (("res", "lv_res"), ("sup", "lv_sup")):
                normal = lf.get(side, FLAT)
                b[key].configure(
                    fg=GOLD if (flash and tgt == side) else normal)
        except Exception:
            pass
        self._sync_head_quote()
        targets = set()
        if flash and self._alert_target.get(u):
            targets = {self._alert_target[u]}
        try:
            if self.panel is not None:
                self.panel.set_alert_flash(flash, targets)
        except Exception:
            pass

    def _paint_mini(self, lb, prefix, item, bg, flash=False):
        """右侧小字档位格（字号=现价大字的一半）：压↑/支↓ + 数值。

        底色块**常驻且一律满色**（压=DOWN 绿、支=UP 红）—— 色块只标角色，
        不掺「距现价远近」变量。item=None 显示 — 且不上色。
        flash=提醒态金色相位且该档是「被接近」的那个 → 文字闪金色（底色不动）。
        返回该格的**常态**颜色（心跳 _paint_blink 恢复用）。
        """
        if item is None:
            lb.configure(text=f"{prefix} —", bg=BG, fg=DIM)
            return DIM
        lb.configure(text=f"{prefix} {item['value']:.2f}", bg=bg,
                     fg=GOLD if flash else "#FFFFFF")
        return "#FFFFFF"

    def _beep(self):
        """短促响铃；winsound 不可用时退回 Tk bell。"""
        try:
            import winsound
            winsound.Beep(1200, 180)
        except Exception:
            try:
                self.root.bell()
            except Exception:
                pass

    def _min_width(self):
        """内容最小需求宽（px）：把头部文本临时置成最长样例，实测 root 请求宽。

        数据文本长度随行情变（价格 3/4 位整数、参数名 5~7 字），窗口定死后
        不可缩放 —— 按最长样例量一次再定宽，任何行情都不会被裁。
        """
        probe = {
            "px": "8888.88",
            "chg": "+888.88  +88.88%",
            "day": "高 8888.88  低 8888.88",
            "lag": "延迟",
            "res_p": "月K极上轨",
            "sup_p": "月K极上轨",
            "lv_res": "压↑ 8888.88",
            "lv_mid": "8888.88",
            "lv_sup": "支↓ 8888.88",
        }
        saved = []
        try:
            for b in self.blocks:
                for key, txt in probe.items():
                    w = b[key]
                    saved.append((w, w.cget("text")))
                    w.configure(text=txt)
            # 表头股票名标签按最长名字预留宽度（窗口宽度因此固定，
            # 不再像 10 个选项卡那样随股票数量/当前股票变化）
            if hasattr(self, "lbl_stock_tab"):
                # 股票名容器宽度已固定（最长 6 字 + ▾），探针用同长样例即可
                saved.append((self.lbl_stock_tab, self.lbl_stock_tab.cget("text")))
                self.lbl_stock_tab.configure(text=self._fit_name("六个字测"))
            # 表头两行全部可见标签按最长样例预留（窗口宽度因此固定）
            head_probe = {
                "head_res": "压↑ 8888.88",
                "head_mid": "8888.88",
                "head_sup": "支↓ 8888.88",
            }
            for key, txt in head_probe.items():
                w = getattr(self, key, None)
                if w is not None:
                    saved.append((w, w.cget("text")))
                    w.configure(text=txt)
            self.root.update_idletasks()
            return self.root.winfo_reqwidth()
        finally:
            for w, txt in saved:
                try:
                    w.configure(text=txt)
                except tk.TclError:
                    pass
            self.root.update_idletasks()

    def _geometry(self):
        """窗口几何（2026-11-25 用户要求，2026-12-01 调整高度）：宽度 =
        内容实测的最小需求宽（尽量小、不留空余），水平居中；高度不再铺满
        工作区——内容只占一部分，铺满会在参数表下方留一大块空白，现改为
        把这块留白砍掉一半（用户要求），不同屏幕按内容实际高度动态算。
        不可缩放/改大小（只留最小化和关闭）。"""
        r = self.root
        wa = work_area()
        if wa:
            wx, wy, ww, wh = wa
        else:
            ww, wh = r.winfo_screenwidth(), r.winfo_screenheight()
            wx = wy = 0
        w = min(self._min_width(), ww)   # 内容要多少就多宽；屏更窄就贴屏
        try:
            need = r.winfo_reqheight()
        except tk.TclError:
            need = 1
        # 构造期窗口还没布局：reqheight 只有几十 px（远小于内容真实高度），
        # 此时算出的留白是假的。先按工作区高铺满，等 after_idle 布局稳定后
        # 再重算一次（映射后 reqheight≈933 才是内容真实需求）。
        if need < wh // 2:
            r.geometry(f"{w}x{wh}+{wx + (ww - w) // 2}+{wy}")
            r.minsize(min(self.sp(760), w), min(self.sp(520), wh))
            if not getattr(self, "_geom_retry", False):
                self._geom_retry = True
                try:
                    r.after_idle(self._geometry)
                except tk.TclError:
                    pass
            return
        # 底部留白 = 工作区高 - 内容实际需高；窗口高 = 工作区高 - 留白一半。
        blank = wh - need
        h = wh - blank // 2 if blank > 0 else wh
        r.geometry(f"{w}x{h}+{wx + (ww - w) // 2}+{wy}")
        r.minsize(min(self.sp(760), w), min(self.sp(520), h))

    # ---------------- 后台取日K + 算参数（每只股票各一份） ----------------
    def _params_worker(self):
        """日K 与参数的后台线程（和行情那条线程各跑各的，互不拖累）。"""
        self._params_fetch(force=False)
        while not self.stop.is_set():
            if self.params_evt.is_set():          # 【重算】：跳过缓存、全部联网重拉
                self.params_evt.clear()
                self.params_soft_evt.clear()      # 硬重算涵盖软补拉，别连着跑两遍
                self._params_fetch(force=True)
            elif self.params_soft_evt.is_set():   # 【软补拉】：缓存优先，只新股联网
                self.params_soft_evt.clear()
                self._params_fetch(force=False)
            self.stop.wait(0.3)

    def _params_fetch(self, force=False):
        self.q.put({"params_busy": True})
        snaps, errs = {}, {}
        sts = list(self.stocks())
        us = {qs.short_code(st["code"]) for st in sts}
        self.kline_pull_at = {u: t for u, t in self.kline_pull_at.items() if u in us}
        try:
            for st in sts:
                code = st["code"]
                u = qs.short_code(code)
                try:
                    ok, bars, err, src = kl.daily(code, force=force)
                    self.kline_pull_at[u] = kl.pull_time(code)
                    if ok:
                        snap = pm.compute_all(bars, market=sess.market_of(code))
                        snap["src"] = src
                        snap["stamp"] = time.time()
                        snaps[u] = snap
                    else:
                        errs[u] = err or "日K 取不到"
                except Exception as e:
                    log(f"{u} 参数计算失败：{type(e).__name__} {e}")
                    errs[u] = f"{type(e).__name__}: {e}"
        finally:
            # 先把状态落好再进队列：主线程一收到，「算完了没有」就已经是对的
            self.q.put({"param_snaps": snaps, "params_errs": errs})

    # ---------------- 后台取数（行情帧） ----------------
    def _worker(self):
        while not self.stop.is_set():
            refreshed = False
            if self.refresh_evt.is_set():
                self.refresh_evt.clear()
                refreshed = True
            self._auto_tick()
            t0 = time.time()
            try:
                snap = self._tick()
                snap["refreshed"] = refreshed
                self.q.put(snap)
            except Exception as e:
                log(f"取数异常：{type(e).__name__} {e}")
                # refreshed 必须跟着错误帧一起回（2026-11-30 对抗审查）：
                # 否则点【刷新数据】后这一帧恰好网络闪断，按钮就永远停在
                # 「刷新中…」——_finish_refresh 只认 refreshed 标志。
                self.q.put({"note": f"行情取数异常：{type(e).__name__}",
                            "refreshed": refreshed})
            wait = max(0.5, self.cfg.get("refresh_sec", 5) - (time.time() - t0))
            # 小片等待：手动【刷新数据】一按，0.2 秒内就能插队取一次
            deadline = time.time() + wait
            while not self.stop.is_set() and time.time() < deadline:
                if self.refresh_evt.is_set():
                    break
                self.stop.wait(0.2)

    def _auto_tick(self, now=None):
        """每日定点自动拉取日K 的调度（默认 09:30，北京；各市场收盘口径见 autofetch）。每帧问一句。"""
        opt = self.cfg.get("auto_fetch") or {}
        if not opt.get("enabled", True):
            return
        hhmm = str(opt.get("at") or af.CHECKPOINT_DEFAULT)
        retry_min = opt.get("retry_min", 5)
        now = now or datetime.datetime.now()
        for st in self.stocks():
            u = self.u_of(st)
            due, _why = af.needs_fetch(now, self.kline_pull_at.get(u), hhmm,
                                       self._auto_try_kline, retry_min,
                                       market=sess.market_of(st["code"]))
            if due:
                self._auto_try_kline = now
                self.params_evt.set()          # 参数线程 force 重拉日K + 重算
                break

    def _tick(self):
        """抓这一帧两只股票的实时行情（新浪 → 东财 → 腾讯 接力）。"""
        codes = [st["code"] for st in self.stocks()]
        quotes = qs.fetch_quotes(codes)
        snaps, notes = {}, []
        for st in self.stocks():
            u = self.u_of(st)
            rec = quotes.get(st["code"])
            if not rec or rec.get("price") is None:
                notes.append(f"{st['name']}取不到价")
                continue
            price = rec["price"]
            prev = rec.get("prev")
            chg_frac = ((price - prev) / prev) if prev else None
            # 统一成 ParamPanel.update / 头部渲染认的字段
            snaps[u] = {"S": price, "ul_price": price, "ul_prev": prev,
                        "ul_chg": chg_frac, "ul_pct": rec.get("pct"),
                        "ul_open": rec.get("open"), "ul_high": rec.get("high"),
                        "ul_low": rec.get("low"), "ul_src": rec.get("src"),
                        # VWAP 三行（安卓版口径）
                        "ul_avg": rec.get("avg"), "ul_avgRed": rec.get("avgRed"),
                        "ul_avgGreen": rec.get("avgGreen")}
        if not snaps:
            return {"note": "；".join(notes) or "两只都取不到价（三个行情源都没返回）",
                    "ts": time.time()}
        return {"snaps": snaps, "note": "；".join(notes), "ts": time.time()}

    # ---------------- 渲染 ----------------
    def _drain(self):
        try:
            while True:
                snap = self.q.get_nowait()
                # 界面通知（log 错误 / ui_notify）：带持续时间显示到参数表下方，
                # 走 _flash 而非 _note，否则下一帧行情就把错误提示冲掉了。
                if "ui_note" in snap:
                    self._flash(snap["ui_note"], snap.get("ui_sec", 8.0))
                    continue
                # 参数快照的消息先接（它们没有 "snaps"）
                if ("param_snaps" in snap or "params_errs" in snap
                        or "params_busy" in snap):
                    if "param_snaps" in snap:
                        self.params_snaps.update(snap["param_snaps"] or {})
                        self.params_errs = snap.get("params_errs") or {}
                    self._render()
                    continue
                if "snaps" not in snap:    # 只有状态/异常，没有行情快照
                    self._note(snap.get("note"))
                    # 错误帧也可能带着 refreshed（异常路径回执）：按钮要照样复位，
                    # 否则【刷新数据】在网络闪断时会卡死在「刷新中…」。
                    if snap.get("refreshed"):
                        self._finish_refresh(False)
                    continue
                self.last = snap
                self._render()
                self._note(snap.get("note"))
                if snap.get("refreshed"):
                    self._finish_refresh(True)
        except queue.Empty:
            pass
        if not self.stop.is_set():
            self.root.after(120, self._drain)

    def _note(self, text):
        # 闪一下的提示优先（例如刚点完【刷新数据】），到点自己撤
        now = time.time()
        if self._flash_text:
            if now < self._flash_until:
                text = self._flash_text
            else:
                self._flash_text = None
        if text:
            self.lbl_note.configure(text=text)
            if not self.frm_note.winfo_ismapped():
                # row=3：参数表主区 main 在 row=2，提示条落在其正下方。
                self.frm_note.grid(row=3, column=0, sticky="ew",
                                   padx=self.sp(12), pady=self.sp(6))
        else:
            self.frm_note.grid_remove()

    def _flash(self, text, sec=5.0):
        """一条会自己消失的提示（默认 5 秒后撤，2026-11-24 用户要求）。

        必须**立刻**写进通知条；消失不能只靠行情帧驱动（休市时快照不来），
        所以额外挂 after 定时器到点主动撤；seq 序号识别「是否已换成更新的一条」。
        """
        self._flash_text = text
        self._flash_until = time.time() + sec
        self._flash_seq += 1
        seq = self._flash_seq
        self._note(text)
        if self._flash_job is not None:
            try:
                self.root.after_cancel(self._flash_job)
            except Exception:
                pass
        self._flash_job = self.root.after(
            int(sec * 1000) + 60, lambda: self._flash_expire(seq))

    def _flash_expire(self, seq):
        """定时器到点：仅当提示没被更新（seq 一致）且确实过期，才撤掉。"""
        self._flash_job = None
        if seq != self._flash_seq:
            return   # 期间又弹了新提示，交给新定时器处理
        if self._flash_text and time.time() >= self._flash_until:
            self._flash_text = None
            self._note((self.last or {}).get("note"))

    def _finish_refresh(self, ok):
        self.refreshing = False
        self.btn_fetch.configure(text="刷新", bg=ACCENT)
        # 成功类回执已按用户要求全部去掉；通知条只报常态提示（错误/异常）。
        self._note((self.last or {}).get("note"))

    def _do_refresh(self):
        """【刷新数据】：让后台立刻重拉一次（两只的日K + 参数 + 实时价）。

        不弹任何框：按钮文字变「刷新中…」，回来后自己恢复。
        """
        if self.refreshing:
            # 已经在刷了：旗子照发，别把这次要求吞掉
            self.refresh_evt.set()
            self.params_evt.set()
            return
        self.refreshing = True
        self.btn_fetch.configure(text="刷新中…", bg=BTN_BG)
        self.refresh_evt.set()
        self.params_evt.set()

    def _render(self):
        snap = self.last or {}
        snaps = snap.get("snaps") or {}
        if not (0 <= self.current < len(self.blocks)):
            return
        # 只渲染当前股票：共享参数表 + 当前股票头。其余股票头不在屏幕上，
        # 没必要每帧刷（旧版对每只都 update 一次是纯浪费）。
        b = self.blocks[self.current]
        s = snaps.get(b["u"])
        self._render_head(b, s)
        try:
            if self.panel is not None:
                self.panel.update(self.params_snaps.get(b["u"]), s)
        except Exception:
            pass

    def _render_head(self, b, s):
        """一只股票的正股头 + 压/现/支小字 + 提醒贴近判定（每帧现算不缓存）。"""
        u = b["u"]
        if not s:
            b["px"].configure(text="—", fg=TEXT)
            self._px_fg[u] = TEXT
            b["chg"].configure(text="", fg=FLAT)
            b["day"].configure(text="")
            b["lag"].configure(text="")
            self._paint_mini(b["lv_res"], "压↑", None, DOWN)
            self._paint_mini(b["lv_sup"], "支↓", None, UP)
            b["res_p"].configure(text="")
            b["sup_p"].configure(text="")
            self._alert_near.pop(u, None)
            self._alert_side.pop(u, None)
            self._alert_target.pop(u, None)
            self._mid_text[u] = "—"
            self._mid_fg[u] = DIM
            self._lvl_fg[u] = {"res": DIM, "sup": DIM}
            b["lv_mid"].configure(text="—", bg=BG, fg=DIM)
            self._sync_head_quote()
            return
        S = s.get("S")
        if S:
            chg = s.get("ul_chg")
            pct = s.get("ul_pct")
            prev = s.get("ul_prev")
            # 头部现价跟着涨跌着色（涨红跌绿）：常态色存下来，
            # 到价金色相位过去后 _paint_blink 要照这个色恢复。
            px_fg = color_of(chg) if chg is not None else TEXT
            self._px_fg[u] = px_fg
            b["px"].configure(text=f"{S:.2f}", fg=px_fg)
            if chg is None:
                b["chg"].configure(text="", fg=FLAT)
            else:
                d = (S - prev) if prev else 0.0
                b["chg"].configure(text=f"{d:+.2f}  {chg * 100:+.2f}%",
                                   fg=color_of(chg))
            hi, lo = s.get("ul_high"), s.get("ul_low")
            # 涨幅% 已在涨跌块里显示，这里只留高/低（2026-11-24 两行头布局）
            day_txt = f"高 {fmt(hi, 2)}  低 {fmt(lo, 2)}"
            b["day"].configure(text=day_txt, fg=MUTED)
            b["lag"].configure(text="延迟" if s.get("ul_src") == "tx" else "")
        # 压力位/支撑位 = 现价 vs 参数表挑出的最近档位（每帧现算不缓存）
        above, below = pm.nearest_levels(self.params_snaps.get(u), S)
        # 「提醒」贴近判定每帧都记（比例可设）；开关打开时心跳负责响铃/闪烁
        self._alert_check(u, S, above, below)
        # 金色相位时只有「被接近」的那一档（压/支里更近的）跟现价一起闪
        flash_now = bool(self.alert_on and self._alert_near.get(u)
                         and self._blink_on)
        try:
            b["px"].configure(
                fg=GOLD if flash_now else self._px_fg.get(u, TEXT))
        except tk.TclError:
            pass
        tgt = self._alert_side.get(u)
        self._lvl_fg[u] = {
            "res": self._paint_mini(b["lv_res"], "压↑", above, DOWN,
                                    flash=flash_now and tgt == "res"),
            "sup": self._paint_mini(b["lv_sup"], "支↓", below, UP,
                                    flash=flash_now and tgt == "sup"),
        }
        # 参数名：压力位左边、支撑位右边，带周期前缀；无档位留空
        b["res_p"].configure(
            text=(f"{above['period']}{above['param']}" if above else ""))
        b["sup_p"].configure(
            text=(f"{below['period']}{below['param']}" if below else ""))
        # 现价小字：文字常显；提醒态下颜色随闪烁相位在常态色↔金色间交替
        mid_txt = f"{S:.2f}" if S else "—"
        normal_fg = (color_of(s.get("ul_chg"))
                     if (S and s.get("ul_chg") is not None)
                     else (TEXT if S else DIM))
        self._mid_text[u] = mid_txt
        self._mid_fg[u] = normal_fg
        b["lv_mid"].configure(
            text=mid_txt, bg=BG, fg=GOLD if flash_now else normal_fg)
        # 表头现价/涨跌：只同步当前显示的这只（正股头那两行已隐藏）
        self._sync_head_quote()

    def _sync_head_quote(self):
        """把当前股票的行情同步到表头两行（正股头隐藏后由它顶上）。

        现价/涨跌 + 高低 + 压/现/支 + 参数名，全部从隐藏的正股头控件
        现取（颜色/闪烁态已由渲染链算好），原样搬到表头可见标签。
        """
        if not (0 <= self.current < len(self.blocks)):
            return
        if not hasattr(self, "head_res"):
            return
        b = self.blocks[self.current]
        try:
            # 2026-12-01：现价/涨跌额/涨跌幅/高低已按用户要求删除
            # 压↑ / 支↓：值 + 底色块 + 闪烁文字色，原样搬（含色块）
            for hk, bk in (("head_res", "lv_res"), ("head_sup", "lv_sup")):
                src = b[bk]
                getattr(self, hk).configure(text=src.cget("text"),
                                           bg=src.cget("bg"), fg=src.cget("fg"))
            # 中间现价小字：值 + 颜色（提醒金色相位已算好）
            self.head_mid.configure(text=b["lv_mid"].cget("text"),
                                    fg=b["lv_mid"].cget("fg"))
        except (tk.TclError, KeyError):
            pass

    # ---------------- 交互 ----------------
    def on_close(self):
        self.stop.set()
        try:
            import netutil
            netutil.close_all()          # 关掉复用的 HTTPS 连接
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass


def _log_tk_error(exc, val, tb):
    """主线程（Tk 回调）里冒出来的异常：写进 data/run.log，别静默吞掉。"""
    log("主线程异常：" + "".join(traceback.format_exception(exc, val, tb)))


def bring_to_front(title=WINDOW_TITLE):
    """把已经开着的那个窗口叫到前台（自己随后就退，不再开第二个）。"""
    try:
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.FindWindowW.restype = ctypes.c_void_p
        hwnd = u.FindWindowW(None, title)
        if not hwnd:
            return False
        u.ShowWindow(hwnd, 9)                  # SW_RESTORE：最小化了也叫得回来
        u.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def main():
    enable_dpi_awareness()
    handle, first = single_instance()
    if not first:
        bring_to_front()          # 已经开着一个：把它叫到前台，自己安静退出（不弹框）
        return
    root = tk.Tk()
    root.report_callback_exception = _log_tk_error
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
