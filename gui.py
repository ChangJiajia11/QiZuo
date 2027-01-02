"""栖座 QiZuo —— 图书馆座位预约助手（Windows 桌面程序，CustomTkinter 界面）。

双击 QiZuo.exe 或 QiZuo.pyw 打开。

界面结构：左侧墨色侧边栏（今日状态 / 导航 / 系统状态）+ 右侧三个页面
（预约目标 / 账号与系统 / 运行日志）。本文件只负责视图与交互呈现，
所有业务判断、状态文案与数据读写都通过 rush.* 完成，与原来保持一致。
"""
from __future__ import annotations

import ctypes
import os
import queue
import re
import sys
import threading
import traceback
from ctypes import wintypes
from datetime import datetime, timedelta
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

import customtkinter as ctk

BASE_DIR = Path(__file__).resolve().parent
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else BASE_DIR
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from PIL import Image

import rush
from libic import Client, flatten_rooms


# ---------- 弹窗居中：所有弹出窗口统一对准父窗口中心 ----------

def _client_center(hwnd):
    """返回窗口客户区中心的屏幕坐标（物理像素）。"""
    u32 = ctypes.windll.user32
    cr = wintypes.RECT()
    pt = wintypes.POINT(0, 0)
    u32.GetClientRect(hwnd, ctypes.byref(cr))
    u32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x + (cr.right - cr.left) / 2, pt.y + (cr.bottom - cr.top) / 2


def _outer_offset(hwnd):
    """返回客户区左上角相对窗口外框左上角的偏移（左边框、标题栏高度）。"""
    u32 = ctypes.windll.user32
    r = wintypes.RECT()
    pt = wintypes.POINT(0, 0)
    u32.GetWindowRect(hwnd, ctypes.byref(r))
    u32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x - r.left, pt.y - r.top


def _center_tk_window(win, parent=None, width=None, height=None):
    """把 Tk/CTk Toplevel 的客户区居中于父窗口客户区；无父窗口则居中于屏幕。

    注意 CTkToplevel.geometry 会按 window_scaling 放大宽高（坐标不缩放），而
    winfo_width/height 返回物理像素，所以这里先按物理像素算中心，再除回缩放系数。
    width/height 若传入，按 CTk 逻辑尺寸处理。
    """
    try:
        win.update_idletasks()
        scale = (getattr(win, "_CTkScalingBaseClass__window_scaling", None)
                 or getattr(win, "_CTkToplevel__window_scaling", None) or 1.0)
        w = (width * scale) if width else win.winfo_width()
        h = (height * scale) if height else win.winfo_height()
        if w <= 1:
            w = win.winfo_reqwidth()
        if h <= 1:
            h = win.winfo_reqheight()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        cx = cy = None
        if parent is not None:
            try:
                pw, ph = parent.winfo_width(), parent.winfo_height()
                if pw <= 1 or ph <= 1:
                    pw, ph = parent.winfo_reqwidth(), parent.winfo_reqheight()
                if pw > 100 and ph > 100:
                    cx, cy = _client_center(parent.winfo_id())
            except Exception:
                cx = cy = None
        if cx is None:
            cx, cy = sw / 2, sh / 2
        x = round(cx - w / 2)
        y = round(cy - h / 2)
        x = max(8, min(x, sw - w - 8))
        y = max(8, min(y, sh - h - 8))
        win.geometry("%dx%d+%d+%d" % (round(w / scale), round(h / scale), x, y))
        # Tk 的 geometry 坐标基准是窗口外框，而 winfo/root 是客户区，存在边框与标题栏偏移；
        # 窗口映射后按实际客户区中心再做一次增量校正，保证真正居中。
        try:
            win.update_idletasks()
            acx, acy = _client_center(win.winfo_id())
            dx, dy = cx - acx, cy - acy
            if abs(dx) > 1 or abs(dy) > 1:
                nx = max(8, min(round(x + dx), sw - w - 8))
                ny = max(8, min(round(y + dy), sh - h - 8))
                win.geometry("+%d+%d" % (nx, ny))
        except Exception:
            pass
    except Exception:
        pass


