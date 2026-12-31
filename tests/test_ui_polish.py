"""体验打磨回归：调度时刻读 config、导航键盘可达、未保存提示、日志脱敏、安装 CTA。"""
import copy
import sys
import unittest
from datetime import datetime
from unittest import mock

import rush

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

from tests.helpers import IsolatedData


class ScheduleConfigTest(unittest.TestCase):
    """schedule.taskStart / check / book 真正从 config 读，不再是写死的常量。"""

    def test_default_schedule(self):
        with IsolatedData():
            self.assertEqual(rush.schedule(),
                             {"taskStart": "17:56", "check": "17:57", "book": "18:00"})
            self.assertEqual(rush.task_start_dt(datetime(2026, 12, 31).date()),
                             datetime(2026, 12, 31, 17, 56))

    def test_custom_schedule_takes_effect(self):
        with IsolatedData():
            cfg = rush.load_config()
            cfg["schedule"] = {"taskStart": "17:50", "check": "17:51", "book": "17:55"}
            rush.save_config(cfg)
            self.assertEqual(rush.schedule()["taskStart"], "17:50")
            self.assertEqual(rush.task_start_dt(datetime(2026, 12, 31).date()),
                             datetime(2026, 12, 31, 17, 50))
            cfg["target"]["savedOn"] = "2026-12-31"
            cfg["target"]["savedAt"] = "2026-12-31 17:52:00"
            # 17:52 晚于自定义截止 17:50 → 今日未激活（旧逻辑固定 17:56 会误判为已激活）
            self.assertFalse(rush.armed_today(cfg, now=datetime(2026, 12, 31, 18, 0)))
            self.assertEqual(rush.status()["taskStart"], "17:50")

    def test_invalid_schedule_falls_back(self):
        cfg = copy.deepcopy(rush.DEFAULTS)
        cfg["schedule"] = {"taskStart": "25:99", "check": "", "book": "abc"}
        self.assertEqual(rush.schedule(cfg),
                         {"taskStart": "17:56", "check": "17:57", "book": "18:00"})


class MaskIdsTest(unittest.TestCase):
    def test_mask_keeps_edges(self):
        out = gui.QiZuo._mask_ids("登录成功：20230101001（accNo=900101）")
        self.assertIn("202******01", out)
        self.assertNotIn("20230101001", out)
        self.assertIn("900101", out)  # 6 位短号不动

    def test_short_numbers_unchanged(self):
        self.assertEqual(gui.QiZuo._mask_ids("17:56 · 6 楼 · 4F-A114"), "17:56 · 6 楼 · 4F-A114")


