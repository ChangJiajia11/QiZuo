"""弹窗居中回归测试（由开发期弹窗探针脚本移植）。

需要 Windows 桌面会话；无图形环境时自动跳过。
"""
import ctypes
import sys
import threading
import time
import unittest
from unittest import mock

if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

import gui
import rush
from tests.helpers import IsolatedData

TOL = 3  # 允许的像素误差


@unittest.skipUnless(sys.platform == "win32", "弹窗居中仅支持 Windows")
class PopupCenterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._data = IsolatedData()
        cls._td = cls._data.__enter__()
        rush.save_password("test-pass")
        rush.save_config(rush.load_config())
        try:
            app = cls._new_app()
            app.destroy()
        except Exception as e:  # pragma: no cover
            cls._data.__exit__(None, None, None)
            raise unittest.SkipTest("当前环境无法创建图形窗口：%s" % e)

    @classmethod
    def tearDownClass(cls):
        cls._data.__exit__(None, None, None)

    @staticmethod
    def _new_app():
        with mock.patch.object(gui.QiZuo, "_startup", lambda self: None), \
                mock.patch.object(gui.QiZuo, "_poll_log", lambda self, reschedule=True: None), \
                mock.patch.object(gui.QiZuo, "_poll_status", lambda self: None), \
                mock.patch.object(gui.QiZuo, "_refresh_task", lambda self: None), \
                mock.patch.object(gui.QiZuo, "_bring_front", lambda self: None), \
                mock.patch.object(gui.QiZuo, "_bg", lambda self, *a, **k: None):
            app = gui.QiZuo()
            app.update()
            return app

    def setUp(self):
        self.app = self._new_app()

    def tearDown(self):
        try:
            self.app._closing = True
            for aid in self.app.tk.eval("after info").split():
                try:
                    self.app.after_cancel(aid)
                except Exception:
                    pass
            self.app.destroy()
        except Exception:
            pass

    def _assert_centered(self, win, parent):
        cx, cy = gui._client_center(win.winfo_id())
        px, py = gui._client_center(parent.winfo_id())
        self.assertLessEqual(abs(cx - px), TOL, "水平偏移 %.1fpx" % abs(cx - px))
        self.assertLessEqual(abs(cy - py), TOL, "垂直偏移 %.1fpx" % abs(cy - py))

    def test_slot_editor_centered(self):
        self.app.open_slot_editor()
        self.app.update()
        top = [w for w in self.app.winfo_children()
               if isinstance(w, gui.ctk.CTkToplevel) and w.title() == "管理预约时段"][-1]
        time.sleep(0.12)
        self.app.update()
        self._assert_centered(top, self.app)
        top.destroy()
        self.app.slots_list = None

    def test_seat_picker_centered(self):
        self.app.open_seat_picker()
        self.app.update()
        top = [w for w in self.app.winfo_children()
               if isinstance(w, gui.ctk.CTkToplevel) and "选座" in w.title()][-1]
        time.sleep(0.12)
        self.app.update()
        self._assert_centered(top, self.app)
        top.destroy()

    def test_messagebox_wrapped(self):
        self.assertIsInstance(gui.messagebox, gui._CenteredMessageBox)

    def test_native_messagebox_centered(self):
        def _popup():
            ctypes.windll.user32.MessageBoxW(0, "probe", "居中测试", 0)

        t = threading.Thread(target=_popup, daemon=True)
        t.start()
        time.sleep(0.35)
        gui._center_native_dialog("居中测试", self.app)
        self.app.update()
        user32 = ctypes.windll.user32
        found = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _enum(hwnd, _):
            n = user32.GetWindowTextLengthW(hwnd)
            if n > 0:
                b = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, b, n + 1)
                if b.value == "居中测试":
                    found.append(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(_enum), 0)
        if not found:
            self.fail("未找到原生提示框测试窗口")
        try:
            cx, cy = gui._client_center(found[0])
            px, py = gui._client_center(self.app.winfo_id())
            self.assertLessEqual(abs(cx - px), TOL)
            self.assertLessEqual(abs(cy - py), TOL)
        finally:
            user32.PostMessageW(found[0], 0x0010, 0, 0)  # WM_CLOSE


if __name__ == "__main__":
    unittest.main()
