"""第一轮 Bug 修复回归测试：调序刷新 / 时段草稿 / 倒计时口径 / salt 解析 / 任务路径 / QUIET。"""
import threading
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

import libic
import rush

try:
    import gui
except Exception:  # 无图形库环境跳过 gui 相关用例
    gui = None


class SaltParseTest(unittest.TestCase):
    def test_attribute_order_and_quotes(self):
        html = """<input value="SALT1" type="hidden" id="pwdEncryptSalt">
                  <input name='execution' value='EXEC1' id='execution'>"""
        self.assertEqual(libic.Client._input_value(html, "pwdEncryptSalt"), "SALT1")
        self.assertEqual(libic.Client._input_value(html, "execution"), "EXEC1")
        self.assertIsNone(libic.Client._input_value(html, "missing"))


class QuietThreadLocalTest(unittest.TestCase):
    def test_quiet_is_per_thread(self):
        rush._set_quiet(True)
        seen = []
        t = threading.Thread(target=lambda: seen.append(rush._is_quiet()))
        t.start(); t.join()
        self.assertEqual(seen, [rush.QUIET])  # 新线程不受主线程 quiet 影响
        self.assertTrue(rush._is_quiet())
        rush._set_quiet(False)


class TaskStatusTest(unittest.TestCase):
    def test_stale_when_path_differs(self):
        with mock.patch.object(rush, "_task_action_fast", return_value=None), \
             mock.patch.object(rush, "_task_action", return_value=(r"D:\old\QiZuo.exe", "--wait")), \
             mock.patch.object(rush, "_task_command", return_value=(r"E:\new\QiZuo.exe", "--wait")):
            self.assertEqual(rush.task_status(), "stale")
            self.assertFalse(rush.task_installed())

    def test_ok_and_missing(self):
        with mock.patch.object(rush, "_task_action_fast", return_value=None), \
             mock.patch.object(rush, "_task_action", return_value=(r"E:\new\QiZuo.exe", "--wait")), \
             mock.patch.object(rush, "_task_command", return_value=(r"e:\NEW\qizuo.exe", "--wait")), \
             mock.patch.object(rush.sys, "frozen", True, create=True):
            self.assertEqual(rush.task_status(), "ok")
        with mock.patch.object(rush, "_task_action_fast", return_value=None), \
             mock.patch.object(rush, "_task_action", return_value=None):
            self.assertEqual(rush.task_status(), "missing")

    def test_fast_path_reads_task_xml(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            xp = Path(td) / "Task.xml"
            xml = ('<?xml version="1.0" encoding="UTF-16"?>\n<Task><Actions Context="Author"><Exec>'
                   '<Command>D:\\Apps\\QiZuo.exe</Command><Arguments>--wait</Arguments>'
                   '</Exec></Actions></Task>')
            xp.write_text(xml, encoding="utf-16")
            self.assertEqual(rush._task_action_fast(str(xp)), ("D:\\Apps\\QiZuo.exe", "--wait"))
            self.assertIsNone(rush._task_action_fast(str(Path(td) / "missing.xml")))

    def test_status_prefers_fast_path_without_subprocess(self):
        with mock.patch.object(rush, "_task_action_fast", return_value=(r"E:\new\QiZuo.exe", "--wait")), \
             mock.patch.object(rush, "_task_command", return_value=(r"e:\NEW\qizuo.exe", "--wait")), \
             mock.patch.object(rush.sys, "frozen", True, create=True), \
             mock.patch.object(rush, "_run", side_effect=AssertionError("不应调用外部命令")):
            self.assertEqual(rush.task_status(), "ok")

    def test_action_decodes_utf8_base64_for_chinese_path(self):
        import base64
        payload = base64.b64encode("D:\\Apps\\QiZuo.exe\n--wait".encode("utf-8")).decode("ascii")
        with mock.patch.object(rush, "_run", return_value=SimpleNamespace(
                returncode=0, stdout=payload + "\r\n", stderr="")):
            self.assertEqual(rush._task_action(),
                             ("D:\\Apps\\QiZuo.exe", "--wait"))


@unittest.skipIf(gui is None, "gui 不可导入")
class GuiFixesTest(unittest.TestCase):
    def test_move_seat_rerenders(self):
        renders = []
        app = SimpleNamespace(seat_names=["A", "B", "C"],
                              _render_chain=lambda: renders.append(list(app.seat_names)))
        gui.QiZuo._move_seat(app, 0, 1)
        self.assertEqual(app.seat_names, ["B", "A", "C"])
        self.assertEqual(renders, [["B", "A", "C"]])  # 调序后必须刷新界面

    def test_countdown_clock_basis(self):
        now = datetime(2026, 12, 30, 17, 50, 0)
        st = {"code": "unsaved", "deadline": now.replace(hour=17, minute=56),
              "book": now.replace(hour=18, minute=0)}
        target, use_server = gui.QiZuo._countdown_target(SimpleNamespace(), st, now)
        self.assertFalse(use_server)  # 17:56 本地闸门
        self.assertEqual(gui.QiZuo._countdown_seconds(target, use_server, now, 7.4), 360)
        st["code"] = "armed"
        target, use_server = gui.QiZuo._countdown_target(SimpleNamespace(), st, now)
        self.assertTrue(use_server)  # 18:00 服务器时刻
        self.assertEqual(gui.QiZuo._countdown_seconds(target, use_server, now, 7.4), 592)

    def test_slot_draft_isolated_until_commit(self):
        app = SimpleNamespace(
            time_slots=[("09:20", "17:00")], _slot_draft=[("09:20", "17:00")],
            time_options=gui.QiZuo._time_options(), slots_list=None,
            _render_slots=lambda: None, _refresh_plan=lambda: None,
        )
        app._slots_editing = lambda: gui.QiZuo._slots_editing(app)
        self.assertTrue(gui.QiZuo.add_slot(app, "18:00", "21:30", quiet=True))
        gui.QiZuo._remove_slot_at(app, 0)
        self.assertEqual(app._slot_draft, [("18:00", "21:30")])
        self.assertEqual(app.time_slots, [("09:20", "17:00")])  # 关闭丢弃时正式列表不变


class TaskInstallFallbackTest(unittest.TestCase):
    """注册/删除任务不能轻信 PowerShell 的退出码，失败要回退并复核。"""

    @staticmethod
    def _res(rc, out="", err=""):
        return SimpleNamespace(returncode=rc, stdout=out, stderr=err)

    def test_powershell_failure_falls_back_to_schtasks(self):
        calls = []

        def fake_run(cmd):
            calls.append(cmd)
            if cmd[0] == "powershell":
                return self._res(1, "", "Access denied")
            return self._res(0, "SUCCESS")

        with mock.patch.object(rush, "_run", side_effect=fake_run), \
             mock.patch.object(rush, "log", lambda *a, **k: None):
            res = rush.install_task()
        self.assertTrue(res["ok"])
        self.assertIn("回退 schtasks", res["message"])
        self.assertEqual(len(calls), 2)

    def test_powershell_false_success_is_rejected(self):
        calls = []

        def fake_run(cmd):
            calls.append(cmd)
            if cmd[0] == "powershell":
                return self._res(0)  # 退出码 0 但任务其实没注册上
            return self._res(1, "", "denied")

        with mock.patch.object(rush, "_run", side_effect=fake_run), \
             mock.patch.object(rush, "task_status", return_value="missing"), \
             mock.patch.object(rush, "log", lambda *a, **k: None):
            res = rush.install_task()
        self.assertFalse(res["ok"])
        self.assertEqual(len(calls), 2)

    def test_remove_task_verifies_missing(self):
        with mock.patch.object(rush, "_run", return_value=self._res(0)), \
             mock.patch.object(rush, "task_status", return_value="ok"), \
             mock.patch.object(rush, "log", lambda *a, **k: None):
            res = rush.remove_task()
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()