@unittest.skipIf(gui is None, "gui 不可导入")
@unittest.skipUnless(sys.platform == "win32", "界面测试仅在 Windows 桌面运行")
class UiPolishTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._data = IsolatedData()
        cls._td = cls._data.__enter__()
        rush.save_password("test-pass")
        cfg = rush.load_config()
        cfg["target"].update({
            "roomId": 6, "roomName": "电子阅览室",
            "seatNames": ["4F-A114", "4F-A113"],
            "timeSlots": [{"start": "09:20", "end": "17:00"}],
        })
        cfg["schedule"] = {"taskStart": "17:50", "check": "17:51", "book": "17:55"}
        rush.save_config(cfg)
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

    def _st(self, code):
        now = datetime(2026, 12, 31, 16, 0, 0)
        return {
            "now": now, "today": "2026-12-31", "tomorrow": "2027-01-01",
            "saved": code in ("armed", "done", "late"),
            "saved_at": datetime(2026, 12, 31, 16, 0, 0) if code in ("armed", "done", "late") else None,
            "late": code == "late", "skip": code == "skip", "has_slots": True,
            "deadline": now.replace(hour=17, minute=50, second=0),
            "book": now.replace(hour=17, minute=55, second=0),
            "code": code,
        }

    def test_schedule_copy_follows_config(self):
        app = self.app
        self.assertEqual(app._sc, {"taskStart": "17:50", "check": "17:51", "book": "17:55"})
        app._apply_daily_state(self._st("armed"), app.cfg)
        self.assertIn("17:50 校验通过", app.daily_desc.cget("text"))
        self.assertIn("今晚 17:55 自动提交", app.daily_desc.cget("text"))
        app._apply_daily_state(self._st("unsaved"), app.cfg)
        self.assertIn("请在 17:50 前点「保存并激活」", app.daily_desc.cget("text"))

    def test_nav_is_keyboard_focusable(self):
        app = self.app
        for key, item in app._nav_items.items():
            c = item["row"]._canvas
            self.assertEqual(str(c.cget("takefocus")), "1")
            self.assertTrue(c.bind("<Return>"))
            self.assertTrue(c.bind("<space>"))
        # Tab 顺序（tk_focusNext 链）里能走到导航画布
        seen, w = set(), app
        for _ in range(80):
            w = app.tk.call("tk_focusNext", w)
            if not w or str(w) in seen:
                break
            seen.add(str(w))
        nav_canvases = {str(item["row"]._canvas) for item in app._nav_items.values()}
        self.assertTrue(nav_canvases & seen)

    def test_nav_return_switches_page(self):
        app = self.app
        app._show_page("target")
        c = app._nav_items["log"]["row"]._canvas
        c.focus_set()
        app.update()
        c.event_generate("<Return>")
        app.update()
        self.assertEqual(app._page, "log")

    def test_dirty_hint_on_unsaved_change(self):
        app = self.app
        app._show_page("target")
        app._update_dirty_ui()
        self.assertEqual(app.dirty_hint.cget("text"), "")
        app._add_to_chain("4F-A199")
        app._render_chain()
        self.assertEqual(app.dirty_hint.cget("text"), "● 有未保存的更改")
        app.seat_names.remove("4F-A199")
        app._render_chain()
        self.assertEqual(app.dirty_hint.cget("text"), "")

    def test_hero_task_cta_visibility(self):
        app = self.app
        app.task_status = "missing"
        app._sync_hero_task_cta()
        app.update()
        self.assertTrue(app.hero_task_cta.winfo_manager())
        self.assertIn("去安装", app.hero_task_cta.cget("text"))
        app.task_status = "stale"
        app._sync_hero_task_cta()
        self.assertIn("路径已失效", app.hero_task_cta.cget("text"))
        app.task_status = "ok"
        app._sync_hero_task_cta()
        self.assertFalse(app.hero_task_cta.winfo_manager())

    def test_target_page_scrolls_on_small_window(self):
        app = self.app
        self.assertTrue(hasattr(app, "scroll_target"))
        app._show_page("account")  # 账号页懒构建：切过去再断言
        app.update()
        self.assertTrue(hasattr(app, "scroll_account"))
        app._show_page("target")
        app.update()
        cv = app.scroll_target._parent_canvas
        app.geometry("900x600")
        app.update()
        app.update()
        self.assertLess(cv.yview()[1], 1.0)  # 小窗口：内容超出 → 可滚动
        cv.yview_moveto(0.0)
        app.update()
        before = cv.yview()[0]
        app.plan_head.event_generate("<MouseWheel>", delta=-120)
        app.update()
        self.assertGreater(cv.yview()[0], before)  # 悬停在子控件上滚轮也生效

    def test_pages_built_lazily(self):
        app = self.app
        self.assertEqual(app._pages_built, {"target"})   # 启动时只建首屏
        app._show_page("account")
        app.update()
        self.assertEqual(app._pages_built, {"target", "account"})
        acc_user = app.user_var.get()
        app._show_page("log")
        app.update()
        self.assertIn("log", app._pages_built)
        self.assertIsNotNone(app.log_text)

    def test_copy_text_masks_username(self):
        app = self.app
        app.cfg.setdefault("account", {})["username"] = "20230101001"
        out = app._sanitized_log_text("2026-12-31 [INFO] 登录成功：20230101001（accNo=900101）")
        self.assertNotIn("20230101001", out)
        self.assertIn("202******01", out)


if __name__ == "__main__":
    unittest.main()
