"""状态文案口径回归：配置保存 vs 今日激活；倒计时带日期与明确指向。"""
import copy
import sys
import unittest
from datetime import datetime
from unittest import mock

import rush
from tests.helpers import IsolatedData

if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

try:
    import gui
except Exception:  # pragma: no cover
    gui = None


def _cfg():
    cfg = copy.deepcopy(rush.DEFAULTS)
    cfg["target"]["roomName"] = "电子阅览室"
    cfg["target"]["seatNames"] = ["4F-A114", "4F-A113"]
    cfg["target"]["timeSlots"] = [{"start": "09:20", "end": "17:00"}]
    return cfg


def _st(code):
    now = datetime(2026, 12, 30, 20, 52, 0)
    return {
        "now": now, "today": "2026-12-30", "tomorrow": "2026-12-31",
        "saved": code in ("armed", "late", "done"),
        "saved_at": datetime(2026, 12, 30, 20, 52, 0),
        "late": code == "late", "skip": code == "skip", "has_slots": code != "noslot",
        "deadline": datetime(2026, 12, 30, 17, 56, 0),
        "book": datetime(2026, 12, 30, 18, 0, 0),
        "code": code,
    }


@unittest.skipIf(gui is None, "gui 不可导入")
@unittest.skipUnless(sys.platform == "win32", "界面文案测试仅在 Windows 桌面运行")
class UiCopyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._data = IsolatedData()
        cls._td = cls._data.__enter__()
        rush.save_password("test-pass")
        rush.save_config(_cfg())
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
        self.cfg = _cfg()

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

    def _apply(self, code, cfg=None):
        self.app._apply_daily_state(_st(code), cfg or self.cfg)
        self.app.update()

    def test_armed_copy(self):
        self._apply("armed")
        self.assertEqual(self.app.daily_title.cget("text"), "今日任务已激活")
        self.assertEqual(self.app.daily_meta.cget("text"), "12-30 20:52")
        self.assertIn("12-30 18:00 自动提交", self.app.countdown_title.cget("text"))
        self.assertEqual(self.app.plan_badge.cget("text"), "今晚将提交")

    def test_late_copy_separates_config_and_activation(self):
        self._apply("late")
        self.assertEqual(self.app.daily_title.cget("text"), "已保存配置，今日未激活")
        self.assertIn("12-31 17:56 保存截止", self.app.countdown_title.cget("text"))
        self.assertNotIn("保存目标", self.app.daily_title.cget("text"))
        self.assertEqual(self.app.plan_badge.cget("text"), "今晚不提交")

    def test_unsaved_copy(self):
        self._apply("unsaved")
        self.assertEqual(self.app.daily_title.cget("text"), "今日任务未激活")
        self.assertIn("12-30 17:56 保存截止", self.app.countdown_title.cget("text"))

    def test_plan_shows_submit_count_and_full_names(self):
        self._apply("armed")
        self.assertIn("将提交 1 次", self.app.plan_slots.cget("text"))
        self.assertIn("电子阅览室", self.app.plan_head.cget("text"))
        cfg2 = _cfg()
        cfg2["target"]["timeSlots"] = [{"start": "09:20", "end": "12:00"},
                                       {"start": "13:00", "end": "17:00"}]
        self.app._apply_daily_state(_st("armed"), cfg2)
        self.app.update()
        self.assertIn("将提交 2 次", self.app.plan_slots.cget("text"))

    def test_book_button_is_solid_danger(self):
        self.assertEqual(self.app.book_btn.cget("fg_color"), gui.DANGER)
        self.assertEqual(self.app.book_btn.cget("text_color"), "#FFFFFF")


if __name__ == "__main__":
    unittest.main()
