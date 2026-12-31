"""预约提交重试单测：早到「未开放」会等到整点（最多约 3 秒），会话失效最多重登 3 次。"""
import copy
import time
import unittest
from datetime import datetime

import rush
from tests.helpers import IsolatedData


def _just_before_open():
    """把服务器时间固定在今天 18:00 开放前 0.5 秒，避免依赖测试运行时刻。"""
    open_ts = datetime.now().replace(hour=18, minute=0, second=0, microsecond=0).timestamp()
    return open_ts - 0.5


class FakeClient:
    _fast = None
    offset = 0.0

    def __init__(self, fail_times=0, always_fail=False, fail_msg="未到预约开放时间", fixed_now=None):
        self.calls = 0
        self.fail_times = fail_times
        self.always_fail = always_fail
        self.fail_msg = fail_msg
        self.fixed_now = fixed_now

    def now(self):
        return time.time() if self.fixed_now is None else self.fixed_now

    def book(self, *args, **kwargs):
        self.calls += 1
        if self.always_fail or self.calls <= self.fail_times:
            return {"code": 400, "message": self.fail_msg}
        return {"code": 0, "message": "预约成功"}


def make_chain():
    return [{
        "name": "4F-A113",
        "devId": 101,
        "slots": [{"start": "09:20", "end": "17:00", "free": True}],
    }]


class BookRetryTest(unittest.TestCase):
    def setUp(self):
        self._data = IsolatedData()
        self._data.__enter__()
        self.cfg = copy.deepcopy(rush.DEFAULTS)
        self.cfg["target"]["timeSlots"] = [{"start": "09:20", "end": "17:00"}]

    def tearDown(self):
        self._data.__exit__(None, None, None)

    def test_early_retry_eventually_succeeds(self):
        c = FakeClient(fail_times=2, fixed_now=_just_before_open())
        t0 = time.time()
        res = rush.book_chain(c, self.cfg, "2026-12-31", make_chain(), quiet=True)
        dt = time.time() - t0
        self.assertTrue(res["ok"])
        self.assertEqual(c.calls, 3)
        self.assertGreaterEqual(dt, 0.2)
        self.assertLess(dt, 3.6)

    def test_persistent_not_open_stops_around_3s(self):
        c = FakeClient(always_fail=True, fixed_now=_just_before_open())
        t0 = time.time()
        res = rush.book_chain(c, self.cfg, "2026-12-31", make_chain(), quiet=True)
        dt = time.time() - t0
        self.assertFalse(res["ok"])
        self.assertGreaterEqual(c.calls, 2)
        self.assertGreaterEqual(dt, 2.5)
        self.assertLess(dt, 3.8)

    def test_other_failure_does_not_retry(self):
        c = FakeClient(always_fail=True, fail_msg="座位已被占用")
        res = rush.book_chain(c, self.cfg, "2026-12-31", make_chain(), quiet=True)
        self.assertFalse(res["ok"])
        self.assertEqual(c.calls, 1)


if __name__ == "__main__":
    unittest.main()