def _center_native_dialog(title, parent):
    """把系统 messagebox 原生窗口（按标题匹配）的客户区移到父窗口客户区正中。"""
    if parent is None or os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        found = []
        target_pid = os.getpid()
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _enum(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            wpid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
            if wpid.value != target_pid:
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value == title:
                found.append(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(_enum), 0)
        if not found:
            return
        hwnd = found[-1]
        rect = wintypes.RECT()
        cr = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        user32.GetClientRect(hwnd, ctypes.byref(cr))
        dx, dy = _outer_offset(hwnd)
        dw, dh = rect.right - rect.left, rect.bottom - rect.top
        cw, ch = cr.right - cr.left, cr.bottom - cr.top
        sw, sh = parent.winfo_screenwidth(), parent.winfo_screenheight()
        cx, cy = _client_center(parent.winfo_id())
        x = round(cx - cw / 2 - dx)
        y = round(cy - ch / 2 - dy)
        x = max(8, min(x, sw - dw - 8))
        y = max(8, min(y, sh - dh - 8))
        # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
        user32.SetWindowPos(hwnd, 0, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010)
    except Exception:
        pass


class _CenteredMessageBox:
    """代理 tkinter.messagebox：所有系统提示/确认框弹出后自动居中于父窗口。"""

    _DIALOGS = {
        "showinfo", "showwarning", "showerror", "askyesno",
        "askokcancel", "askretrycancel", "askquestion", "askyesnocancel",
    }

    def __init__(self, mb):
        self._mb = mb

    def __getattr__(self, name):
        fn = getattr(self._mb, name)
        if name not in self._DIALOGS:
            return fn

        def _call(*args, **kwargs):
            parent = kwargs.get("parent")
            title = args[0] if args else kwargs.get("title", "")
            if parent is not None and title:
                for delay in (90, 260):
                    try:
                        parent.after(delay, lambda t=title, p=parent: _center_native_dialog(t, p))
                    except Exception:
                        break
            return fn(*args, **kwargs)

        return _call


messagebox = _CenteredMessageBox(messagebox)

# ---------- 外观配色（Ink Sidebar × Paper × Indigo） ----------
BG = "#F4F3EF"
CARD = "#FFFFFF"
SUBCARD = "#F8F7F3"
INK = "#1A1D24"
MUTED = "#5B6270"
MUTED2 = "#5F6673"
FAINT = "#9AA1AD"
LINE = "#E4E2DB"

PRIMARY = "#4F5BD5"
PRIMARY_HOVER = "#3F4BC4"
PRIMARY_SOFT = "#E9EBFB"
PRIMARY_BORDER = "#C5CAF2"

SUCCESS = "#116A33"       # 浅绿底 SUCCESS_SOFT 上 5.9:1
SUCCESS_SOFT = "#E4F4E9"
GOLD = "#8A5A12"          # 金标 WARN_SOFT 底上 5.2:1
DANGER = "#C62828"        # 实底白字 5.6:1；浅粉底 danger_soft 上 4.8:1
DANGER_HOVER = "#A81F1F"
WARN = "#9A4508"          # 浅黄底 WARN_SOFT 上 5.8:1
WARN_SOFT = "#FBF0DC"
GHOST = "#F1F0EB"
GHOST_HOVER = "#E7E5DF"
GHOST_BORDER = "#DBD9D2"

SIDE_W = 300
SIDE = "#141821"
SIDE_HOVER = "#1E2431"
SIDE_ACTIVE = "#272E3D"
SIDE_CARD = "#1B2130"
SIDE_BORDER = "#2B3243"
SIDE_INK = "#E8EAF0"
SIDE_MUTED = "#9AA3B4"
SIDE_FAINT = "#A6AEC0"
SIDE_OK = "#7ED9A6"
SIDE_OK_BG = "#1B3A2C"
SIDE_WARN = "#F3C56B"
SIDE_WARN_BG = "#3B2E17"
SIDE_PRI = "#A3AEF7"
SIDE_PRI_BG = "#262C4A"

DARK = "#141821"
DARK_BORDER = "#2B3243"
FONT = "Microsoft YaHei UI"
MONO = "Consolas"

ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")


def _hm(text, fallback="08:00"):
    try:
        h, m = str(text).split(":")[:2]
        h, m = int(h), int(m)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h, m
    except Exception:
        pass
    h, m = fallback.split(":")
    return int(h), int(m)


class _ScrollDropdown:
    """可滚轮滚动的下拉列表（替代 CTk 自带的系统菜单——系统菜单不支持滚轮滚动）。

    接口与 customtkinter 的 DropdownMenu 保持一致：open(x, y) / close() / is_open() /
    configure(values=..., command=..., font=...)，可直接挂到 CTkComboBox /
    CTkOptionMenu 的 _dropdown_menu 上；选中后仍走控件自身的 _dropdown_callback，
    赋值、联动变量的行为与原下拉完全一致。列表用 tk.Listbox 实现，滚轮 / 拖动滚动条 /
    ↑↓ 均可滚动，点击或回车选中，Esc 或点击外部关闭。
    """

    def __init__(self, widget, max_height=300):
        self._widget = widget
        self._values = []
        self._command = None
        self._font = (FONT, -12)
        self._max_height = max_height
        self._win = None
        self._lb = None
        self._anchor = None
        self._grab_tries = 0
        self._top = None
        try:
            self._top = widget.winfo_toplevel()
        except Exception:
            pass
        # 注意：CTk 的 bind 会委托给内部 canvas/label，必须用原生路径绑在控件自身，
        # 否则控件销毁时检测不到、弹窗带着 grab 存活 → 整个应用点击失效
        for target in (widget, self._top):
            if target is None:
                continue
            try:
                target._bind(("bind", target._w), "<Destroy>", self._on_owner_destroy, "+")
            except Exception:
                pass
        try:
            # 弹出期间所属窗口被移动 / 缩放 → 立即关闭（与原生下拉行为一致）
            self._top.bind("<Configure>", lambda _e: self._on_top_move(), add="+")
        except Exception:
            pass

    # —— 与 DropdownMenu 兼容的接口 ——
    def configure(self, **kw):
        if "values" in kw:
            self._values = [str(v) for v in (kw.pop("values") or [])]
        if "command" in kw:
            self._command = kw.pop("command")
        if "font" in kw:
            self._font = kw.pop("font")

    def cget(self, name):
        if name == "values":
            return list(self._values)
        if name == "command":
            return self._command
        return None

    def is_open(self):
        return self._win is not None and bool(self._win.winfo_viewable())

    def close(self):
        win = self._win
        self._win = None
        self._lb = None
        self._anchor = None
        if win is not None:
            try:
                win.grab_release()
            except Exception:
                pass
            try:
                win.destroy()
            except Exception:
                pass

    def open(self, x, y):
        self.close()
        values = list(self._values)
        if not values:
            return
        try:
            if not self._widget.winfo_ismapped():
                return
        except Exception:
            pass

        win = None
        try:
            win = tk.Toplevel()  # 挂到应用根窗口：对话框销毁不会级联销毁弹窗，grab 释放路径始终干净
        except Exception:
            try:
                win = tk.Toplevel(self._widget)
            except Exception:
                return
        self._win = win
        self._grab_tries = 0
        win.withdraw()
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
        except Exception:
            pass

        frame = tk.Frame(win, bg=LINE, highlightthickness=1, highlightbackground=LINE)
        frame.pack(fill="both", expand=True)
        lb = tk.Listbox(
            frame, bg=CARD, fg=INK, font=self._font, relief="flat", bd=0,
            highlightthickness=0, selectbackground=PRIMARY_SOFT, selectforeground=PRIMARY,
            activestyle="none", exportselection=False, cursor="hand2",
        )
        for v in values:
            lb.insert("end", "  " + v)
        lb.pack(side="left", fill="both", expand=True, padx=(1, 0), pady=1)
        sb = tk.Scrollbar(frame, command=lb.yview, width=12, relief="flat",
                          bg=GHOST, troughcolor=SUBCARD, activebackground=GHOST_HOVER)
        sb.pack(side="right", fill="y", pady=1, padx=(0, 1))
        lb.config(yscrollcommand=sb.set)
        self._lb = lb

        # 预选当前值并滚到可见位置
        try:
            cur = str(self._widget.get())
        except Exception:
            cur = ""
        if cur in values:
            lb.selection_set(values.index(cur))
            lb.see(values.index(cur))

        # 滚轮 / 悬停高亮 / 点击或回车选中 / Esc 或点击外部关闭
        lb.bind("<MouseWheel>", lambda e: lb.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        lb.bind("<Motion>", lambda e: (lb.selection_clear(0, "end"),
                                       lb.selection_set(lb.nearest(e.y))))
        lb.bind("<ButtonRelease-1>", lambda _e: self._choose())
        lb.bind("<Return>", lambda _e: self._choose())
        lb.bind("<Escape>", lambda _e: self.close())
        win.bind("<Escape>", lambda _e: self.close())
        win.bind("<Button-1>", self._on_click)
        # 若 grab 未能生效（极端环境），焦点离开时兜底关闭
        win.bind("<FocusOut>", lambda _e: win.after(150, self._close_if_unfocused))

        # 尺寸与位置：锚点直接取控件当前屏幕位置（避免外部传入坐标过期）；
        # 不够高时最多显示一屏；贴近屏幕下缘时向上弹出
        win.update_idletasks()
        n = max(1, len(values))
        row = max(1, round(lb.winfo_reqheight() / n))
        vis = min(n, max(5, self._max_height // row))
        w_px = max(self._widget.winfo_width(), lb.winfo_reqwidth() + 14)
        h_px = vis * row + 4
        try:
            sw = self._widget.winfo_screenwidth()
            sh = self._widget.winfo_screenheight()
        except Exception:
            sw, sh = 1920, 1080
        try:
            pos_x = self._widget.winfo_rootx()
            pos_y = self._widget.winfo_rooty() + self._widget.winfo_height() + 2
        except Exception:
            pos_x, pos_y = int(x), int(y)
        pos_x = min(max(8, pos_x), max(8, sw - w_px - 8))
        if pos_y + h_px > sh - 40:
            pos_y = max(8, self._widget.winfo_rooty() - h_px - 6)
        self._anchor = (self._widget.winfo_toplevel().winfo_rootx(),
                        self._widget.winfo_toplevel().winfo_rooty())
        win.geometry("%dx%d+%d+%d" % (w_px, h_px, pos_x, pos_y))
        win.deiconify()
        # 非阻塞上锁：等窗口映射完成后由重试成功；绝不阻塞事件循环（否则整个界面无响应）
        self._grab_win(win)
        lb.focus_set()

    def _grab_win(self, win):
        if self._win is not win:
            return
        try:
            if not self._widget.winfo_exists():
                return
        except Exception:
            return
        try:
            win.grab_set()
            self._grab_tries = 0
            return
        except Exception:
            pass
        self._grab_tries += 1
        if self._grab_tries < 15:
            win.after(50, lambda: self._grab_win(win))

    def _on_top_move(self):
        if self._win is None or self._anchor is None:
            return
        try:
            cur = (self._widget.winfo_toplevel().winfo_rootx(),
                   self._widget.winfo_toplevel().winfo_rooty())
        except Exception:
            return
        if cur != self._anchor:
            self.close()

    def _close_if_unfocused(self):
        if self._win is None:
            return
        try:
            if self._win.focus_displayof() is None:
                self.close()
        except Exception:
            pass

    def _on_click(self, event):
        # 局部 grab 生效时，点击下拉范围外的位置会把事件送到 Toplevel → 关闭
        if event.widget is self._win:
            self.close()

    def _choose(self):
        lb = self._lb
        if lb is None:
            return
        sel = lb.curselection()
        if not sel:
            return
        value = self._values[sel[0]]
        self.close()
        if self._command is not None:
            try:
                self._command(value)
            except Exception:
                pass

    def _on_owner_destroy(self, event):
        if event.widget is self._widget or event.widget is self._top:
            self.close()


class _SlotList(ctk.CTkScrollableFrame):
    """时段列表：用卡片行代替 Listbox，但保留原逻辑调用的 Listbox 接口。

    时段的增删、上下移、选中都通过 curselection / selection_set / selection_clear /
    delete / insert 操作，这里只换呈现方式（可点击选中、行内 ‹ › 调序、× 删除）。
    """

    def __init__(self, master, app):
        super().__init__(master, fg_color=CARD, corner_radius=10, scrollbar_button_color="#C9C6BE")
        self._app = app
        self._rows = []
        self._sel = None

    def _paint(self):
        for i, row in enumerate(self._rows):
            on = i == self._sel
            row.configure(fg_color=PRIMARY_SOFT if on else CARD, border_color=PRIMARY if on else LINE)

    def _select(self, idx):
        self._sel = idx
        self._paint()

    def delete(self, first=None, last=None):
        for row in self._rows:
            try:
                row.destroy()
            except Exception:
                pass
        self._rows = []
        self._sel = None

    def insert(self, index, text):
        idx = len(self._rows)
        slots = self._app._slot_draft if self._app._slot_draft is not None else self._app.time_slots
        if idx >= len(slots):
            return
        start, end = slots[idx]
        app = self._app
        row = ctk.CTkFrame(self, fg_color=CARD, corner_radius=8, border_width=1, border_color=LINE)
        row.pack(fill="x", padx=(2, 6), pady=3)
        num = ctk.CTkLabel(
            row, text=str(idx + 1), width=26, height=24, fg_color=SUBCARD, text_color=GOLD,
            corner_radius=7, font=app._font(size=11, bold=True, family=MONO),
        )
        num.pack(side="left", padx=(8, 12), pady=6)
        ctk.CTkLabel(row, text="%s – %s" % (start, end), text_color=INK, font=app._font(size=13, family=MONO)).pack(
            side="left", padx=(0, 12), pady=7
        )
        # 右侧从右到左：× 删除、› 下移、‹ 上移
        close = ctk.CTkLabel(row, text="×", text_color=MUTED, font=app._font(size=14), width=26, cursor="hand2")
        close.pack(side="right", padx=(0, 6))
        close.bind("<Button-1>", lambda _e, i=idx: app._remove_slot_at(i))
        dn = ctk.CTkLabel(row, text="›", text_color=MUTED, font=app._font(size=13, bold=True), width=24, cursor="hand2")
        dn.pack(side="right")
        dn.bind("<Button-1>", lambda _e, i=idx: (self.selection_set(i), app.move_slot(1)))
        up = ctk.CTkLabel(row, text="‹", text_color=MUTED, font=app._font(size=13, bold=True), width=24, cursor="hand2")
        up.pack(side="right")
        up.bind("<Button-1>", lambda _e, i=idx: (self.selection_set(i), app.move_slot(-1)))
        for w in (row, num):
            w.bind("<Button-1>", lambda _e, i=idx: self._select(i))
            w.configure(cursor="hand2")
        self._rows.append(row)
        self._paint()

    def curselection(self):
        if self._sel is not None and self._sel < len(self._rows):
            return (self._sel,)
        return ()

    def selection_set(self, index):
        if index == "end":
            index = len(self._rows) - 1
        if 0 <= index < len(self._rows):
            self._sel = index
            self._paint()

    def selection_clear(self, first=None, last=None):
        self._sel = None
        self._paint()


class QiZuo(ctk.CTk):
    PAGES = (
        ("target", "01", "预约目标"),
        ("account", "02", "账号与系统"),
        ("log", "03", "运行日志"),
    )

    def __init__(self):
        super().__init__(fg_color=BG)
        self.cfg = rush.load_config()
        self._sc = rush.schedule(self.cfg)  # 调度时刻（启动/检查/提交），界面文案统一引用
        self.rooms = []
        self.room_display = []
        self.last_result = rush.read_last()
        self.task_ok = False
        self.task_status = "ok"
        self.offset = None
        self._log_cache = None
        self._log_filter = "all"
        self._closing = False
        self._show_pw = False
        self._q = queue.Queue()
        self._page = None
        self._slot_draft = None  # 管理时段弹窗的草稿，保存才提交、关闭即丢弃

        self.title("栖座 · 图书馆座位助手")
        win_w, win_h = self._fit_window_size()
        self.geometry("%dx%d" % (win_w, win_h))
        self.minsize(860, 600)
        self._apply_icon(self)
        self._center_window(win_w, win_h)

        self._init_style()
        self._build_ui()
        self._load_values()
        # 首次使用（尚未保存密码）默认落到「账号与系统」页，避免找不到配置入口
        self._show_page("account" if not rush.has_password() else "target")

        self.bind("<Configure>", self._on_resize_wrap)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(50, self._drain)
        self.after(80, self._bring_front)
        self.after(200, self._startup)
        self._tick()
        self.after(1500, self._poll_log)
        self.after(5000, self._poll_status)

    def _on_resize_wrap(self, event):
        """窗口缩放时按主区实际宽度调整长文案换行，避免小窗口下文字溢出/被裁。"""
        if event.widget is not self:
            return
        main_w = max(360, event.width - SIDE_W - 64)  # 额外扣掉滚动区宽度（滚动条 + 内边距）
        for label, ratio, minimum in getattr(self, "_wrap_labels", []):
            try:
                if label.winfo_exists():
                    label.configure(wraplength=max(minimum, int(main_w * ratio)))
            except Exception:
                pass
        alert = getattr(self, "alert_text", None)
        if alert is not None:
            try:
                alert.configure(wraplength=max(240, main_w - 60))
            except Exception:
                pass

    # ---------- 基础 ----------
    def _fit_window_size(self):
        """默认窗口尺寸以 1080×740 为准，但按屏幕可用范围收缩，适配小屏笔记本。"""
        try:
            scaling = ctk.ScalingTracker.get_window_scaling(self) or 1.0
        except Exception:
            scaling = 1.0
        try:
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        except Exception:
            sw, sh = 1920, 1080
        w_px = min(1192, max(940, sw - 48))
        h_px = min(817, max(660, sh - 110))
        return round(w_px / scaling), round(h_px / scaling)

    def _center_window(self, w, h):
        try:
            sw = self.winfo_screenwidth()
            sh = self.winfo_screenheight()
            x = max(20, (sw - w) // 2)
            y = max(16, min(48, (sh - h) // 2 - 24))
            self.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            pass

    def _bring_front(self):
        try:
            self.lift()
            self.attributes("-topmost", True)
            self.focus_force()
            self.after(700, lambda: self.attributes("-topmost", False))
        except Exception:
            pass

    def _find_icon_path(self):
        candidates = [APP_DIR / "app.ico", BASE_DIR / "app.ico"]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.insert(0, Path(meipass) / "app.ico")
        for ico in candidates:
            if ico.exists():
                return ico
        return None

    def _apply_icon(self, win):
        ico = self._find_icon_path()
        if ico is not None:
            try:
                win.iconbitmap(str(ico))
                return
            except Exception:
                pass
        if win is self:
            try:
                img = tk.PhotoImage(width=32, height=32)
                img.put(PRIMARY, to=(0, 0, 32, 32))
                img.put("#E6AB4A", to=(20, 4, 28, 12))
                img.put("#F7FAFD", to=(9, 9, 23, 21))
                self.iconphoto(True, img)
                self._icon = img
            except Exception:
                pass

    def _init_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "QiZuo.Treeview",
            background=CARD,
            fieldbackground=CARD,
            foreground=INK,
            rowheight=32,
            borderwidth=0,
            font=(FONT, 10),
        )
        style.configure(
            "QiZuo.Treeview.Heading",
            background=SUBCARD,
            foreground=MUTED,
            relief="flat",
            padding=(10, 8),
            font=(FONT, 9, "bold"),
        )
        style.map(
            "QiZuo.Treeview",
            background=[("selected", PRIMARY_SOFT)],
            foreground=[("selected", PRIMARY)],
            fieldbackground=[("selected", PRIMARY_SOFT)],
        )

    def _font(self, size=13, bold=False, family=FONT):
        # 字体对象缓存：界面有数百处 _font 调用，重复创建 CTkFont 是启动耗时大头之一
        key = (family, int(size), bool(bold))
        cache = self.__dict__.setdefault("_font_cache", {})
        f = cache.get(key)
        if f is None:
            f = ctk.CTkFont(family=family, size=size, weight="bold" if bold else "normal")
            cache[key] = f
        return f

    def _label(self, parent, text, size=12, color=MUTED, bold=False, family=FONT, **kw):
        return ctk.CTkLabel(
            parent,
            text=text,
            font=self._font(size=size, bold=bold, family=family),
            text_color=color,
            anchor="w",
            justify="left",
            **kw,
        )

    def _entry(self, parent, var=None, show="", placeholder="", height=38):
        kw = dict(
            show=show,
            placeholder_text=placeholder,
            height=height,
            corner_radius=8,
            border_width=1,
            fg_color=CARD,
            border_color=LINE,
            text_color=INK,
            placeholder_text_color=MUTED2,
            font=self._font(size=12),
        )
        if var is not None:
            kw["textvariable"] = var
        entry = ctk.CTkEntry(parent, **kw)
        entry.bind("<FocusIn>", lambda _e: entry.configure(border_color=PRIMARY))
        entry.bind("<FocusOut>", lambda _e: entry.configure(border_color=LINE))
        return entry

    def _combo(self, parent, variable, values=None, command=None, readonly=False, size=12, family=FONT):
        kw = dict(
            variable=variable,
            values=values or [],
            command=command,
            height=38,
            corner_radius=8,
            border_width=1,
            fg_color=CARD,
            border_color=LINE,
            button_color=SUBCARD,
            button_hover_color=GHOST_HOVER,
            dropdown_fg_color=CARD,
            dropdown_hover_color=PRIMARY_SOFT,
            dropdown_text_color=INK,
            text_color=INK,
            font=self._font(size=size, family=family),
            dropdown_font=self._font(size=size, family=family),
        )
        if readonly:
            kw["state"] = "readonly"
        combo = ctk.CTkComboBox(parent, **kw)
        combo._entry.bind("<FocusIn>", lambda _e: combo.configure(border_color=PRIMARY))
        combo._entry.bind("<FocusOut>", lambda _e: combo.configure(border_color=LINE))
        return combo

    def _attach_scroll_dropdown(self, widget):
        """把控件自带的系统菜单下拉替换为可滚轮滚动的列表；选中后的赋值与联动行为不变。"""
        font = getattr(widget, "_dropdown_font", None) or getattr(widget, "_font", None)
        try:
            scaling = ctk.ScalingTracker.get_widget_scaling(self) or 1.0
            size = abs(int(font.cget("size")))
            font = (font.actual("family"), -max(9, round(size * scaling)))
        except Exception:
            font = (FONT, -12)
        dd = _ScrollDropdown(widget)
        dd.configure(
            values=list(getattr(widget, "_values", [])),
            command=getattr(widget, "_dropdown_callback", None),
            font=font,
        )
        widget._dropdown_menu = dd
        return dd

    def _button(self, parent, text, command, kind="primary", height=34, width=0, size=12):
        palettes = {
            "primary": dict(
                fg_color=PRIMARY,
                hover_color=PRIMARY_HOVER,
                text_color="#FFFFFF",
                border_width=1,
                border_color=PRIMARY,
            ),
            "soft": dict(
                fg_color=PRIMARY_SOFT,
                hover_color="#DDE1FA",
                text_color=PRIMARY,
                border_width=1,
                border_color=PRIMARY_BORDER,
            ),
            "ghost": dict(
                fg_color=GHOST,
                hover_color=GHOST_HOVER,
                text_color=INK,
                border_width=1,
                border_color=GHOST_BORDER,
            ),
            "danger": dict(
                fg_color=DANGER,
                hover_color=DANGER_HOVER,
                text_color="#FFFFFF",
                border_width=1,
                border_color=DANGER,
            ),
            "danger_soft": dict(
                fg_color="#FBE9E9",
                hover_color="#F7DCDC",
                text_color=DANGER,
                border_width=1,
                border_color="#EFC3C3",
            ),
            "side": dict(
                fg_color=SIDE_HOVER,
                hover_color="#2A3142",
                text_color=SIDE_INK,
                border_width=1,
                border_color=SIDE_BORDER,
            ),
            "danger_side": dict(
                fg_color="#3B1F27",
                hover_color="#4D2832",
                text_color="#FFB4B4",
                border_width=1,
                border_color="#8A3E4B",
            ),
        }
        p = palettes.get(kind, palettes["primary"])
        btn = ctk.CTkButton(
            parent,
            text=text,
            command=command,
            height=height,
            width=width,
            corner_radius=8,
            font=self._font(size=size, bold=(kind in ("primary", "danger_side"))),
            text_color_disabled="#9AA1AD",
            cursor="hand2",
            **p,
        )
        btn._kind = kind
        btn._palette = p
        # 键盘 Tab 焦点环：边框变深，失焦还原（边框恒为 1px，不引起布局跳动）
        focus_border = PRIMARY_HOVER if kind in ("primary", "soft") else INK
        if kind == "side":
            focus_border = SIDE_PRI
        elif kind == "danger_side":
            focus_border = "#FFB4B4"
        btn.bind("<FocusIn>", lambda _e, b=btn, c=focus_border: b.configure(border_color=c))
        btn.bind("<FocusOut>", lambda _e, b=btn, c=p["border_color"]: b.configure(border_color=c))
        return btn

    def _enable(self, btn, on):
        p = getattr(btn, "_palette", None)
        if on:
            if p:
                btn.configure(state="normal", fg_color=p["fg_color"], text_color=p["text_color"],
                              border_color=p["border_color"], cursor="hand2")
            else:
                btn.configure(state="normal", cursor="hand2")
        else:
            # 禁用态：浅灰底 + 浅边框 + 箭头光标，与可点状态一眼可分；侧边栏用深色禁用配色（保持可读）
            if getattr(btn, "_kind", "") in ("side", "danger_side"):
                btn.configure(state="disabled", fg_color="#1F2533", text_color_disabled="#8A93A6",
                              border_color="#2E3647", cursor="arrow")
            else:
                btn.configure(state="disabled", fg_color="#ECEAE4", text_color_disabled="#9AA1AD",
                              border_color=GHOST_BORDER, cursor="arrow")

    @staticmethod
    def _hoverable(label, hover_color=DANGER, rest_color=MUTED):
        """给可点击小图标（×/‹/›）加悬停变色，提示可点。"""
        label.bind("<Enter>", lambda _e: label.configure(text_color=hover_color))
        label.bind("<Leave>", lambda _e: label.configure(text_color=rest_color))
        return label

    def _badge(self, parent, text, fg=MUTED, bg=PRIMARY_SOFT):
        return ctk.CTkLabel(
            parent,
            text=text,
            font=self._font(size=10, bold=True),
            text_color=fg,
            fg_color=bg,
            corner_radius=11,
            height=22,
            padx=10,
        )

    @staticmethod
    def _plain(parent, bg, **kw):
        """纯布局透明容器：用原生 tk.Frame 代替无圆角 CTkFrame，省掉 Canvas 开销。"""
        return tk.Frame(parent, bg=bg, bd=0, highlightthickness=0, **kw)

    def _card(self, parent):
        outer = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=12, border_width=1, border_color=LINE)
        inner = self._plain(outer, CARD)
        inner.pack(fill="both", expand=True, padx=18, pady=10)
        return outer, inner

    def _card_head(self, parent, title, desc=None):
        """卡片标题行：左侧标题 + 说明，右侧返回一个容器放按钮 / 徽章。"""
        head = self._plain(parent, CARD)
        head.pack(fill="x")
        left = self._plain(head, CARD)
        left.pack(side="left", fill="x", expand=True)
        self._label(left, title, size=14, color=INK, bold=True).pack(anchor="w")
        if desc:
            self._label(left, desc, size=11, color=MUTED2).pack(anchor="w", pady=(1, 0))
        right = self._plain(head, CARD, width=1, height=1)
        right.pack(side="right")
        return right

    def _divider(self, parent, pady=8):
        tk.Frame(parent, bg=LINE, height=1, bd=0, highlightthickness=0).pack(fill="x", pady=pady)

    # ---------- 界面构建 ----------

    def _build_ui(self):
        root = self._plain(self, BG)
        root.pack(fill="both", expand=True)
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)

        side = ctk.CTkFrame(root, fg_color=SIDE, corner_radius=0, width=SIDE_W)
        side.grid(row=0, column=0, sticky="nswe")
        side.pack_propagate(False)
        self._build_sidebar(side)

        main = ctk.CTkFrame(root, fg_color=BG, corner_radius=0)
        main.grid(row=0, column=1, sticky="nswe")
        host = self._plain(main, BG)
        host.pack(fill="both", expand=True, padx=24, pady=14)
        host.rowconfigure(0, weight=1)
        host.columnconfigure(0, weight=1)
        self._pages_host = host
        self.pages = {}
        for key, _num, _title in self.PAGES:
            page = self._plain(host, BG)
            page.grid(row=0, column=0, sticky="nsew")
            self.pages[key] = page

        self._wrap_labels = []  # (label, 占主区宽度比例, 最小值)，缩放时动态换行
        self._pages_built = set()
        self._page_builders = {
            "target": self._build_target_page,
            "account": self._build_account_page,
            "log": self._build_log_page,
        }
        # 首屏只构建「预约目标」；账号 / 日志页等第一次切过去时再构建（启动少建约 40% 控件）
        self._build_page("target")
        self._build_alert_bar(main)
        self._show_page("target")

    def _build_page(self, key):
        """页面懒构建：只建要显示的页，其余首次切换时再建。"""
        if key in self._pages_built:
            return
        builder = self._page_builders.get(key)
        if builder is None:
            return
        self._pages_built.add(key)
        builder(self.pages[key])
        self._after_page_built(key)

    def _after_page_built(self, key):
        """后建页面建好后，把已经算好的状态回填到它的控件上。"""
        if key == "account":
            uv = getattr(self, "user_var", None)
            if uv is not None:
                uv.set(str((self.cfg.get("account") or {}).get("username") or ""))
            self._refresh_cred()
            if getattr(self, "_task_checked", False):
                self._refresh_task(self.task_status)
            self._refresh_last()
            self._refresh_offset_label()
        elif key == "log":
            self._poll_log()

    # —— 侧边栏：品牌 / 今日状态 / 导航 / 系统状态 / 运行状态 ——

    def _build_sidebar(self, side):
        brand = self._plain(side, SIDE)
        brand.pack(fill="x", padx=18, pady=(18, 12))

        logo_img = None
        ico = self._find_icon_path()
        if ico is not None:
            try:
                with Image.open(ico) as im:
                    pil_img = im.convert("RGBA").resize((40, 40), Image.Resampling.LANCZOS)
                logo_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(40, 40))
                self._header_logo_img = logo_img
            except Exception:
                logo_img = None

        if logo_img is not None:
            ctk.CTkLabel(brand, text="", image=logo_img).pack(side="left")
        else:
            logo = ctk.CTkFrame(
                brand, fg_color=SIDE_ACTIVE, width=40, height=40, corner_radius=10,
                border_width=1, border_color=SIDE_BORDER
            )
            logo.pack(side="left")
            logo.pack_propagate(False)
            ctk.CTkLabel(
                logo, text="栖", text_color=SIDE_INK,
                font=self._font(size=15, bold=True),
            ).pack(expand=True)

        titles = self._plain(brand, SIDE)
        titles.pack(side="left", fill="x", expand=True, padx=(12, 0))
        ctk.CTkLabel(
            titles, text="栖座", text_color=SIDE_INK,
            font=self._font(size=15, bold=True), anchor="w"
        ).pack(anchor="w")
        ctk.CTkLabel(
            titles, text="图书馆座位 · 每日自动预约", text_color=SIDE_MUTED,
            font=self._font(size=11), anchor="w"
        ).pack(anchor="w")

        self._build_hero(side)
        self._build_nav(side)

        # 弹性间隔：用不占请求高度的 tk.Frame，避免空 CTkFrame 默认 200px 把底部区块挤出窗口
        tk.Frame(side, bg=SIDE, height=1, width=1).pack(fill="both", expand=True)

        self._build_side_system(side)

        status_row = ctk.CTkFrame(side, fg_color="transparent", height=22)
        status_row.pack(fill="x", padx=20, pady=(10, 16))
        status_row.pack_propagate(False)
        self.status_dot = tk.Canvas(status_row, width=10, height=10, bg=SIDE, highlightthickness=0)
        self.status_dot.pack(side="left", padx=(2, 8))
        self.dot_id = self.status_dot.create_oval(1, 1, 9, 9, fill="#5FD1A4", outline="")
        self.status_text = ctk.CTkLabel(
            status_row, text="就绪", text_color=SIDE_MUTED, font=self._font(size=11), anchor="w"
        )
        self.status_text.pack(side="left")
        # 状态行可点击：跳到「运行日志」页查看详情
        for w in (status_row, self.status_dot, self.status_text):
            w.configure(cursor="hand2")
            w.bind("<Button-1>", lambda _e: self._show_page("log"))

    def _build_hero(self, side):
        """今日状态：是否已激活、倒计时、保存 / 取消入口 —— 整个程序最高层级的信息。"""
        box = ctk.CTkFrame(side, fg_color=SIDE_CARD, corner_radius=14, border_width=1, border_color=SIDE_BORDER)
        box.pack(fill="x", padx=14, pady=(0, 14))
        self.daily_accent = ctk.CTkFrame(box, fg_color=WARN, width=4, corner_radius=2)
        self.daily_accent.pack(side="left", fill="y", padx=(7, 0), pady=14)
        inner = self._plain(box, SIDE_CARD)
        inner.pack(side="left", fill="both", expand=True, padx=(10, 12), pady=12)

        # 第一行：状态徽标（左）+ 保存时间（右）
        top_row = self._plain(inner, SIDE_CARD)
        top_row.pack(fill="x")
        self.countdown_pill = self._badge(top_row, "", fg=SIDE_WARN, bg=SIDE_WARN_BG)
        self.countdown_pill.pack(side="left")
        self.daily_meta = self._label(top_row, "", size=10, color=SIDE_MUTED, family=MONO, height=22)
        self.daily_meta.pack(side="right")

        # 第二行：圆点 + 状态标题（占满整行，不再被保存时间挤压）
        head = self._plain(inner, SIDE_CARD)
        head.pack(fill="x", pady=(8, 0))
        self.daily_dot = ctk.CTkLabel(head, text="●", width=12, height=22, text_color=WARN, font=self._font(size=9))
        self.daily_dot.pack(side="left")
        self.daily_title = self._label(head, "今日任务未激活", size=13, color=SIDE_INK, bold=True, wraplength=235)
        self.daily_title.pack(side="left", padx=(2, 0))

        self.countdown_title = self._label(inner, "距下一次自动提交", size=11, color=SIDE_MUTED)
        self.countdown_title.pack(anchor="w", pady=(8, 0))
        self.countdown_var = tk.StringVar(value="--:--:--")
        self.countdown_label = ctk.CTkLabel(
            inner, textvariable=self.countdown_var, text_color=SIDE_INK, anchor="w",
            font=self._font(size=32, bold=True, family=MONO),
        )
        self.countdown_label.pack(anchor="w")
        # 说明文字固定高度（两行），避免不同状态切换时导航上下跳动
        self.daily_desc = self._label(inner, "", size=11, color=SIDE_MUTED, wraplength=235, height=36)
        self.daily_desc.pack(anchor="w", pady=(5, 0))

        # 操作区：整行按钮，主操作在上、取消在下；取消按钮始终可见，未激活时灰色禁用
        actions = self._plain(inner, SIDE_CARD)
        actions.pack(fill="x", pady=(9, 0))
        self.daily_save_btn = self._button(
            actions, "去配置目标", self._daily_save_action, "primary", height=34, width=0, size=12
        )
        self.daily_cancel_btn = self._button(
            actions, "✕  取消今日任务", self.cancel_today, "danger_side", height=32, width=0, size=12
        )
        self.daily_cancel_btn.pack(fill="x")
        # 计划任务未安装 / 路径失效时的入口（由 _sync_hero_task_cta 控制显隐）
        self._hero_actions = actions
        self.hero_task_cta = self._label(inner, "", size=11, color=SIDE_WARN, bold=True, cursor="hand2")
        self.hero_task_cta.bind("<Button-1>", lambda _e: self._show_page("account"))

        tk.Frame(inner, bg=SIDE_BORDER, height=1, bd=0, highlightthickness=0).pack(fill="x", pady=(10, 6))
        last_head = self._plain(inner, SIDE_CARD)
        last_head.pack(fill="x")
        self._label(last_head, "最近执行结果", size=10, color=SIDE_MUTED, bold=True).pack(side="left")
        self.last_time_label = self._label(last_head, "", size=10, color=SIDE_MUTED, family=MONO)
        self.last_time_label.pack(side="right")
        self.last_text = self._label(inner, "尚未运行", size=11, color=SIDE_INK, wraplength=235)
        self.last_text.pack(anchor="w", pady=(1, 0))

    def _build_nav(self, side):
        self._label(side, "导航", size=10, color=SIDE_FAINT, bold=True).pack(anchor="w", padx=24, pady=(0, 6))
        self._nav_items = {}
        for key, num, title in self.PAGES:
            row = ctk.CTkFrame(side, fg_color="transparent", corner_radius=10, height=42)
            row.pack(fill="x", padx=14, pady=2)
            row.pack_propagate(False)
            accent = ctk.CTkFrame(row, fg_color=SIDE_BORDER, width=3, height=18, corner_radius=2)
            accent.pack(side="left", padx=(6, 0))
            num_lbl = ctk.CTkLabel(
                row, text=num, width=26, anchor="w", text_color=SIDE_FAINT,
                font=self._font(size=10, bold=True, family=MONO),
            )
            num_lbl.pack(side="left", padx=(6, 0))
            title_lbl = ctk.CTkLabel(
                row, text=title, anchor="w", text_color=SIDE_MUTED,
                font=self._font(size=13),
            )
            title_lbl.pack(side="left", padx=(4, 0))
            self._nav_items[key] = {"row": row, "accent": accent, "num": num_lbl, "title": title_lbl}
            # CTkFrame/CTkLabel 的可见区域是内部 canvas / label，事件要绑到它们上面
            targets = [row, accent, num_lbl, title_lbl]
            for w in (row, accent):
                c = getattr(w, "_canvas", None)
                if c is not None:
                    targets.append(c)
            for w in targets:
                w.configure(cursor="hand2")
                w.bind("<Button-1>", lambda _e, k=key: self._show_page(k))
                w.bind("<Enter>", lambda _e, k=key: self._nav_hover(k, True))
                w.bind("<Leave>", lambda _e, k=key: self._nav_hover(k, False))
            # 键盘可达：画布可 Tab 聚焦，Enter / 空格切页，聚焦时高亮左侧强调条
            nav_canvas = getattr(row, "_canvas", None)
            if nav_canvas is not None:
                nav_canvas.configure(takefocus=1)
                nav_canvas.bind("<FocusIn>", lambda _e, k=key: self._nav_focus(k, True))
                nav_canvas.bind("<FocusOut>", lambda _e, k=key: self._nav_focus(k, False))
                nav_canvas.bind("<Return>", lambda _e, k=key: self._show_page(k))
                nav_canvas.bind("<space>", lambda _e, k=key: self._show_page(k))

    def _nav_hover(self, key, inside):
        item = self._nav_items.get(key)
        if not item or key == getattr(self, "_page", None):
            return
        item["row"].configure(fg_color=SIDE_HOVER if inside else "transparent")

    def _nav_focus(self, key, inside):
        item = self._nav_items.get(key)
        if not item:
            return
        on = key == getattr(self, "_page", None)
        if inside:
            item["accent"].configure(fg_color=SIDE_PRI)
            item["title"].configure(text_color=SIDE_INK)
        elif not on:
            item["accent"].configure(fg_color=SIDE_BORDER)
            item["title"].configure(text_color=SIDE_MUTED)

    def _build_side_system(self, side):
        box = ctk.CTkFrame(side, fg_color=SIDE_CARD, corner_radius=12, border_width=1, border_color=SIDE_BORDER)
        box.pack(fill="x", padx=14)
        inner = self._plain(box, SIDE_CARD)
        inner.pack(fill="x", padx=12, pady=10)

        r1 = self._plain(inner, SIDE_CARD)
        r1.pack(fill="x")
        self._label(r1, "计划任务", size=11, color=SIDE_MUTED).pack(side="left")
        self.task_badge = self._badge(r1, "", fg=SIDE_MUTED, bg=SIDE_HOVER)
        self.task_badge.pack(side="right")

        r2 = self._plain(inner, SIDE_CARD)
        r2.pack(fill="x", pady=(6, 0))
        self._label(r2, "时钟偏移", size=11, color=SIDE_MUTED).pack(side="left")
        self.offset_btn = ctk.CTkButton(
            r2,
            text="服务器 +--",
            command=lambda: self.load_offset(manual=True),
            height=24,
            width=112,
            corner_radius=12,
            fg_color=SIDE_HOVER,
            hover_color="#2A3142",
            border_width=1,
            border_color=SIDE_BORDER,
            text_color=SIDE_INK,
            font=self._font(size=10, family=MONO),
        )
        self.offset_btn.pack(side="right")

    # —— 全局失败横幅 ——
    def _build_alert_bar(self, main):
        self.alert_bar = ctk.CTkFrame(
            main, fg_color="#FBE9E9", corner_radius=10, border_width=1, border_color="#EFC3C3"
        )
        inner = self._plain(self.alert_bar, "#FBE9E9")
        inner.pack(fill="x", padx=14, pady=8)
        self.alert_text = self._label(inner, "", size=12, color=DANGER, wraplength=760)
        self.alert_text.pack(side="left", fill="x", expand=True)
        close = ctk.CTkLabel(
            inner, text="×", text_color=DANGER, font=self._font(size=14, bold=True), width=24, cursor="hand2"
        )
        close.pack(side="right")
        close.bind("<Button-1>", lambda _e: self._hide_alert())

    def _show_alert(self, err):
        """操作失败时在主区域顶部显示横幅，8 秒后自动消失（也可点击 × 关闭）。"""
        if self._closing:
            return
        text = str(err)
        if len(text) > 200:
            text = text[:200] + "…"
        self.alert_text.configure(text=text)
        if not self.alert_bar.winfo_manager():
            self.alert_bar.pack(side="top", fill="x", before=self._pages_host)
        if getattr(self, "_alert_after", None):
            try:
                self.after_cancel(self._alert_after)
            except Exception:
                pass
        self._alert_after = self.after(8000, self._hide_alert)

    def _hide_alert(self):
        self._alert_after = None
        try:
            if self.alert_bar.winfo_manager():
                self.alert_bar.pack_forget()
        except Exception:
            pass

    def _daily_save_action(self):
        # 已在目标页时直接保存激活，避免点了没反应的「假操作」
        if self._page == "target":
            self.save_target()
        else:
            self._show_page("target")

    def _sync_daily_save_btn(self):
        btn = getattr(self, "daily_save_btn", None)
        if btn is not None and btn.winfo_exists():
            btn.configure(text="保存并激活" if self._page == "target" else "去配置目标")

    def _show_page(self, key):
        self._build_page(key)
        self._page = key
        self._sync_daily_save_btn()
        for k, page in self.pages.items():
            if k == key:
                page.tkraise()
        for k, item in self._nav_items.items():
            on = k == key
            item["row"].configure(fg_color=SIDE_ACTIVE if on else "transparent")
            item["accent"].configure(fg_color=SIDE_PRI if on else SIDE_BORDER)
            item["num"].configure(text_color=SIDE_PRI if on else SIDE_FAINT)
            item["title"].configure(
                text_color=SIDE_INK if on else SIDE_MUTED,
                font=self._font(size=13, bold=on),
            )

    def _make_scroll_page(self, page, name=None):
        """页面内容包一层垂直滚动区（小屏 / 内容多时可滚动），返回滚动区作为子控件 parent。"""
        sc = ctk.CTkScrollableFrame(
            page, fg_color="transparent", corner_radius=0,
            scrollbar_fg_color=BG,
            scrollbar_button_color="#D8D6CE",
            scrollbar_button_hover_color="#C2C0B7",
        )
        sc.pack(fill="both", expand=True)
        if name:
            setattr(self, name, sc)
        return sc

    def _page_header(self, page, title, subtitle):
        head = self._plain(page, BG)
        head.pack(fill="x", pady=(0, 10))
        left = self._plain(head, BG)
        left.pack(side="left", fill="x", expand=True)
        self._label(left, title, size=20, color=INK, bold=True).pack(anchor="w")
        self._label(left, subtitle, size=12, color=MUTED).pack(anchor="w", pady=(2, 0))
        right = self._plain(head, BG, width=1, height=1)
        right.pack(side="right")
        return right, head

    # —— 页面一：预约目标 ——

    def _build_target_page(self, page):
        # 底部主操作条先 pack（side=bottom），避免被中间的弹性卡片挤掉
        bar = self._plain(page, BG)
        bar.pack(side="bottom", fill="x")
        self.save_target_btn = self._button(bar, "保存并激活", self.save_target, "primary", height=42, width=132, size=14)
        self.save_target_btn.pack(side="left")
        self.dirty_hint = self._label(bar, "", size=11, color=WARN, bold=True)
        self.dirty_hint.pack(side="left", padx=(12, 0))
        self._label(
            bar, "保存即激活今日任务：%s 校验通过后，今晚 %s 自动预约次日座位"
            % (self._sc["taskStart"], self._sc["book"]), size=11, color=MUTED2
        ).pack(side="left", padx=(14, 0))

        page = self._make_scroll_page(page, "scroll_target")
        right, head = self._page_header(page, "预约目标", "设置房间、优先级座位与预约时段 · 保存后即激活今日的自动预约")
        self._target_head = head
        self.dry_btn = self._button(right, "试运行", self.dry_run, "ghost", height=34, width=84)
        self.dry_btn.pack(side="left", padx=(0, 8))
        self.book_btn = self._button(right, "立即预约", self.book_now, "danger", height=36, width=100)
        self.book_btn.pack(side="left")

        # 首次使用引导条：尚未保存密码时显示在页头上方（由 _refresh_cred 控制显隐）
        self.guide_bar = ctk.CTkFrame(
            page, fg_color=WARN_SOFT, corner_radius=10, border_width=1, border_color="#EDD9B8"
        )
        guide_inner = self._plain(self.guide_bar, WARN_SOFT)
        guide_inner.pack(fill="x", padx=14, pady=8)
        self._label(
            guide_inner, "首次使用：请先填写学号与密码并保存，再回来配置目标座位", size=12, color=WARN
        ).pack(side="left", fill="x", expand=True)
        self.guide_btn = self._button(guide_inner, "去设置账号", lambda: self._show_page("account"), "soft", height=28, width=92, size=11)
        self.guide_btn.pack(side="right")

        # 房间（单行：标题 + 下拉 + 刷新）
        card, body = self._card(page)
        card.pack(fill="x", pady=(0, 8))
        room_row = self._plain(body, CARD)
        room_row.pack(fill="x")
        self._label(room_row, "房间", size=14, color=INK, bold=True, width=48).pack(side="left", padx=(0, 10))
        self.room_var = tk.StringVar()
        self.room_combo = self._combo(
            room_row, self.room_var, readonly=True, size=13,
            command=lambda _v: self.load_seat_names(),
        )
        self._attach_scroll_dropdown(self.room_combo)
        self.room_combo.pack(side="left", fill="x", expand=True)
        self.refresh_room_btn = self._button(room_row, "刷新房间", self.load_rooms, "ghost", height=38, width=92, size=11)
        self.refresh_room_btn.pack(side="left", padx=(8, 0))

        # 优先级座位
        card, body = self._card(page)
        card.pack(fill="x", pady=(0, 8))
        head_right = self._card_head(body, "优先级座位", "按顺序依次尝试：首选 → 备选；输入座位号回车即可添加")
        self.clear_seats_btn = self._button(head_right, "清空", self.clear_chain, "ghost", height=30, width=60, size=11)
        self.clear_seats_btn.pack(side="right", padx=(8, 0))
        self.pick_btn = self._button(head_right, "选座", self.open_seat_picker, "soft", height=30, width=72, size=11)
        self.pick_btn.pack(side="right")
        self.seat_count_label = self._label(head_right, "", size=11, color=PRIMARY, bold=True)
        self.seat_count_label.pack(side="right", padx=(0, 10))

        self.search_var = tk.StringVar()
        self.search_combo = self._combo(body, self.search_var, command=self._search_selected)
        self._attach_scroll_dropdown(self.search_combo)
        self.search_combo.pack(fill="x", pady=(10, 0))
        self.search_combo._entry.bind("<KeyRelease>", self._filter_seats)
        self.search_combo._entry.bind("<Return>", self._search_enter)
        self.search_combo._entry.bind("<FocusIn>", lambda _e: self._sync_search_ph(focused=True))
        self.search_combo._entry.bind("<FocusOut>", lambda _e: self._sync_search_ph(focused=False))

        self.search_ph = tk.Label(
            self.search_combo, text="输入座位号后回车添加，或点击右侧箭头从列表选择",
            bg=CARD, fg=MUTED2, font=(FONT, 10), cursor="xterm"
        )
        self.search_ph.place(x=10, rely=0.5, anchor="w")
        self.search_ph.bind("<Button-1>", lambda _e: self.search_combo._entry.focus_set())

        self.chain_well = ctk.CTkFrame(body, fg_color=SUBCARD, corner_radius=10, border_width=1, border_color=LINE)
        self.chain_well.pack(fill="x", pady=(10, 0))
        self.chain_box = self._plain(self.chain_well, SUBCARD)
        self.chain_box.pack(fill="x", padx=8, pady=7)

        # 预约时段
        card, body = self._card(page)
        card.pack(fill="x", pady=(0, 8))
        head_right = self._card_head(body, "预约时段", "只约次日 · 时段按 10 分钟一档选择 · 每个时段整段提交 1 次，中间空档不占用")
        self.slots_btn = self._button(head_right, "管理时段", self.open_slot_editor, "soft", height=30, width=88, size=11)
        self.slots_btn.pack()
        self.slots_well = ctk.CTkFrame(body, fg_color=SUBCARD, corner_radius=10, border_width=1, border_color=LINE)
        self.slots_well.pack(fill="x", pady=(10, 0))
        self.slots_box = self._plain(self.slots_well, SUBCARD)
        self.slots_box.pack(fill="x", padx=8, pady=7)

        # 明日执行预览（弹性填充；日期 / 座位 / 时段三列摘要）
        card, body = self._card(page)
        card.pack(fill="both", expand=True)
        head_right = self._card_head(body, "明日执行预览")
        self.plan_badge = self._badge(head_right, "今晚不提交", fg=WARN, bg=WARN_SOFT)
        self.plan_badge.pack()
        cols = self._plain(body, CARD)
        cols.pack(fill="x", pady=(8, 0))
        cols.columnconfigure(0, weight=0)
        cols.columnconfigure(1, weight=2)
        cols.columnconfigure(2, weight=1)
        for i, lab in enumerate(("日期 / 房间", "座位", "时段")):
            self._label(cols, lab, size=10, color=MUTED2, bold=True).grid(
                row=0, column=i, sticky="w", padx=(0, 16), pady=(0, 1)
            )
        self.plan_head = self._label(cols, "—", size=13, color=INK, bold=True)
        self.plan_head.grid(row=1, column=0, sticky="nw", padx=(0, 16))
        self.plan_seats = self._label(cols, "—", size=12, color=PRIMARY, bold=True, wraplength=300)
        self.plan_seats.grid(row=1, column=1, sticky="nw", padx=(0, 16))
        self.plan_slots = self._label(cols, "—", size=11, color=MUTED, wraplength=250)
        self.plan_slots.grid(row=1, column=2, sticky="nw")
        # 卡片随窗口拉高时，底部锚一行状态提示，避免下半截全是空白
        foot = self._plain(body, CARD)
        foot.pack(side="bottom", fill="x", pady=(10, 0))
        tk.Frame(foot, bg=LINE, height=1, bd=0, highlightthickness=0).pack(fill="x", pady=(0, 8))
        self.plan_hint = self._label(foot, "", size=11, color=MUTED2, wraplength=640)
        self.plan_hint.pack(anchor="w")
        self._wrap_labels += [(self.plan_seats, 0.42, 180), (self.plan_slots, 0.30, 140),
                              (self.plan_hint, 0.92, 260)]

    # —— 页面二：账号与系统 ——

    def _build_account_page(self, page):
        page = self._make_scroll_page(page, "scroll_account")
        self._page_header(page, "账号与系统", "登录凭证经 Windows DPAPI 加密保存在本机 · 计划任务与服务器时钟")
        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x")
        row.columnconfigure(0, weight=11, uniform="acct")
        row.columnconfigure(1, weight=9, uniform="acct")
        row.rowconfigure(0, weight=1)
        self._build_account(row)
        self._build_system(row)
        self._build_flow(page)

    def _build_account(self, parent):
        card, body = self._card(parent)
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        head_right = self._card_head(body, "登录账号", "学校统一认证账号，用于 %s 登录检查与 %s 提交预约"
                       % (self._sc["check"], self._sc["book"]))
        self.cred_badge = self._badge(head_right, "", fg=MUTED, bg=GHOST)
        self.cred_badge.pack()

        self._label(body, "学号 / 账号", size=12, color=MUTED).pack(anchor="w", pady=(12, 0))
        self.user_var = tk.StringVar()
        self.user_entry = self._entry(body, self.user_var, placeholder="输入学号")
        self.user_entry.pack(fill="x", pady=(4, 0))

        self._label(body, "密码", size=12, color=MUTED).pack(anchor="w", pady=(10, 0))
        pw_row = ctk.CTkFrame(body, fg_color="transparent")
        pw_row.pack(fill="x", pady=(4, 0))
        self.pass_entry = self._entry(pw_row, show="●", placeholder="留空则不修改")
        self.pass_entry.pack(side="left", fill="x", expand=True)
        self.pw_eye_btn = self._button(pw_row, "显示", self._toggle_pw, "ghost", height=38, width=54, size=11)
        self.pw_eye_btn.pack(side="left", padx=(6, 0))

        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.pack(fill="x", pady=(12, 0))
        self.save_account_btn = self._button(btns, "保存账号", self.save_account, "primary", height=34, width=100)
        self.save_account_btn.pack(side="left")
        self.test_btn = self._button(btns, "测试登录", self.test_login, "ghost", height=34, width=92)
        self.test_btn.pack(side="left", padx=(8, 0))
        self.pass_hint = self._label(btns, "", size=11, color=MUTED2)
        self.pass_hint.pack(side="right")

    def _toggle_pw(self):
        self._show_pw = not self._show_pw
        self.pass_entry.configure(show="" if self._show_pw else "●")
        self.pw_eye_btn.configure(text="隐藏" if self._show_pw else "显示")

    def _build_system(self, parent):
        card, body = self._card(parent)
        card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self._card_head(body, "系统状态", "每日 %s 自动任务与服务器时钟" % self._sc["taskStart"])

        r1 = ctk.CTkFrame(body, fg_color="transparent")
        r1.pack(fill="x", pady=(12, 0))
        self._label(r1, "计划任务 " + rush.TASK_NAME, size=12, color=MUTED).pack(side="left")
        self.task_badge2 = self._badge(r1, "", fg=MUTED, bg=GHOST)
        self.task_badge2.pack(side="right")

        r2 = ctk.CTkFrame(body, fg_color="transparent")
        r2.pack(fill="x", pady=(8, 0))
        self._label(r2, "服务器时钟偏移", size=12, color=MUTED).pack(side="left")
        self.calibrate_btn = self._button(r2, "重新校准", lambda: self.load_offset(manual=True), "ghost", height=26, width=76, size=11)
        self.calibrate_btn.pack(side="right")
        self.offset_value = self._label(r2, "—", size=12, color=INK, bold=True, family=MONO)
        self.offset_value.pack(side="right", padx=(0, 10))
        self._label(
            body,
            "提交时刻按服务器时间对齐；偏差越小，%s 提交越准。点「重新校准」可刷新。" % self._sc["book"],
            size=10, color=MUTED2, wraplength=250,
        ).pack(anchor="w", pady=(4, 0))

        self._divider(body, pady=10)

        last_head = ctk.CTkFrame(body, fg_color="transparent")
        last_head.pack(fill="x")
        self._label(last_head, "最近执行结果", size=11, color=MUTED2, bold=True).pack(side="left")
        self.last_time_label2 = self._label(last_head, "", size=11, color=MUTED2, family=MONO)
        self.last_time_label2.pack(side="right")
        self.last_text_full = self._label(body, "尚未运行", size=12, color=MUTED, wraplength=250)
        self.last_text_full.pack(anchor="w", pady=(2, 0))
        self._wrap_labels.append((self.last_text_full, 0.36, 200))

        task_btns = ctk.CTkFrame(body, fg_color="transparent")
        task_btns.pack(fill="x", pady=(10, 0))
        self.install_task_btn = self._button(
            task_btns, "安装 / 修复任务", self._install_task_ui, "soft", height=30, width=112, size=11)
        self.install_task_btn.pack(side="left")
        self.remove_task_btn = self._button(
            task_btns, "移除任务", self._remove_task_ui, "ghost", height=30, width=80, size=11)
        self.remove_task_btn.pack(side="left", padx=(8, 0))
        self._enable(self.remove_task_btn, False)  # 状态由 _refresh_task 按计划任务是否存在决定
        self.task_hint = self._label(body, "", size=10, color=MUTED2, wraplength=250)
        self.task_hint.pack(anchor="w", pady=(6, 0))
        self._label(
            body, "安装时允许电池运行、错过 %s 补跑；移动程序位置后点「安装 / 修复任务」即可更新路径。" % self._sc["taskStart"],
            size=10, color=MUTED2, wraplength=250
        ).pack(anchor="w", pady=(4, 0))

    def _build_flow(self, page):
        card, body = self._card(page)
        card.pack(fill="both", expand=True, pady=(12, 0))
        self._card_head(body, "每日流程", "按日保存规则：每天都需要重新保存一次目标，当天 %s 的任务才会执行" % self._sc["taskStart"])
        steps = ctk.CTkFrame(body, fg_color="transparent")
        steps.pack(fill="x", pady=(12, 0))
        for i in range(3):
            steps.columnconfigure(i, weight=1, uniform="step")
        ts, ck, bk = self._sc["taskStart"], self._sc["check"], self._sc["book"]
        items = (
            ("01", "%s 前 · 保存并激活" % ts, "在「预约目标」页点「保存并激活」，当天即被激活；没保存的那天 %s 会直接跳过，不会沿用前一天配置。" % ts),
            ("02", "%s · 登录检查" % ck, "自动登录并检查目标座位可用性，读取服务器时间校准时钟、预热连接；密码错误或需要验证码时立即中止。"),
            ("03", "%s · 准点提交" % bk, "按服务器时间提交次日预约：首选 → 备选依次尝试，支持多个时段；结果写入 last_result.json 与 logs/ 日志。"),
        )
        for i, (num, title, desc) in enumerate(items):
            box = ctk.CTkFrame(steps, fg_color=SUBCARD, corner_radius=10, border_width=1, border_color=LINE)
            box.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0 if i == 2 else 6))
            inner = ctk.CTkFrame(box, fg_color="transparent")
            inner.pack(fill="both", expand=True, padx=14, pady=12)
            self._label(inner, num, size=11, color=PRIMARY, bold=True, family=MONO).pack(anchor="w")
            self._label(inner, title, size=13, color=INK, bold=True).pack(anchor="w", pady=(2, 0))
            self._label(inner, desc, size=11, color=MUTED, wraplength=200).pack(anchor="w", pady=(4, 0))

    # —— 页面三：运行日志 ——

    def _build_log_page(self, page):
        right, _head = self._page_header(
            page, "运行日志",
            "今日 logs/%s.log · 每 2 秒刷新 · 仅保存在本机" % datetime.now().strftime("%Y-%m-%d"),
        )
        # 副标题 label 在 header 左侧第二个子控件，留引用供跨天更新
        self.log_subtitle = _head.winfo_children()[0].winfo_children()[1]
        self.log_filter_seg = ctk.CTkSegmentedButton(
            right,
            values=["全部", "仅警告/错误"],
            command=self._on_log_filter,
            height=30,
            corner_radius=8,
            fg_color=GHOST,
            selected_color=PRIMARY_SOFT,
            selected_hover_color="#DDE1FA",
            unselected_color=GHOST,
            unselected_hover_color=GHOST_HOVER,
            text_color=INK,
            font=self._font(size=11, bold=True),
        )
        self.log_filter_seg.set("全部")
        self.log_filter_seg.pack(side="left", padx=(0, 8))
        self._button(right, "复制日志", self._copy_logs, "ghost", height=30, width=80, size=11).pack(
            side="left", padx=(0, 6)
        )
        self._button(right, "打开日志文件夹", self.open_log_folder, "ghost", height=30, width=122, size=11).pack(
            side="left"
        )

        wrap = ctk.CTkFrame(page, fg_color=DARK, corner_radius=12, border_width=1, border_color=DARK_BORDER)
        wrap.pack(fill="both", expand=True)
        strip = ctk.CTkFrame(wrap, fg_color="transparent")
        strip.pack(fill="x", padx=14, pady=(10, 2))
        self.log_strip_label = self._label(
            strip, "logs/%s.log" % datetime.now().strftime("%Y-%m-%d"),
            size=10, color=SIDE_FAINT, family=MONO)
        self.log_strip_label.pack(side="left")
        for txt, col in (("● 正常", "#6ED3A8"), ("● 警告", "#F0C674"), ("● 错误", "#F29B94")):
            ctk.CTkLabel(strip, text=txt, text_color=col, font=self._font(size=10)).pack(side="right", padx=(10, 0))

        inner = ctk.CTkFrame(wrap, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        self.log_text = tk.Text(
            inner,
            bg=DARK,
            fg="#CDD3DE",
            font=(MONO, 11),
            relief="flat",
            bd=0,
            padx=10,
            pady=6,
            spacing1=2,
            spacing3=2,
            height=10,
            wrap="word",
            state="disabled",
            insertbackground="#CDD3DE",
            selectbackground="#2F3A66",
            selectforeground="#FFFFFF",
        )
        scroll = ctk.CTkScrollbar(
            inner,
            command=self.log_text.yview,
            fg_color=DARK,
            button_color="#2B3243",
            button_hover_color="#3A4256",
            width=12,
        )
        self.log_text.config(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)
        self.log_text.tag_configure("error", foreground="#F29B94")
        self.log_text.tag_configure("warn", foreground="#F0C674")
        self.log_text.tag_configure("ok", foreground="#6ED3A8")
        self.log_text.tag_configure("muted", foreground="#6B7384")

    # ---------- 数据加载与渲染 ----------

    def _load_values(self):
        cfg = self.cfg
        acc = cfg.get("account", {})
        t = cfg.get("target", {})
        uv = getattr(self, "user_var", None)   # 账号页懒构建时可能还没有这个变量
        if uv is not None:
            uv.set(acc.get("username") or "")
        self.seat_names = [str(x) for x in (t.get("seatNames") or [])]
        self.room_seats = []
        self.room_seats_set = set()
        self._render_chain()

        slots = t.get("timeSlots")
        self.time_slots = []
        if slots:
            for item in slots:
                st = str(item.get("start") or "").strip()
                en = str(item.get("end") or "").strip()
                if st and en and en > st and (st, en) not in self.time_slots:
                    self.time_slots.append((st, en))
        if slots is None and not self.time_slots:
            self.time_slots = [(t.get("start", "08:00"), t.get("end", "21:30"))]
        self._init_time_choices("08:00", "10:00")
        for st, en in self.time_slots:
            for v in (st, en):
                if v not in self.time_options:
                    self.time_options.append(v)
        self.time_options.sort()
        self._render_slots()

        self._set_room_options(
            [{"id": t.get("roomId", 6), "name": t.get("roomName", "电子阅览室"), "floor": ""}],
            select_id=t.get("roomId", 6),
        )
        self._refresh_cred()
        # 计划任务状态可能要走慢速子进程（1~3 秒），放到后台线程刷新，不阻塞窗口出现
        self.after(20, self.refresh_task)
        self._refresh_last()
        self._today = datetime.now().strftime("%Y-%m-%d")
        self._daily_sig = None
        self._refresh_plan()

    def _render_slots(self):
        self._update_dirty_ui()
        box = getattr(self, "slots_box", None)
        if box is not None and box.winfo_exists():
            for w in box.winfo_children():
                w.destroy()
            if not self.time_slots:
                self._label(
                    box, "尚未设置预约时段 — 点右上角「管理时段」添加，保存并激活后今晚才会提交",
                    size=12, color=MUTED,
                ).pack(anchor="w", padx=4, pady=6)
            else:
                # 两列紧凑排布，多于 4 个时给出提示
                grid = self._plain(box, SUBCARD)
                grid.pack(fill="x")
                grid.columnconfigure(0, weight=1, uniform="slotcol")
                grid.columnconfigure(1, weight=1, uniform="slotcol")
                for i, (start, end) in enumerate(self.time_slots[:4]):
                    chip = ctk.CTkFrame(
                        grid, fg_color=CARD, corner_radius=8, border_width=1, border_color=LINE
                    )
                    pad_x = (0, 4) if i % 2 == 0 else (4, 0)
                    chip.grid(row=i // 2, column=i % 2, sticky="ew", padx=pad_x, pady=2)
                    ctk.CTkLabel(
                        chip, text="%d" % (i + 1), width=22, height=22, fg_color=PRIMARY_SOFT,
                        text_color=PRIMARY, corner_radius=6, font=self._font(size=10, bold=True, family=MONO)
                    ).pack(side="left", padx=(6, 8), pady=5)
                    ctk.CTkLabel(
                        chip, text="%s – %s" % (start, end), text_color=INK,
                        font=self._font(size=12, family=MONO)
                    ).pack(side="left", pady=5)
                    close = ctk.CTkLabel(
                        chip, text="×", text_color=MUTED, font=self._font(size=14),
                        cursor="hand2", width=28, height=28
                    )
                    self._hoverable(close)
                    close.pack(side="right", padx=(0, 2))
                    close.bind("<Button-1>", lambda _e, idx=i: self._remove_slot_at(idx))
                if len(self.time_slots) > 4:
                    self._label(
                        box,
                        "另有 %d 个时段（点击「管理时段」查看与调整顺序）" % (len(self.time_slots) - 4),
                        size=11,
                        color=MUTED2,
                    ).pack(anchor="w", pady=(3, 0))

        lst = getattr(self, "slots_list", None)
        if lst is not None and lst.winfo_exists():
            lst.delete(0, "end")
            for i, (start, end) in enumerate(self._slots_editing()):
                lst.insert("end", " %d.  %s – %s" % (i + 1, start, end))
            if self._slots_editing():
                lst.selection_set(0)

    def _slots_editing(self):
        """时段编辑目标：管理时段弹窗打开期间是草稿，否则是正式列表。"""
        return self._slot_draft if getattr(self, "_slot_draft", None) is not None else self.time_slots

    def _remove_slot_at(self, idx):
        slots = self._slots_editing()
        if self._slot_draft is None and len(slots) <= 1:
            messagebox.showwarning("提示", "至少保留一个预约时段", parent=self)
            return
        if 0 <= idx < len(slots):
            del slots[idx]
            self._render_slots()
            if self._slot_draft is None:
                self._refresh_plan()

    def add_slot(self, start=None, end=None, quiet=False):
        start = start or self.start_var.get()
        end = end or self.end_var.get()
        if start not in self.time_options or end not in self.time_options:
            if not quiet:
                messagebox.showwarning("提示", "请从下拉框选择开始/结束时间", parent=self)
            return False
        if end <= start:
            if not quiet:
                messagebox.showwarning("提示", "结束时间必须晚于开始时间", parent=self)
            return False
        slots = self._slots_editing()
        if (start, end) in slots:
            if not quiet:
                messagebox.showinfo("提示", "该时段已在列表中", parent=self)
            return False
        slots.append((start, end))
        self._render_slots()
        if self._slot_draft is None:
            self._refresh_plan()
        lst = getattr(self, "slots_list", None)
        if lst is not None and lst.winfo_exists():
            lst.selection_clear(0, "end")
            lst.selection_set("end")
        return True

    def remove_slot(self):
        lst = getattr(self, "slots_list", None)
        if lst is None or not lst.winfo_exists():
            return
        sel = lst.curselection()
        if not sel:
            return
        slots = self._slots_editing()
        if self._slot_draft is None and len(slots) <= 1:
            messagebox.showwarning("提示", "至少保留一个预约时段", parent=self)
            return
        del slots[sel[0]]
        self._render_slots()
        if self._slot_draft is None:
            self._refresh_plan()

    def move_slot(self, delta):
        lst = getattr(self, "slots_list", None)
        if lst is None or not lst.winfo_exists():
            return
        sel = lst.curselection()
        if not sel:
            return
        slots = self._slots_editing()
        i = sel[0]
        j = i + delta
        if j < 0 or j >= len(slots):
            return
        slots[i], slots[j] = slots[j], slots[i]
        self._render_slots()
        if self._slot_draft is None:
            self._refresh_plan()
        self.slots_list.selection_clear(0, "end")
        self.slots_list.selection_set(j)

    def _move_seat(self, idx, delta):
        j = idx + delta
        if 0 <= idx < len(self.seat_names) and 0 <= j < len(self.seat_names):
            self.seat_names[idx], self.seat_names[j] = self.seat_names[j], self.seat_names[idx]
            self._render_chain()

    def _target_sig(self):
        """当前界面的目标快照，用于判断是否有未保存的改动。"""
        room = self._current_room()
        names = tuple(str(x).strip() for x in getattr(self, "seat_names", []) if str(x).strip())
        slots = tuple((str(s[0]), str(s[1])) for s in getattr(self, "time_slots", []))
        return (str(room.get("id")), room.get("name") or "", names, slots)

    @staticmethod
    def _cfg_target_sig(t):
        slots = tuple((str(s["start"]), str(s["end"])) for s in (t.get("timeSlots") or [])
                      if isinstance(s, dict) and s.get("start") and s.get("end"))
        if not slots:
            slots = ((str(t.get("start") or "08:00"), str(t.get("end") or "21:30")),)
        names = tuple(str(x).strip() for x in (t.get("seatNames") or []) if str(x).strip())
        return (str(t.get("roomId")), t.get("roomName") or "", names, slots)

    def _update_dirty_ui(self):
        """界面目标与已保存配置不一致时，在保存按钮旁提示「有未保存的更改」。"""
        lbl = getattr(self, "dirty_hint", None)
        if lbl is None or not lbl.winfo_exists():
            return
        try:
            dirty = self._target_sig() != self._cfg_target_sig((self.cfg or {}).get("target") or {})
        except Exception:
            return
        self._dirty = dirty
        lbl.configure(text="● 有未保存的更改" if dirty else "")

    def _render_chain(self):
        if not hasattr(self, "seat_var"):
            self.seat_var = tk.StringVar()
        self.seat_var.set(", ".join(self.seat_names))
        self._update_dirty_ui()

        cnt = getattr(self, "seat_count_label", None)
        if cnt is not None and cnt.winfo_exists():
            cnt.configure(text=("已选 %d 个" % len(self.seat_names)) if self.seat_names else "")

        box = getattr(self, "chain_box", None)
        if box is None or not box.winfo_exists():
            return
        for w in box.winfo_children():
            w.destroy()
        if not self.seat_names:
            self._label(
                box, "尚未选择座位 — 在上方输入座位号回车添加，或点右上角「选座」挑选",
                size=12, color=MUTED,
            ).pack(anchor="w", padx=4, pady=6)
            return

        grid = self._plain(box, SUBCARD)
        grid.pack(fill="x")
        cols = 3
        for c in range(cols):
            grid.columnconfigure(c, weight=1, uniform="seatchip")

        total = len(self.seat_names)
        shown = self.seat_names[:6]
        for i, name in enumerate(shown):
            first = i == 0
            chip = ctk.CTkFrame(
                grid,
                fg_color=CARD,
                corner_radius=8,
                border_width=1,
                border_color=GOLD if first else LINE,
            )
            col_idx = i % cols
            pad_x = (0 if col_idx == 0 else 3, 0 if col_idx == cols - 1 else 3)
            chip.grid(row=i // cols, column=col_idx, sticky="ew", padx=pad_x, pady=2)

            ctk.CTkLabel(
                chip, text="%d" % (i + 1), width=22, height=22,
                fg_color=GOLD if first else PRIMARY_SOFT,
                text_color="#FFFFFF" if first else PRIMARY,
                corner_radius=6, font=self._font(size=10, bold=True, family=MONO)
            ).pack(side="left", padx=(6, 8), pady=5)
            ctk.CTkLabel(
                chip, text=name, text_color=GOLD if first else INK,
                font=self._font(size=12, bold=True)
            ).pack(side="left", pady=5)
            if first:
                ctk.CTkLabel(
                    chip, text="首选", height=18, fg_color=WARN_SOFT, text_color=GOLD,
                    corner_radius=9, padx=6, font=self._font(size=9, bold=True)
                ).pack(side="left", padx=(6, 0))

            # 右侧从右到左：× 移除、› 下移、‹ 上移
            close = ctk.CTkLabel(
                chip, text="×", text_color=MUTED, font=self._font(size=13),
                cursor="hand2", width=26, height=28
            )
            self._hoverable(close)
            close.pack(side="right", padx=(0, 2))
            close.bind("<Button-1>", lambda _e, n=name: self._remove_seat(n))

            if total > 1:
                if i < total - 1:
                    dn = ctk.CTkLabel(
                        chip, text="›", text_color=MUTED, font=self._font(size=13, bold=True),
                        cursor="hand2", width=22, height=28
                    )
                    self._hoverable(dn, hover_color=PRIMARY)
                    dn.pack(side="right")
                    dn.bind("<Button-1>", lambda _e, idx=i: self._move_seat(idx, 1))
                if i > 0:
                    up = ctk.CTkLabel(
                        chip, text="‹", text_color=MUTED, font=self._font(size=13, bold=True),
                        cursor="hand2", width=22, height=28
                    )
                    self._hoverable(up, hover_color=PRIMARY)
                    up.pack(side="right")
                    up.bind("<Button-1>", lambda _e, idx=i: self._move_seat(idx, -1))

        if total > 6:
            self._label(
                box, "另 %d 个备选：%s" % (total - 6, " → ".join(self.seat_names[6:10])),
                size=11, color=MUTED2
            ).pack(anchor="w", pady=(3, 0))

    def _remove_seat(self, name):
        if name in self.seat_names:
            self.seat_names.remove(name)
            self._render_chain()

    def _add_to_chain(self, name):
        name = str(name).strip()
        if name and name not in self.seat_names:
            self.seat_names.append(name)

    def clear_chain(self):
        if not self.seat_names:
            return
        self.seat_names.clear()
        self._render_chain()
        rush.log("已清空目标座位")
        self._poll_log()

    def load_seat_names(self):
        if not rush.has_password():
            # 首次使用还没保存账号：不登录、不闪红重试，只提示先保存账号
            self.set_status("请先在「账号与系统」保存账号", "#E5B96B")
            return

        def work():
            cfg = rush.load_config()
            c = Client(timeout=20)
            c.login(cfg["account"]["username"], rush.load_password())
            date = rush.target_date(cfg)
            seats = c.get_seats(int(self._current_room().get("id")), date)
            return sorted({str(s.get("devName") or "").strip() for s in seats if s.get("devName")})

        def done(names):
            self._seatnames_retried = False
            self.room_seats = list(names or [])
            self.room_seats_set = set(self.room_seats)
            self.search_combo.configure(values=self.room_seats)
            self.set_status("座位列表已加载 %d 个" % len(self.room_seats), "#6FBF9B")

        def fail(_e):
            self.set_status("座位列表加载失败，重试中…", "#E08A7F")
            if not getattr(self, "_seatnames_retried", False):
                self._seatnames_retried = True
                self.after(4000, self.load_seat_names)

        self._bg(work, done, fail, alert=False)

    def _sync_search_ph(self, focused=None):
        ph = getattr(self, "search_ph", None)
        if ph is None or not ph.winfo_exists():
            return
        has_text = bool(str(self.search_var.get()).strip())
        if has_text or focused:
            ph.place_forget()
        else:
            ph.place(x=10, rely=0.5, anchor="w")

    def _filter_seats(self, event=None):
        if event and event.keysym in ("Return", "Escape"):
            return
        self._sync_search_ph(focused=True)
        q = str(self.search_var.get()).strip().upper()
        all_seats = getattr(self, "room_seats", []) or []
        if not all_seats:
            return
        vals = [x for x in all_seats if q in x.upper()] if q else all_seats
        self.search_combo.configure(values=vals)

    def _search_enter(self, _event=None):
        q = str(self.search_var.get()).strip().upper()
        if not q:
            return
        all_seats = getattr(self, "room_seats", []) or []
        if q in getattr(self, "room_seats_set", set()):
            pick = q
        else:
            matches = [x for x in all_seats if q in x.upper()]
            if len(matches) == 1:
                pick = matches[0]
            elif matches:
                self.search_combo.configure(values=matches)
                return
            else:
                # 即使座位列表未加载完成，也允许直接按输入座位号添加
                pick = q
        self._add_to_chain(pick)
        self._render_chain()
        self.search_var.set("")
        self.search_combo.configure(values=getattr(self, "room_seats", []) or [])
        self._sync_search_ph(focused=True)

    def _search_selected(self, choice=None):
        name = str(choice or self.search_var.get()).strip()
        if not name:
            return
        self._add_to_chain(name)
        self._render_chain()
        self.search_var.set("")
        self.search_combo.configure(values=getattr(self, "room_seats", []) or [])
        self._sync_search_ph(focused=False)

    @staticmethod

    def _date_text():
        d = datetime.now() + timedelta(days=1)
        return "%s 周%s（明天）" % (d.strftime("%Y-%m-%d"), "一二三四五六日"[d.weekday()])

    @staticmethod

    def _time_options():
        out = []
        for h in range(8, 22):
            for m in range(0, 60, 10):
                if h == 21 and m > 30:
                    break
                out.append("%02d:%02d" % (h, m))
        return out

    def _init_time_choices(self, start, end):
        opts = self._time_options()
        for v in (start, end):
            if v not in opts:
                opts.append(v)
        opts.sort()
        self.time_options = opts
        if not hasattr(self, "start_var"):
            self.start_var = tk.StringVar()
        if not hasattr(self, "end_var"):
            self.end_var = tk.StringVar()
        self.start_var.set(start if start in opts else "08:00")
        self.end_var.set(end if end in opts else "21:30")

    def _set_room_options(self, rooms, select_id=None):
        self.rooms = rooms
        self.room_display = [
            ("%s · %s" % (r.get("floor"), r.get("name"))) if r.get("floor") else (r.get("name") or "")
            for r in rooms
        ]
        self.room_combo.configure(values=self.room_display)
        idx = 0
        for i, r in enumerate(rooms):
            if str(r.get("id")) == str(select_id):
                idx = i
                break
        if self.room_display:
            self.room_combo.set(self.room_display[idx])

    def _current_room(self):
        cur = self.room_var.get()
        if cur in self.room_display:
            return self.rooms[self.room_display.index(cur)]
        if self.rooms:
            return self.rooms[0]
        return {"id": 6, "name": "电子阅览室", "floor": ""}

    def _refresh_cred(self):
        has = rush.has_password()
        # 账号页是懒构建的：页还没建时跳过页内徽标（建页后 _after_page_built 会再刷一次）
        cb = getattr(self, "cred_badge", None)
        ph = getattr(self, "pass_hint", None)
        if cb is not None and cb.winfo_exists():
            if has:
                cb.configure(text="已保存", text_color=SUCCESS, fg_color=SUCCESS_SOFT)
                if ph is not None and ph.winfo_exists():
                    ph.configure(text="已保存", text_color=SUCCESS)
            else:
                cb.configure(text="未保存", text_color=MUTED, fg_color=GHOST)
                if ph is not None and ph.winfo_exists():
                    ph.configure(text="DPAPI 本机加密保存", text_color=MUTED2)
        tb = getattr(self, "test_btn", None)
        if tb is not None and tb.winfo_exists():
            self._enable(tb, has)
        self._enable(self.dry_btn, has)
        self._enable(self.book_btn, has)
        # 首次使用引导条：未保存密码时在「预约目标」页顶部显示
        gb = getattr(self, "guide_bar", None)
        if gb is not None and gb.winfo_exists():
            self._pack_show(gb, not has, side="top", fill="x", before=self._target_head)

    def _refresh_task(self, status=None):
        if status is None:
            status = rush.task_status()
        self.task_status = status
        self.task_ok = status == "ok"
        # 没有计划任务时「移除任务」灰色不可点；已安装（含路径失效）时可用
        remove_btn = getattr(self, "remove_task_btn", None)
        if remove_btn is not None and remove_btn.winfo_exists():
            self._enable(remove_btn, status in ("ok", "stale"))
        hint = getattr(self, "task_hint", None)
        b2 = getattr(self, "task_badge2", None)
        has_b2 = b2 is not None and b2.winfo_exists()
        self._task_checked = True
        if status == "ok":
            self.task_badge.configure(text="已安装", text_color=SIDE_OK, fg_color=SIDE_OK_BG)
            if has_b2:
                b2.configure(text="已安装", text_color=SUCCESS, fg_color=SUCCESS_SOFT)
            if hint is not None and hint.winfo_exists():
                hint.configure(text="")
        elif status == "stale":
            # 任务还在，但指向旧位置的程序，到点跑不起来
            self.task_badge.configure(text="路径已失效", text_color=SIDE_WARN, fg_color=SIDE_WARN_BG)
            if has_b2:
                b2.configure(text="路径已失效，需重新安装", text_color=WARN, fg_color=WARN_SOFT)
            if hint is not None and hint.winfo_exists():
                hint.configure(text="计划任务指向的程序路径与当前不一致，点「安装 / 修复任务」更新。")
        else:
            self.task_badge.configure(text="未安装", text_color=SIDE_MUTED, fg_color=SIDE_HOVER)
            if has_b2:
                b2.configure(text="未安装", text_color=MUTED, fg_color=GHOST)
            if hint is not None and hint.winfo_exists():
                hint.configure(text="尚未安装每日 %s 自动任务，点「安装 / 修复任务」安装。" % self._sc["taskStart"])
        self._sync_hero_task_cta()

    def _sync_hero_task_cta(self):
        """侧栏「今日状态」：计划任务未安装 / 路径失效时显示可点击的「去安装」入口。"""
        cta = getattr(self, "hero_task_cta", None)
        if cta is None or not cta.winfo_exists():
            return
        status = getattr(self, "task_status", "ok")
        if status == "ok":
            self._pack_show(cta, False)
            return
        cta.configure(text="⚠ 计划任务路径已失效 · 去重新安装 →" if status == "stale"
                      else "⚠ 尚未安装每日自动任务 · 去安装 →")
        self._pack_show(cta, True, fill="x", pady=(8, 0), after=self._hero_actions)

    def _install_task_ui(self):
        if not messagebox.askyesno(
            "安装 / 修复任务",
            "将注册（或修复）每日 %s 的计划任务 %s，"
            "允许电池运行、错过时刻补跑。\n确定继续吗？" % (self._sc["taskStart"], rush.TASK_NAME),
            parent=self,
        ):
            return
        self._enable(self.install_task_btn, False)

        def done(res):
            self._enable(self.install_task_btn, True)
            self.refresh_task()
            self._poll_log()
            if res.get("ok"):
                messagebox.showinfo("计划任务", res.get("message") or "已安装", parent=self)
            else:
                messagebox.showerror("安装失败", res.get("message") or "注册失败", parent=self)

        self._bg(rush.install_task, done,
                 lambda _e: self._enable(self.install_task_btn, True), busy="安装计划任务…")

    def _remove_task_ui(self):
        if not messagebox.askyesno(
            "移除任务",
            "移除每日 %s 的计划任务后，今晚起不会再自动预约（手动操作不受影响）。\n确定移除吗？"
            % self._sc["taskStart"],
            parent=self,
        ):
            return
        self._enable(self.remove_task_btn, False)

        def done(res):
            self._enable(self.remove_task_btn, True)
            self.refresh_task()
            self._poll_log()
            if res.get("ok"):
                messagebox.showinfo("计划任务", res.get("message") or "已移除", parent=self)
            else:
                messagebox.showerror("移除失败", res.get("message") or "删除失败", parent=self)

        self._bg(rush.remove_task, done,
                 lambda _e: self._enable(self.remove_task_btn, True), busy="移除计划任务…")

    def _refresh_last(self):
        last = self.last_result or rush.read_last()
        lf = getattr(self, "last_text_full", None)
        lt2 = getattr(self, "last_time_label2", None)
        if not last:
            self.last_text.configure(text="尚未运行", text_color=SIDE_MUTED)
            if lf is not None and lf.winfo_exists():
                lf.configure(text="尚未运行", text_color=MUTED)
            self.last_time_label.configure(text="")
            if lt2 is not None and lt2.winfo_exists():
                lt2.configure(text="")
            return
        status = last.get("status")
        typ = last.get("type")
        when = str(last.get("time") or "")[5:16]
        if status == "skipped":
            txt = last.get("message") or "已跳过"
            color = MUTED
        elif status in ("ok", "success"):
            if typ == "book":
                results = last.get("results") or []
                if results:
                    success = sum(1 for r in results if r.get("ok"))
                    txt = "预约 %d/%d 个时段成功" % (success, len(results))
                    color = SUCCESS if success == len(results) else (WARN if success else DANGER)
                else:
                    txt = "预约成功 · %s" % (last.get("seat") or "")
                    color = SUCCESS
            elif typ == "dry":
                txt = "试运行正常 · %s" % (last.get("message") or last.get("seat") or "")
                color = SUCCESS
            else:
                txt = "账号登录正常"
                color = SUCCESS
        elif status == "warn":
            txt = last.get("message") or "需注意"
            color = WARN
        else:
            txt = last.get("message") or "失败"
            color = DANGER
        if len(txt) > 90:
            txt = txt[:90] + "…"
        hero_color = {MUTED: SIDE_MUTED, SUCCESS: SIDE_OK, WARN: SIDE_WARN, DANGER: "#F29B94"}.get(color, SIDE_INK)
        self.last_text.configure(text=txt, text_color=hero_color)
        if lf is not None and lf.winfo_exists():
            lf.configure(text=txt, text_color=color)
        self.last_time_label.configure(text=when)
        if lt2 is not None and lt2.winfo_exists():
            lt2.configure(text=when)

    # ---------- 按日保存状态（今日目标是否已保存 → 今晚是否自动提交） ----------

    def _daily_state(self, cfg=None, now=None, offset=None):
        """判定今天是否已保存目标、今晚是否会执行自动提交。

        savedOn == 今天 且 savedAt <= 今天 17:56 才算「已激活」；savedOn 缺失/为空/
        不是今天都算未设置。返回的 code 决定状态条、预览和倒计时的文案。
        """
        now = now or datetime.now()
        cfg = cfg or self.cfg or rush.load_config()
        t = cfg.get("target") or {}
        today = now.strftime("%Y-%m-%d")
        tomorrow = (now.date() + timedelta(days=1)).strftime("%Y-%m-%d")
        saved_on = str(t.get("savedOn") or "").strip()
        saved = saved_on == today
        saved_at = None
        if saved:
            try:
                saved_at = datetime.strptime(str(t.get("savedAt") or "").strip(), "%Y-%m-%d %H:%M:%S")
            except Exception:
                saved_at = None
        deadline = rush.task_start_dt(now.date(), cfg)
        bh, bm = _hm(rush.schedule(cfg)["book"], "18:00")
        book = now.replace(hour=bh, minute=bm, second=0, microsecond=0)
        late = bool(saved and saved_at is not None and saved_at > deadline)
        skip = tomorrow in (t.get("skipDates") or [])
        has_slots = bool(rush.target_slots(cfg))
        if skip:
            code = "skip"
        elif not has_slots:
            code = "noslot"
        elif not saved:
            code = "unsaved" if now < deadline else "missed"
        elif late:
            code = "late"
        elif now + timedelta(seconds=(self.offset or 0) if offset is None else offset) < book:
            code = "armed"
        else:
            code = "done"
        return {
            "now": now, "today": today, "tomorrow": tomorrow,
            "saved": saved, "saved_at": saved_at, "late": late, "skip": skip,
            "has_slots": has_slots, "deadline": deadline, "book": book, "code": code,
        }

    @staticmethod

    def _pack_show(widget, show, **pack_kw):
        if show:
            if not widget.winfo_manager():
                widget.pack(**pack_kw)
        elif widget.winfo_manager():
            widget.pack_forget()

    def _apply_daily_state(self, st, cfg):
        """把状态画到侧边栏「今日状态」、目标页「明日执行预览」和倒计时上。"""
        code = st["code"]
        sc = rush.schedule(cfg)
        ts, bk = sc["taskStart"], sc["book"]
        t = cfg.get("target") or {}
        saved_at = st["saved_at"]
        saved_txt = saved_at.strftime("%m-%d %H:%M") if saved_at else ""

        # —— 1. 今日目标状态（侧边栏，口径：配置保存 vs 今日激活） ——
        if code == "armed":
            accent, dot, title_txt = SUCCESS, SUCCESS, "今日任务已激活"
            meta_txt = saved_txt or "今日已激活"
            desc = "%s 校验通过 → 今晚 %s 自动提交（预约 %s）" % (ts, bk, st["tomorrow"][5:])
        elif code == "unsaved":
            accent, dot, title_txt = WARN, WARN, "今日任务未激活"
            meta_txt = ""
            desc = "今晚不会自动预约 · 请在 %s 前点「保存并激活」激活今天" % ts
        elif code == "missed":
            accent, dot, title_txt = DANGER, DANGER, "今日未激活，今晚已跳过"
            meta_txt = "%s 已过" % ts
            desc = "每天 %s 前需点「保存并激活」 · 明天记得提前保存" % ts
        elif code == "late":
            accent, dot, title_txt = DANGER, DANGER, "已保存配置，今日未激活"
            meta_txt = saved_at.strftime("%m-%d %H:%M") if saved_at else ""
            desc = "本次保存不会触发今晚预约 · 明天 %s 前再点「保存并激活」激活" % ts
        elif code == "done":
            accent, dot, title_txt = MUTED2, MUTED2, "今日任务已完成"
            meta_txt = saved_txt or ""
            desc = "今日 %s 已进入提交流程 · 明天需重新「保存并激活」" % bk
        elif code == "noslot":
            accent, dot, title_txt = WARN, WARN, "尚未设置预约时段"
            meta_txt = "今晚不提交"
            desc = "今晚不会自动提交 · 点「预约目标」页的「管理时段」添加时段，再点「保存并激活」"
        else:  # skip
            accent, dot, title_txt = FAINT, FAINT, "明天已设不预约"
            meta_txt = "今晚不提交"
            desc = "今晚不会自动预约 · 可在 config.json 的 skipDates 里移除该日期"

        self.daily_accent.configure(fg_color=accent)
        self.daily_dot.configure(text_color=dot)
        self.daily_title.configure(text=title_txt)
        self.daily_meta.configure(text=meta_txt)
        self.daily_desc.configure(text=desc)
        # 操作区：主按钮（未保存时显示）在上、取消按钮常驻在下；未激活时取消按钮灰色禁用
        show_save = code == "unsaved"
        can_cancel = code == "armed" and st["now"] < st["deadline"]
        self._enable(self.daily_cancel_btn, can_cancel)
        self._pack_show(self.daily_save_btn, show_save, fill="x", pady=(0, 6),
                        before=self.daily_cancel_btn)

        # —— 2. 明日执行预览（预约目标页） ——
        d = st["now"] + timedelta(days=1)
        seats = [str(x) for x in (t.get("seatNames") or [])]
        if len(seats) > 5:
            seat_txt = " → ".join(seats[:5]) + " 等 %d 个" % len(seats)
        elif seats:
            seat_txt = " → ".join(seats)
        else:
            seat_txt = "未选择"
        slots = t.get("timeSlots") or []
        if slots:
            slot_txt = "、".join("%s–%s" % (s.get("start"), s.get("end")) for s in slots[:3])
            if len(slots) > 3:
                slot_txt += " 等 %d 个" % len(slots)
            slot_txt += " · 将提交 %d 次" % len(slots)
        else:
            slot_txt = "尚未设置时段"
        if code == "armed":
            badge = ("今晚将提交", SUCCESS, SUCCESS_SOFT)
            tail = "今晚 %s 自动提交" % bk
        elif code == "done":
            badge = ("今日已执行", PRIMARY, PRIMARY_SOFT)
            tail = "今日 %s 已执行" % bk
        elif code == "unsaved":
            badge = ("今晚不提交", WARN, WARN_SOFT)
            tail = "今日任务未激活"
        elif code == "noslot":
            if st["now"] < st["deadline"]:
                badge = ("今晚不提交", WARN, WARN_SOFT)
            else:
                badge = ("今晚不提交", MUTED, GHOST)
            tail = "今晚不提交"
        elif code == "missed":
            badge = ("今晚不提交", MUTED, GHOST)
            tail = "今日任务未激活"
        elif code == "late":
            badge = ("今晚不提交", MUTED, GHOST)
            tail = "今日任务未激活（已过 %s 激活截止）" % ts
        else:  # skip
            badge = ("今晚不提交", MUTED, GHOST)
            tail = "明天已设不预约"
        self.plan_badge.configure(text=badge[0], text_color=badge[1], fg_color=badge[2])
        self.plan_head.configure(
            text="%s 周%s · %s" % (d.strftime("%m-%d"), "一二三四五六日"[d.weekday()], t.get("roomName") or "—")
        )
        self.plan_seats.configure(
            text=seat_txt, text_color=(PRIMARY if code in ("armed", "done") else MUTED)
        )
        self.plan_slots.configure(text=slot_txt)
        if hasattr(self, "plan_hint"):
            self.plan_hint.configure(
                text="状态：%s。改完座位或时段后，记得重新点「保存并激活」激活今天。" % tail
            )

        # —— 3. 倒计时（侧边栏） ——
        self._sync_countdown_style(st)

    def _refresh_plan(self):
        """重画每日任务卡与倒计时状态；状态没变就跳过（每秒 tick 调用也不闪）。"""
        if not hasattr(self, "plan_seats") or not self.plan_seats.winfo_exists():
            return
        cfg = self.cfg or rush.load_config()
        now = datetime.now()
        st = self._daily_state(cfg, now)
        t = cfg.get("target") or {}
        sig = (
            st["code"], st["today"], str(t.get("savedAt") or ""), st["skip"],
            tuple(str(x) for x in (t.get("seatNames") or [])),
            tuple((s.get("start"), s.get("end")) for s in (t.get("timeSlots") or [])),
            t.get("roomName") or "",
        )
        if sig == getattr(self, "_daily_sig", None):
            return
        self._daily_sig = sig
        self._apply_daily_state(st, cfg)

    def _countdown_target(self, st, now):
        """倒计时指向的时刻及口径：返回 (target, use_server)。

        17:56 是本地计划任务闸门，用本地时间；18:00 是服务器预约时刻，
        用服务器时间（local + offset），与 _daily_state 的 armed/done 判定一致，
        不会出现倒计时归零后状态还卡几秒。
        """
        code = st["code"]
        if code == "armed":
            return st["book"], True                 # 今天 18:00（服务器）
        if code == "unsaved":
            return st["deadline"], False            # 今天 17:56（本地截止）
        if code == "skip":
            target = st["book"]                     # 今天/明天 18:00（服务器）
            if now >= target:
                target += timedelta(days=1)
            return target, True
        if code == "noslot":
            return (st["deadline"] if now < st["deadline"]
                    else st["deadline"] + timedelta(days=1)), False
        return st["deadline"] + timedelta(days=1), False  # missed / late / done → 明天 17:56（本地）

    @staticmethod
    def _countdown_seconds(target, use_server, local_now, offset):
        base = local_now + timedelta(seconds=(offset or 0)) if use_server else local_now
        return max(0, int((target - base).total_seconds()))

    def _sync_countdown_style(self, st=None):
        if st is None:
            st = self._daily_state()
        code = st["code"]
        # 倒计时标签直接写出目标日期与时刻，省得用户心算 17:56 / 18:00 两个时刻
        target, _ = self._countdown_target(st, st.get("now") or datetime.now())
        when = target.strftime("%m-%d %H:%M")
        submit_title = "距 %s 自动提交" % when    # 18:00 预约
        deadline_title = "距 %s 保存截止" % when  # 17:56 激活截止
        if code == "skip":
            self.countdown_title.configure(text=submit_title)
            self.countdown_label.configure(text_color=SIDE_MUTED)
            self.countdown_pill.configure(text="明日已跳过", text_color=SIDE_MUTED, fg_color=SIDE_HOVER)
        elif code == "armed":
            self.countdown_title.configure(text=submit_title)
            self.countdown_label.configure(text_color=SIDE_PRI)
            self.countdown_pill.configure(text="今日已激活", text_color=SIDE_OK, fg_color=SIDE_OK_BG)
        elif code == "unsaved":
            self.countdown_title.configure(text=deadline_title)
            self.countdown_label.configure(text_color=SIDE_WARN)
            self.countdown_pill.configure(text="今日未激活", text_color=SIDE_WARN, fg_color=SIDE_WARN_BG)
        elif code == "noslot":
            self.countdown_title.configure(text=deadline_title)
            if st["now"] < st["deadline"]:
                self.countdown_label.configure(text_color=SIDE_WARN)
                self.countdown_pill.configure(text="今日未激活", text_color=SIDE_WARN, fg_color=SIDE_WARN_BG)
            else:
                self.countdown_label.configure(text_color=SIDE_MUTED)
                self.countdown_pill.configure(text="今晚已跳过", text_color=SIDE_MUTED, fg_color=SIDE_HOVER)
        elif code == "done":
            self.countdown_title.configure(text=deadline_title)
            self.countdown_label.configure(text_color=SIDE_PRI)
            self.countdown_pill.configure(text="今日已完成", text_color=SIDE_OK, fg_color=SIDE_OK_BG)
        else:  # missed / late
            self.countdown_title.configure(text=deadline_title)
            self.countdown_label.configure(text_color=SIDE_MUTED)
            self.countdown_pill.configure(text="今晚已跳过", text_color=SIDE_MUTED, fg_color=SIDE_HOVER)

    def _refresh_offset_label(self):
        ov = getattr(self, "offset_value", None)
        has_ov = ov is not None and ov.winfo_exists()
        if self.offset is None:
            self.offset_btn.configure(text="服务器 +--")
            if has_ov:
                ov.configure(text="—")
        else:
            self.offset_btn.configure(text="服务器 %+.1fs" % self.offset)
            if has_ov:
                ov.configure(text="%+.1f 秒" % self.offset)

    # ---------- 后台任务 ----------

    def _startup(self):
        self.load_rooms()
        self.load_seat_names()
        self.load_offset()
        self._poll_log()

    def _post(self, fn):
        if self._closing:
            return
        self._q.put(fn)

    def _drain(self):
        try:
            while True:
                fn = self._q.get_nowait()
                fn()
        except queue.Empty:
            pass
        if not self._closing:
            self.after(50, self._drain)

    def _bg(self, fn, on_ok=None, on_err=None, busy=None, alert=True):
        if busy:
            self.set_status(busy, "#E5B96B")

        def worker():
            try:
                res = fn()
            except Exception as e:
                err = e
                self._post(lambda: self._bg_err(err, on_err, alert))
            else:
                self._post(lambda: self._bg_ok(res, on_ok))

        threading.Thread(target=worker, daemon=True).start()

    def _bg_ok(self, res, on_ok):
        self.set_status("就绪", "#6FBF9B")
        if on_ok:
            on_ok(res)

    def _bg_err(self, err, on_err, alert=True):
        self.set_status("出错", "#E58B80")
        if alert:
            self._show_alert(err)
        if on_err:
            on_err(err)
        else:
            messagebox.showerror("操作失败", str(err), parent=self)

    def set_status(self, text, color):
        if self._closing:
            return
        self.status_text.configure(text=text)
        self.status_dot.itemconfig(self.dot_id, fill=color)

    # ---------- 后台数据 ----------

    def load_rooms(self):
        def work():
            c = Client(timeout=15)
            return flatten_rooms(c.seat_menu())

        def done(rooms):
            if rooms:
                cur = self._current_room().get("id")
                self._set_room_options(rooms, select_id=cur)
                self.set_status("就绪", "#6FBF9B")

        self._bg(work, done, lambda _e: self.set_status("房间读取失败", "#E58B80"), busy="读取房间…")

    def load_offset(self, manual=False):
        def work():
            c = Client(timeout=10)
            return c.server_offset_precise()

        def done(off):
            self.offset = off
            self._refresh_offset_label()
            if manual:
                self.set_status("时钟已校准", "#6FBF9B")

        self._bg(work, done, (lambda _e: None) if not manual else None,
                 busy=("校准时钟…" if manual else None), alert=False)

    def refresh_task(self):
        def work():
            return rush.task_status()

        def done(status):
            self._refresh_task(status)

        self._bg(work, done, lambda _e: None)

    # ---------- 操作 ----------

    def save_account(self):
        u = self.user_var.get().strip()
        p = self.pass_entry.get()
        if not u:
            messagebox.showwarning("提示", "请填写学号 / 统一认证账号", parent=self)
            return
        if not p and not rush.has_password():
            messagebox.showwarning("提示", "请填写密码", parent=self)
            return
        try:
            if p:
                rush.save_password(p)
            cfg = rush.load_config()
            if cfg["account"].get("username") != u:
                cfg["account"]["accNo"] = ""
                cfg["account"]["name"] = ""
            cfg["account"]["username"] = u
            rush.save_config(cfg)
            rush.log("账号已更新（%s），密码已用 Windows DPAPI 加密保存" % u)
        except Exception as e:
            messagebox.showerror("保存失败", str(e), parent=self)
            return
        self.pass_entry.delete(0, "end")
        self.cfg = rush.load_config()
        self._refresh_cred()
        self._poll_log()
        self.set_status("账号已保存", "#6FBF9B")
        messagebox.showinfo("已保存", "账号已保存，可以点「测试登录」验证。", parent=self)

    def test_login(self):
        if not rush.has_password():
            messagebox.showwarning("提示", "请先保存账号密码", parent=self)
            return
        cfg = rush.load_config()
        self._enable(self.test_btn, False)
        self._bg(
            lambda: rush.do_check(cfg, quiet=True),
            self._on_check,
            lambda _e: self._enable(self.test_btn, True),
            busy="正在登录…",
        )

    def _on_check(self, res):
        self._enable(self.test_btn, True)
        self.last_result = rush.read_last()
        self._refresh_last()
        self._poll_log()
        if res.get("ok"):
            messagebox.showinfo(
                "登录正常",
                "账号：%s\n目标日期：%s\n耗时：%ss"
                % (res.get("user") or self.user_var.get(), res.get("targetDate") or "—", res.get("elapsed", "—")),
                parent=self,
            )
        else:
            messagebox.showerror("登录失败", res.get("message") or "未知错误", parent=self)

    def _log_saved_state(self, st, now):
        """保存并激活后写一条「今日任务是否被激活」的说明到日志。"""
        ts, bk = self._sc["taskStart"], self._sc["book"]
        if st["code"] == "armed":
            rush.log("今日（%s）任务已激活：今晚 %s 将自动预约 %s" % (st["today"], bk, st["tomorrow"]))
        elif now >= st["deadline"]:
            rush.log("今日任务未激活：%s 激活截止已过，本次保存不触发今晚预约；请在明天 %s 前重新保存" % (ts, ts), "WARN")
        if st["code"] == "skip":
            rush.log("注意：明天（%s）已设为不需要预约，今晚不会自动提交" % st["tomorrow"], "WARN")

    def _saved_dialog_text(self, st, now):
        """「保存并激活」后的弹窗文案：明确配置已保存，但今日任务是否被激活。"""
        ts, bk = self._sc["taskStart"], self._sc["book"]
        if st["code"] == "armed":
            return ("配置已保存，今日任务已激活（%s）。\n今晚 %s 将自动预约明天（%s）的座位。\n"
                    "每天需重新点一次「保存并激活」激活当天，明天 %s 前记得再点。"
                    % (st["today"], bk, st["tomorrow"], ts))
        if st["code"] == "skip":
            msg = "配置已保存。\n注意：明天（%s）已设为「不需要预约」，今晚不会自动提交。" % st["tomorrow"]
            if now >= st["deadline"]:
                msg += "\n另外今日已过 %s 激活截止，今日任务未激活，本次保存不会触发今晚预约。" % ts
            return msg
        # late：过了当天激活截止才保存
        return ("配置已保存，但今日任务未激活：已过 %s 激活截止。\n"
                "本次保存不会触发今晚预约；明天 %s 前再点「保存并激活」即可激活明天。" % (ts, ts))

    def cancel_today(self):
        """取消今天已保存的目标：清空 savedOn/savedAt，今晚按「未保存」跳过。"""
        now = datetime.now()
        cfg = rush.load_config()
        st = self._daily_state(cfg, now)
        if not (st["code"] == "armed" and now < st["deadline"]):
            self.cfg = cfg
            self._daily_sig = None
            self._refresh_plan()
            if st["code"] == "armed":
                msg = "已过今天 %s，今晚任务已经启动，无法取消。" % self._sc["taskStart"]
            else:
                msg = "只有「今日任务已激活且未到 %s」时可以取消今天任务。" % self._sc["taskStart"]
            messagebox.showinfo("无法取消", msg, parent=self)
            return
        if not messagebox.askyesno(
            "取消今日任务",
            "取消今天（%s）的自动预约？\n取消后今晚 %s 不会自动预约；"
            "在 %s 前再点一次「保存并激活」即可恢复。"
            % (st["today"], self._sc["taskStart"], self._sc["taskStart"]),
            parent=self,
        ):
            return
        cfg["target"]["savedOn"] = ""
        cfg["target"]["savedAt"] = ""
        rush.save_config(cfg)
        self.cfg = cfg
        self._daily_sig = None
        self._refresh_plan()
        rush.log("已取消今日任务（%s）：今晚 %s 不会自动预约" % (st["today"], self._sc["taskStart"]), "WARN")
        self._poll_log()
        self.set_status("已取消今日任务", "#6FBF9B")

    def save_target(self):
        try:
            t = self._collect_target()
        except Exception as e:
            messagebox.showwarning("提示", str(e), parent=self)
            return
        cfg = rush.load_config()
        cfg["target"].update(t)
        now = datetime.now()
        rush.mark_target_saved(cfg, now)
        rush.save_config(cfg)
        self.cfg = cfg
        st = self._daily_state(cfg, now)
        self._daily_sig = None
        self._refresh_plan()
        slots_txt = "、".join("%s–%s" % (x["start"], x["end"]) for x in t["timeSlots"])
        rush.log("配置已保存（%s）：%s %s，%s" % (
            st["today"], t["roomName"], slots_txt, " → ".join(t["seatNames"])))
        self._log_saved_state(st, now)
        self._update_dirty_ui()
        self._poll_log()
        if st["code"] == "armed":
            self.set_status("配置已保存 · 今日已激活", "#6FBF9B")
        else:
            self.set_status("配置已保存 · 今日未激活", "#E5B96B")
        messagebox.showinfo("配置已保存", self._saved_dialog_text(st, now), parent=self)

    def _collect_target(self):
        room = self._current_room()
        names = [str(x).strip() for x in self.seat_names if str(x).strip()]
        if not names:
            raise ValueError("请至少选择一个目标座位")
        if len(names) > 20:
            raise ValueError("目标座位最多 20 个")
        date_offset = 1
        if not self.time_slots:
            raise ValueError("请至少添加一个预约时段")
        slots = []
        for start, end in self.time_slots:
            if start not in self.time_options or end not in self.time_options:
                raise ValueError("时段需按 10 分钟选择")
            if end <= start:
                raise ValueError("结束时间必须晚于开始时间")
            if start < "08:00" or end > "21:30":
                raise ValueError("时段需在 08:00–21:30 之间")
            slots.append({"start": start, "end": end})
        first = slots[0]
        return {
            "roomId": int(room.get("id")),
            "roomName": room.get("name") or "",
            "seatNames": names,
            "dateOffset": date_offset,
            "start": first["start"],
            "end": first["end"],
            "timeSlots": slots,
            "sysKind": 8,
        }

    def _sync_target(self):
        try:
            t = self._collect_target()
        except Exception as e:
            messagebox.showwarning("提示", str(e), parent=self)
            return False
        cfg = rush.load_config()
        cfg["target"].update(t)
        rush.save_config(cfg)
        self.cfg = cfg
        self._refresh_plan()
        self._update_dirty_ui()
        return True

    def dry_run(self):
        if not rush.has_password():
            messagebox.showwarning("提示", "请先保存账号密码", parent=self)
            return
        if not self._sync_target():
            return
        cfg = rush.load_config()
        self._enable(self.dry_btn, False)
        self._bg(
            lambda: rush.do_dry(cfg, quiet=True),
            self._on_dry,
            lambda _e: self._enable(self.dry_btn, rush.has_password()),
            busy="试运行检查…",
        )

    def _on_dry(self, res):
        self._enable(self.dry_btn, rush.has_password())
        self.last_result = rush.read_last()
        self._refresh_last()
        self._poll_log()
        if res.get("ok"):
            lines = [
                "目标日期：%s（房间共 %s 个座位，耗时 %ss）"
                % (res.get("date") or "—", res.get("totalSeats", "—"), res.get("elapsed", "—"))
            ]
            for p in res.get("plans") or []:
                lines.append("• %s  →  %s" % (p.get("slot"), p.get("seat") or "当前无可用目标座位"))
            messagebox.showinfo("试运行结果（未实际提交）", "\n".join(lines), parent=self)
        else:
            messagebox.showerror("试运行失败", res.get("message") or "未知错误", parent=self)

    def book_now(self):
        if not rush.has_password():
            messagebox.showwarning("提示", "请先保存账号密码", parent=self)
            return
        if not messagebox.askyesno(
            "立即预约",
            "这会立即向学校系统提交预约，可能占用你今天的预约额度。\n确定现在预约吗？",
            parent=self,
        ):
            return
        if not self._sync_target():
            return
        cfg = rush.load_config()
        self._enable(self.book_btn, False)
        self._bg(
            lambda: rush.do_book_now(cfg, quiet=True),
            self._on_book,
            lambda _e: self._enable(self.book_btn, rush.has_password()),
            busy="正在提交预约…",
        )

    def _on_book(self, res):
        self._enable(self.book_btn, rush.has_password())
        self.last_result = rush.read_last()
        self._refresh_last()
        self._poll_log()
        results = res.get("results") or []
        success = sum(1 for r in results if r.get("ok"))
        lines = ["%d/%d 个时段成功" % (success, len(results))]
        for r in results:
            lines.append(
                "%s  %s  %s"
                % (r.get("slot") or "—", r.get("seat") or "—", "成功" if r.get("ok") else "失败：" + (r.get("message") or ""))
            )
        if res.get("ok"):
            messagebox.showinfo("预约结果", "\n".join(lines), parent=self)
        else:
            messagebox.showerror("预约结果", "\n".join(lines), parent=self)

    def open_log_folder(self):
        try:
            rush.LOG_DIR.mkdir(exist_ok=True)
            os.startfile(str(rush.LOG_DIR))
        except Exception as e:
            messagebox.showerror("打开失败", str(e), parent=self)

    @staticmethod
    def _mask_ids(text):
        """日志脱敏：7 位以上连续数字（学号等）只保留前 3 后 2，如 124******87。"""
        return re.sub(r"\d{7,}",
                      lambda m: m.group(0)[:3] + "*" * (len(m.group(0)) - 5) + m.group(0)[-2:], text)

    def _sanitized_log_text(self, txt):
        """复制/外发前的日志脱敏：先把登录账号替换成掩码，再把长数字串脱敏。"""
        uname = str((self.cfg.get("account") or {}).get("username") or "").strip()
        if uname:
            txt = txt.replace(uname, self._mask_ids(uname) if len(uname) >= 7 else "***")
        return self._mask_ids(txt)

    def _copy_logs(self):
        txt = self.log_text.get("1.0", "end").strip()
        if not txt:
            return
        txt = self._sanitized_log_text(txt)
        self.clipboard_clear()
        self.clipboard_append(txt)
        self.set_status("已复制日志（学号已脱敏）", "#6FBF9B")

    def _on_log_filter(self, value):
        self._log_filter = "warn" if value != "全部" else "all"
        self._log_cache = None
        self._poll_log(reschedule=False)

    # ---------- 模态对话框：管理预约时段 ----------

    def open_slot_editor(self):
        self._slot_draft = list(self.time_slots)  # 草稿：增删调序只改这里
        top = ctk.CTkToplevel(self, fg_color=BG)
        top.title("管理预约时段")
        top.geometry("620x640")
        _center_tk_window(top, self, 620, 640)
        top.minsize(560, 560)
        top.transient(self)
        top.grab_set()
        top.after(60, lambda: _center_tk_window(top, self))
        top.after(220, lambda: self._apply_icon(top))
        top.after(50, top.focus_force)

        head = ctk.CTkFrame(top, fg_color="transparent")
        head.pack(fill="x", padx=22, pady=(18, 10))
        self._label(head, "管理预约时段", size=18, color=INK, bold=True).pack(anchor="w")
        self._label(
            head, "每个时段各提交一次，中间空档不占用；改动后点「保存并关闭」生效", size=12, color=MUTED
        ).pack(anchor="w", pady=(2, 0))

        info = ctk.CTkFrame(top, fg_color=CARD, corner_radius=12, border_width=1, border_color=LINE)
        info.pack(fill="x", padx=22, pady=(0, 10))
        inner = ctk.CTkFrame(info, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=12)
        inner.columnconfigure(1, weight=1)

        room = self._current_room()
        room_text = ("%s · %s" % (room.get("floor"), room.get("name"))) if room.get("floor") else (room.get("name") or "—")
        self._label(inner, "房间", size=12, color=MUTED).grid(row=0, column=0, sticky="w")
        self._label(inner, room_text, size=12, color=INK, bold=True).grid(row=0, column=1, sticky="w", padx=(12, 0))
        self._label(inner, "日期", size=12, color=MUTED).grid(row=1, column=0, sticky="w", pady=(3, 0))
        self._label(inner, self._date_text(), size=12, color=INK).grid(row=1, column=1, sticky="w", padx=(12, 0), pady=(3, 0))
        self._label(inner, "座位", size=12, color=MUTED).grid(row=2, column=0, sticky="w", pady=(3, 0))
        seat_text = " → ".join(self.seat_names) or "未选择"
        self._label(inner, seat_text, size=12, color=PRIMARY, bold=True, wraplength=350).grid(
            row=2, column=1, sticky="w", padx=(12, 0), pady=(3, 0)
        )

        def on_close():
            # 关闭 = 丢弃草稿，主界面时段与 config.json 都不受影响
            self._slot_draft = None
            self.slots_list = None
            self._render_slots()
            top.destroy()

        def change_seats():
            on_close()
            self.open_seat_picker()

        self._button(inner, "去选座", change_seats, "ghost", height=28, width=72, size=11).grid(
            row=2, column=2, sticky="e", padx=(8, 0)
        )

        # 快捷预设
        preset_row = ctk.CTkFrame(top, fg_color="transparent")
        preset_row.pack(fill="x", padx=22, pady=(0, 8))
        self._label(preset_row, "快捷预设：", size=12, color=MUTED).pack(side="left")
        presets = [
            ("上午 08:00–11:40", "08:00", "11:40"),
            ("下午 14:10–17:30", "14:10", "17:30"),
            ("晚间 18:00–21:30", "18:00", "21:30"),
            ("全天 08:00–21:30", "08:00", "21:30"),
        ]
        for label, s_val, e_val in presets:
            self._button(
                preset_row,
                label,
                lambda s=s_val, e=e_val: self.add_slot(s, e),
                "soft",
                height=28,
                width=0,
                size=11,
            ).pack(side="left", padx=(4, 0))

        # 自定义添加
        def _opt(var):
            om = ctk.CTkOptionMenu(
                add_row,
                variable=var,
                values=self.time_options,
                width=96,
                height=36,
                corner_radius=8,
                fg_color=CARD,
                button_color=SUBCARD,
                button_hover_color=GHOST_HOVER,
                text_color=INK,
                dropdown_fg_color=CARD,
                dropdown_hover_color=PRIMARY_SOFT,
                dropdown_text_color=INK,
                font=self._font(size=12, family=MONO),
            )
            self._attach_scroll_dropdown(om)
            return om

        add_row = ctk.CTkFrame(top, fg_color="transparent")
        add_row.pack(fill="x", padx=22, pady=(2, 8))
        self._label(add_row, "自定义：", size=12, color=MUTED).pack(side="left")
        self._label(add_row, "开始", size=12, color=MUTED).pack(side="left")
        _opt(self.start_var).pack(side="left", padx=(6, 12))
        self._label(add_row, "结束", size=12, color=MUTED).pack(side="left")
        _opt(self.end_var).pack(side="left", padx=(6, 12))
        self._button(add_row, "添加时段", self.add_slot, "primary", height=36, width=92).pack(side="left")

        list_head = ctk.CTkFrame(top, fg_color="transparent")
        list_head.pack(fill="x", padx=22, pady=(2, 4))
        self._label(list_head, "已选时段列表（按提交顺序）", size=12, color=MUTED).pack(side="left")
        self._label(list_head, "点行选中 · 行内 ‹ › 调序、× 删除", size=10, color=MUTED2).pack(side="right")

        list_card = ctk.CTkFrame(top, fg_color=CARD, corner_radius=12, border_width=1, border_color=LINE)
        list_card.pack(fill="both", expand=True, padx=22)
        self.slots_list = _SlotList(list_card, self)
        self.slots_list.pack(fill="both", expand=True, padx=6, pady=6)

        def clear_all():
            if not self._slot_draft:
                return
            if not messagebox.askyesno(
                "清空全部",
                "确定删除所有预约时段吗？\n每日任务会保留，只是暂时不预约；以后添加时段即可继续使用。\n"
                "点「保存并关闭」后生效，点「关闭」可反悔。",
                parent=top,
            ):
                return
            self._slot_draft.clear()
            self._render_slots()

        def save_and_close():
            if not self._slot_draft:
                # 草稿清空并保存：提交空时段（今晚不提交），不标记今日激活
                self.time_slots = []
                self._slot_draft = None
                cfg = rush.load_config()
                cfg["target"]["timeSlots"] = []
                rush.save_config(cfg)
                self.cfg = cfg
                self._daily_sig = None
                self._render_slots()
                self._refresh_plan()
                rush.log("已清空所有预约时段（每日任务保留，今晚不会自动提交）")
                self.set_status("已清空所有时段", "#6FBF9B")
                self._poll_log()
                self.slots_list = None
                top.destroy()
                return
            draft = list(self._slot_draft)
            old_slots = list(self.time_slots)
            self.time_slots = list(draft)  # 临时借用正式列表跑校验，通过才算提交
            try:
                t = self._collect_target()
            except Exception as e:
                self.time_slots = old_slots  # 校验失败：正式列表还原，草稿保留继续改
                self._slot_draft = list(draft)
                messagebox.showwarning("提示", str(e), parent=top)
                return
            self._slot_draft = None
            cfg = rush.load_config()
            cfg["target"].update(t)
            now = datetime.now()
            rush.mark_target_saved(cfg, now)
            rush.save_config(cfg)
            self.cfg = cfg
            st = self._daily_state(cfg, now)
            rush.log(
                "配置已保存（%s）：%s %s，%s"
                % (
                    st["today"],
                    t["roomName"],
                    "、".join("%s–%s" % (x["start"], x["end"]) for x in t["timeSlots"]),
                    "、".join(t["seatNames"]),
                )
            )
            self._log_saved_state(st, now)
            if st["code"] == "armed":
                self.set_status("配置已保存 · 今日已激活", "#6FBF9B")
            else:
                self.set_status("配置已保存 · 今日未激活", "#E5B96B")
            self._poll_log()
            self._daily_sig = None
            self._refresh_plan()
            on_close()

        btns = ctk.CTkFrame(top, fg_color="transparent")
        btns.pack(fill="x", padx=22, pady=14)
        self._button(btns, "清空全部", clear_all, "danger", height=34, width=80).pack(side="left")
        self._button(btns, "保存并关闭", save_and_close, "primary", height=34, width=110).pack(side="right")
        self._button(btns, "关闭", on_close, "ghost", height=34, width=66).pack(side="right", padx=(0, 8))

        top.protocol("WM_DELETE_WINDOW", on_close)
        self._render_slots()

    # ---------- 模态对话框：选座 / 可约时段 ----------

    def open_seat_picker(self):
        if not rush.has_password():
            messagebox.showwarning("提示", "请先保存账号密码", parent=self)
            return
        try:
            t = self._collect_target()
        except Exception:
            # 允许在尚未选座位时打开全房间选座！
            room = self._current_room()
            t = {
                "roomId": int(room.get("id")),
                "roomName": room.get("name") or "",
                "seatNames": list(self.seat_names),
                "dateOffset": 1,
            }
        date = (datetime.now() + timedelta(days=t["dateOffset"])).strftime("%Y-%m-%d")

        top = ctk.CTkToplevel(self, fg_color=BG)
        top.title("选座 / 可约时段 — %s" % t["roomName"])
        top.geometry("880x680")
        _center_tk_window(top, self, 880, 680)
        top.minsize(760, 560)
        top.transient(self)
        top.grab_set()
        top.after(60, lambda: _center_tk_window(top, self))
        top.after(220, lambda: self._apply_icon(top))
        top.after(50, top.focus_force)

        head = ctk.CTkFrame(top, fg_color="transparent")
        head.pack(fill="x", padx=22, pady=(18, 10))
        self._label(head, "选座 / 可约时段 — %s" % t["roomName"], size=18, color=INK, bold=True).pack(anchor="w")

        def slot_summary():
            parts = ["%s–%s" % x for x in self.time_slots[:2]]
            if len(self.time_slots) > 2:
                parts.append("等 %d 个" % len(self.time_slots))
            return "、".join(parts) if parts else "未设置时段"

        header_label = self._label(
            head, "%s  ·  时段 %s  ·  正在读取…" % (date, slot_summary()), size=12, color=MUTED
        )
        header_label.pack(anchor="w", pady=(2, 0))

        only_var = tk.BooleanVar(value=False)  # 默认逛全房间挑新座位，已选座位靠徽章识别

        filter_card = ctk.CTkFrame(top, fg_color=CARD, corner_radius=12, border_width=1, border_color=LINE)
        filter_card.pack(fill="x", padx=22, pady=(0, 10))
        filter_row = ctk.CTkFrame(filter_card, fg_color="transparent")
        filter_row.pack(fill="x", padx=12, pady=10)
        filter_entry = self._entry(filter_row, placeholder="筛选座位号…", height=32)
        filter_entry.configure(width=170)
        filter_entry.pack(side="left")

        chk = ctk.CTkCheckBox(
            filter_row,
            text="只看优先级座位",
            variable=only_var,
            command=lambda: render_rows(),
            font=self._font(size=12),
            text_color=INK,
            fg_color=PRIMARY,
            hover_color=PRIMARY_HOVER,
            border_color=GHOST_BORDER,
            checkmark_color="#FFFFFF",
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=5,
        )
        chk.pack(side="left", padx=(14, 0))
        self._label(filter_row, "Ctrl+点击多选 · 双击直接加入优先级", size=11, color=MUTED2).pack(
            side="left", padx=(10, 0)
        )
        refresh_btn = self._button(filter_row, "刷新数据", None, "ghost", height=32, width=88, size=11)
        refresh_btn.pack(side="right")

        tree_card = ctk.CTkFrame(top, fg_color=CARD, corner_radius=12, border_width=1, border_color=LINE)
        tree_card.pack(fill="both", expand=True, padx=22)
        wrap = ctk.CTkFrame(tree_card, fg_color=CARD)
        wrap.pack(fill="both", expand=True, padx=8, pady=8)

        tree = ttk.Treeview(
            wrap,
            columns=("seat", "status", "segments"),
            show="headings",
            style="QiZuo.Treeview",
            selectmode="extended",
        )
        tree.heading("seat", text="座位号")
        tree.heading("status", text="状态")
        tree.heading("segments", text="可约时段")
        tree.column("seat", width=150, anchor="w")
        tree.column("status", width=100, anchor="center")
        tree.column("segments", width=440, anchor="w")
        scroll = ctk.CTkScrollbar(wrap, command=tree.yview, width=12)
        tree.config(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        tree.tag_configure("busy", foreground="#9BA6B5")
        tree.tag_configure("free", foreground=INK)
        tree.tag_configure("partial", foreground=WARN)

        seg_row = ctk.CTkFrame(top, fg_color=CARD, corner_radius=10, border_width=1, border_color=LINE)
        seg_row.pack(fill="x", padx=22, pady=(10, 0))
        seg_inner = ctk.CTkFrame(seg_row, fg_color="transparent")
        seg_inner.pack(fill="x", padx=12, pady=8)
        self._label(seg_inner, "选中座位的空闲时段：", size=12, color=MUTED).pack(side="left")
        seg_var = tk.StringVar()
        seg_combo = ctk.CTkOptionMenu(
            seg_inner,
            variable=seg_var,
            values=["—"],
            width=220,
            height=34,
            corner_radius=8,
            fg_color=SUBCARD,
            button_color=GHOST,
            button_hover_color=GHOST_HOVER,
            text_color=INK,
            dropdown_fg_color=CARD,
            dropdown_hover_color=PRIMARY_SOFT,
            dropdown_text_color=INK,
            font=self._font(size=12, family=MONO),
        )
        self._attach_scroll_dropdown(seg_combo)
        seg_combo.pack(side="left", padx=(6, 10))
        seg_combo.set("—")
        use_btn = self._button(seg_inner, "加入预约时段", None, "primary", height=34, width=112)
        use_btn.pack(side="left")

        status = self._label(top, "正在读取座位…", size=12, color=MUTED)
        status.pack(fill="x", padx=22, pady=(8, 0))

        btns = ctk.CTkFrame(top, fg_color="transparent")
        btns.pack(fill="x", padx=22, pady=12)
        all_btn = self._button(btns, "全选有空闲", None, "ghost", height=34, width=98)
        all_btn.pack(side="left")
        clear_btn = self._button(btns, "清空优先级", None, "danger_soft", height=34, width=98)
        clear_btn.pack(side="left", padx=(8, 0))
        add_btn = self._button(btns, "加入优先级", None, "soft", height=34, width=104)
        add_btn.pack(side="right")
        close_btn = self._button(btns, "关闭", top.destroy, "ghost", height=34, width=72)
        close_btn.pack(side="right", padx=(0, 8))

        seat_segments = {}
        pick_order = []
        prev_sel = set()

        def snap_up(hm):
            h, m = _hm(hm)
            total = ((h * 60 + m + 9) // 10) * 10
            return "%02d:%02d" % (total // 60, total % 60)

        def snap_down(hm):
            h, m = _hm(hm)
            total = ((h * 60 + m) // 10) * 10
            return "%02d:%02d" % (total // 60, total % 60)

        def add_selected():
            selected = {tree.item(iid, "values")[0] for iid in tree.selection() if tree.item(iid, "values")}
            names = [n for n in pick_order if n in selected]
            if not names:
                names = [tree.item(iid, "values")[0] for iid in tree.selection() if tree.item(iid, "values")]
            if not names:
                return
            for n in names:
                self._add_to_chain(n)
            self._render_chain()
            status.configure(
                text="已加入 %d 个座位，当前优先级：%s" % (len(names), " → ".join(self.seat_names[-6:])),
                text_color=PRIMARY,
            )

        def select_free():
            tree.selection_remove(tree.selection())
            for iid in tree.get_children():
                tags = tree.item(iid, "tags") or ()
                if "free" in tags or "partial" in tags:
                    tree.selection_add(iid)

        def on_select(_event=None):
            sel = set(tree.selection())
            added = sel - prev_sel
            removed = prev_sel - sel
            for iid in added:
                try:
                    name = tree.item(iid, "values")[0]
                except Exception:
                    continue
                if name not in pick_order:
                    pick_order.append(name)
            for iid in removed:
                try:
                    name = tree.item(iid, "values")[0]
                except Exception:
                    continue
                if name in pick_order:
                    pick_order.remove(name)
            prev_sel.clear()
            prev_sel.update(sel)
            if not sel:
                seg_combo.configure(values=["—"])
                seg_var.set("—")
                return
            first = tree.selection()[0]
            name = tree.item(first, "values")[0]
            segs = seat_segments.get(name, [])
            if segs:
                seg_combo.configure(values=segs)
                seg_var.set(segs[0])
            else:
                seg_combo.configure(values=["无空闲"])
                seg_var.set("无空闲")

        def use_segment():
            val = seg_var.get()
            if "–" not in val:
                status.configure(text="请先选择一个有空闲时段的座位", text_color=WARN)
                return
            a, b = val.split("–", 1)
            a, b = snap_up(a), snap_down(b)
            if b <= a:
                return
            if self.add_slot(a, b, quiet=True):
                header_label.configure(
                    text="%s  ·  时段 %s  ·  数据 %s" % (date, slot_summary(), datetime.now().strftime("%H:%M:%S"))
                )
                status.configure(
                    text="已加入时段 %s–%s；回主界面点「保存并激活」生效" % (a, b),
                    text_color=PRIMARY,
                )
            else:
                status.configure(text="该时段已在列表中", text_color=WARN)

        def clear_picker_chain():
            if not self.seat_names:
                status.configure(text="优先级座位已经是空的", text_color=MUTED)
                return
            if not messagebox.askyesno(
                "清空优先级",
                "确定清空主界面的全部 %d 个优先级座位吗？\n"
                "这不是取消表格多选，清空后需重新挑选并点「保存并激活」。" % len(self.seat_names),
                parent=top,
            ):
                return
            self.clear_chain()
            pick_order.clear()
            prev_sel.clear()
            tree.selection_remove(tree.selection())
            status.configure(text="已清空优先级座位，请重新选择", text_color=PRIMARY)
            render_rows()

        def work():
            c = Client(timeout=20)
            c.login(rush.load_config()["account"]["username"], rush.load_password())
            seats = c.get_seats(t["roomId"], date)
            day_start = datetime.strptime(date + " 08:00", "%Y-%m-%d %H:%M").timestamp()
            day_end = datetime.strptime(date + " 21:30", "%Y-%m-%d %H:%M").timestamp()
            out = []
            for s in seats:
                segs = c.free_segments(s, day_start, day_end)
                seg_text = [
                    "%s–%s" % (datetime.fromtimestamp(b).strftime("%H:%M"), datetime.fromtimestamp(e).strftime("%H:%M"))
                    for b, e in segs
                ]
                out.append((s.get("devName"), seg_text))
            order = {str(x).strip().upper(): i for i, x in enumerate(self.seat_names)}
            out.sort(key=lambda x: (order.get(str(x[0]).upper(), 999), str(x[0])))
            return out

        all_rows = []

        def render_rows(*_args):
            for iid in tree.get_children():
                tree.delete(iid)
            names = {str(x).strip().upper() for x in self.seat_names}
            rows = (
                [r for r in all_rows if str(r[0]).strip().upper() in names]
                if (only_var.get() and names)
                else list(all_rows)
            )
            q = filter_entry.get().strip().upper()
            if q:
                rows = [r for r in rows if q in str(r[0]).upper()]

            for name, segs in rows:
                seat_segments[name] = segs
                if not segs:
                    state, tag, text = "已满", "busy", "—"
                else:
                    state, tag, text = "有空闲", "free", "、".join(segs)
                if str(name).strip().upper() in names:
                    state += " · ★已在优先级"
                tree.insert("", "end", values=(name, state, text), tags=(tag,))

            label = "优先级座位" if (only_var.get() and names) else "全部座位"
            status.configure(
                text="%s %d 个，有空闲时段的 %d 个" % (label, len(rows), sum(1 for _, s in rows if s)),
                text_color=MUTED,
            )
            prev_sel.clear()
            children = tree.get_children()
            if children:
                tree.selection_set(children[0])
                tree.focus(children[0])
                tree.see(children[0])
                on_select()
            else:
                seg_combo.configure(values=["—"])
                seg_var.set("—")

        def done(rows):
            if not top.winfo_exists():
                return
            all_rows[:] = rows
            header_label.configure(
                text="%s  ·  时段 %s  ·  数据 %s" % (date, slot_summary(), datetime.now().strftime("%H:%M:%S"))
            )
            render_rows()

        def fail(e):
            if not top.winfo_exists():
                return
            status.configure(text=str(e), text_color=DANGER)

        def load():
            status.configure(text="正在读取座位…", text_color=MUTED)
            self._bg(
                work,
                lambda rows: self.after(0, lambda: done(rows)),
                lambda e: self.after(0, lambda: fail(e)),
            )

        add_btn.configure(command=add_selected)
        all_btn.configure(command=select_free)
        use_btn.configure(command=use_segment)
        clear_btn.configure(command=clear_picker_chain)
        refresh_btn.configure(command=load)
        filter_entry.bind("<KeyRelease>", render_rows)
        tree.bind("<<TreeviewSelect>>", on_select)
        tree.bind("<Double-1>", lambda _e: add_selected())

        load()

    # ---------- 轮询 ----------

    def _tick(self):
        if self._closing:
            return
        local_now = datetime.now()
        today = local_now.strftime("%Y-%m-%d")
        if getattr(self, "_today", None) != today:
            # 跨天：重新读配置，按日状态从「今天已保存」回到「今日尚未保存」
            self._today = today
            self.cfg = rush.load_config()
            self._daily_sig = None

        cfg = self.cfg or rush.load_config()
        st = self._daily_state(cfg, local_now)
        target, use_server = self._countdown_target(st, local_now)
        sec = self._countdown_seconds(target, use_server, local_now, self.offset)
        self.countdown_var.set("%02d:%02d:%02d" % (sec // 3600, sec % 3600 // 60, sec % 60))
        self._refresh_plan()
        self._update_dirty_ui()
        self.after(1000, self._tick)

    def _poll_log(self, reschedule=True):
        if self._closing:
            return
        log_text = getattr(self, "log_text", None)
        if log_text is None or not log_text.winfo_exists():
            return  # 日志页还没构建（懒构建），首次切到日志页时再调度
        today = datetime.now().strftime("%Y-%m-%d")
        if getattr(self, "_log_title_date", None) != today:
            self._log_title_date = today  # 跨天后标题日期跟上实际日志文件
            for lbl, fmt in ((getattr(self, "log_subtitle", None),
                              "今日 logs/%s.log · 每 2 秒刷新 · 仅保存在本机"),
                             (getattr(self, "log_strip_label", None), "logs/%s.log")):
                if lbl is not None and lbl.winfo_exists():
                    lbl.configure(text=fmt % today)
        try:
            path = rush.LOG_DIR / (today + ".log")
            text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
        except Exception:
            text = ""
        cache_key = (self._log_filter, text)
        if cache_key != self._log_cache:
            self._log_cache = cache_key
            at_bottom = self.log_text.yview()[1] >= 0.999
            lines = text.splitlines()[-250:]
            if self._log_filter == "warn":
                lines = [ln for ln in lines if ("[ERROR]" in ln or "[WARN]" in ln)]
            self.log_text.config(state="normal")
            self.log_text.delete("1.0", "end")
            if not lines:
                empty_msg = (
                    "今日暂无异常或警告日志。\n切到「全部」可看完整记录。\n"
                    if self._log_filter == "warn"
                    else "暂无日志。\n保存账号后点「测试登录」，或等今晚 %s 任务运行后，这里会显示记录。\n"
                    % self._sc["taskStart"]
                )
                self.log_text.insert("end", empty_msg, "muted")
            for line in lines:
                tag = (
                    "error"
                    if "[ERROR]" in line
                    else ("warn" if "[WARN]" in line else ("ok" if "[OK]" in line else None))
                )
                self.log_text.insert("end", line + "\n", tag)
            if at_bottom:
                self.log_text.see("end")
            self.log_text.config(state="disabled")
        if reschedule:
            self.after(2000, self._poll_log)

    def _poll_status(self):
        if self._closing:
            return
        self.last_result = rush.read_last()
        self._refresh_last()
        self.after(5000, self._poll_status)

    def _on_close(self):
        self._closing = True
        try:
            self.destroy()
        except Exception:
            pass


def main():
    smoke = "--smoke" in sys.argv
    app = None
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:
        app = QiZuo()
        if smoke:
            app.update()
            print("window", app.winfo_width(), app.winfo_height(), flush=True)
            app._show_page("log")  # 日志页懒构建：切过去再量
            app.update()
            print("log", app.log_text.winfo_width(), app.log_text.winfo_height(), flush=True)
            app.after(1200, app.destroy)
        app.mainloop()
    except Exception:
        # 窗口在首帧前就被关闭（或 --smoke 自动销毁）时，CTk 的首次 mainloop 标题栏处理
        # 仍会去调 wm_state 而抛 TclError —— 属于正常关闭路径，不记 crash.log、不弹窗。
        if smoke or (app is not None and getattr(app, "_closing", False)):
            return
        tb = traceback.format_exc()
        try:
            (APP_DIR / "crash.log").write_text(tb, encoding="utf-8")
        except Exception:
            pass
        try:
            messagebox.showerror("启动失败", tb[-1200:])
        except Exception:
            pass

if __name__ == "__main__":
    main()
