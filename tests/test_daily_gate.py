"""按日保存闸门单测（由开发期探针脚本移植）。"""
import copy
import unittest
from datetime import datetime
from unittest import mock

import rush
from tests.helpers import IsolatedData


def make_cfg(saved_on="", saved_at="", skips=None, slots=True):
    c = copy.deepcopy(rush.DEFAULTS)
    c["account"]["username"] = "test"
    c["target"]["savedOn"] = saved_on
    c["target"]["savedAt"] = saved_at
    if skips is not None:
        c["target"]["skipDates"] = skips
    c["target"]["timeSlots"] = [{"start": "08:00", "end": "21:30"}] if slots else []
    return c


class _FakeDatetime(datetime):
    fixed = datetime(2026, 12, 30, 12, 0, 0)

    @classmethod
    def now(cls, tz=None):
        return cls.fixed


NOW = datetime(2026, 12, 30, 12, 0, 0)
TODAY = "2026-12-30"


class DailyGateTest(unittest.TestCase):
    def setUp(self):
        self._data = IsolatedData()
        self.td = self._data.__enter__()
        self._dt_patch = mock.patch.object(rush, "datetime", _FakeDatetime)
        self._dt_patch.start()

    def tearDown(self):
        self._dt_patch.stop()
        self._data.__exit__(None, None, None)

    # ---------- 判定函数 ----------
    def test_today_saved_at(self):
        self.assertIsNone(rush.today_saved_at(make_cfg(), NOW))
        self.assertIsNone(rush.today_saved_at(make_cfg("2026-12-29", "2026-12-29 10:00:00"), NOW))
        self.assertIsNone(rush.today_saved_at(make_cfg("2026-12-31", "2026-12-31 10:00:00"), NOW))
        saved = rush.today_saved_at(make_cfg(TODAY, TODAY + " 12:00:00"), NOW)
        self.assertEqual(saved, datetime(2026, 12, 30, 12, 0, 0))

    def test_armed_today(self):
        self.assertTrue(rush.armed_today(make_cfg(TODAY, TODAY + " 17:55:59"), NOW))
        self.assertTrue(rush.armed_today(make_cfg(TODAY, TODAY + " 17:56:00"), NOW))
        self.assertFalse(rush.armed_today(make_cfg(TODAY, TODAY + " 17:56:01"), NOW))
        self.assertFalse(rush.armed_today(make_cfg(TODAY, TODAY + " 19:00:00"), NOW))
        self.assertTrue(rush.armed_today(make_cfg(TODAY, ""), NOW))
        self.assertTrue(rush.armed_today(make_cfg(" 2026-12-30 ", "2026-12-30 09:00:00"), NOW))

    def test_mark_target_saved(self):
        c = make_cfg()
        rush.mark_target_saved(c, NOW)
        self.assertEqual(c["target"]["savedOn"], TODAY)
        self.assertEqual(c["target"]["savedAt"], "2026-12-30 12:00:00")
        self.assertTrue(rush.armed_today(c, NOW))

    # ---------- do_wait 跳过路径 ----------
    def run_wait(self, cfg):
        (rush.CONFIG_PATH).write_text(
            __import__("json").dumps(cfg, ensure_ascii=False), encoding="utf-8"
        )
        if rush.LAST_PATH.exists():
            rush.LAST_PATH.unlink()

        def sentinel(*a, **k):
            raise RuntimeError("SHOULD_NOT_REACH")

        with mock.patch.object(rush, "_sleep_until_local", sentinel), \
                mock.patch.object(rush, "do_login", sentinel):
            try:
                res = rush.do_wait(cfg, quiet=True)
            except RuntimeError as e:
                res = {"ok": False, "reached": str(e)}
        return res, rush.read_last()

    def test_wait_unsaved_skips(self):
        res, last = self.run_wait(make_cfg())
        self.assertTrue(res.get("skipped"))
        self.assertEqual(res.get("reason"), "unsaved")
        self.assertIsNone(res.get("reached"))
        self.assertEqual(last.get("status"), "skipped")
        self.assertEqual(last.get("reason"), "unsaved")

    def test_wait_yesterday_saved_skips(self):
        res, _ = self.run_wait(make_cfg("2026-12-29", "2026-12-29 10:00:00"))
        self.assertEqual((res.get("skipped"), res.get("reason")), (True, "unsaved"))

    def test_wait_saved_after_deadline_skips(self):
        res, _ = self.run_wait(make_cfg(TODAY, TODAY + " 17:57:00"))
        self.assertEqual((res.get("skipped"), res.get("reason")), (True, "late"))
        self.assertIsNone(res.get("reached"))

    def test_wait_skip_dates(self):
        res, _ = self.run_wait(make_cfg(TODAY, TODAY + " 12:00:00", skips=["2026-12-31"]))
        self.assertEqual((res.get("skipped"), res.get("message")),
                         (True, "2026-12-31 已设为不需要预约，跳过"))

    def test_wait_no_slots(self):
        res, _ = self.run_wait(make_cfg(TODAY, TODAY + " 12:00:00", slots=False))
        self.assertEqual((res.get("skipped"), res.get("message")),
                         (True, "没有设置预约时段，任务不执行"))

    def test_wait_armed_passes_gate(self):
        res, _ = self.run_wait(make_cfg(TODAY, TODAY + " 12:00:00"))
        self.assertEqual(res.get("reached"), "SHOULD_NOT_REACH")


if __name__ == "__main__":
    unittest.main()
