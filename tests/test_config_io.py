"""配置读写单测：原子写、并发安全、损坏回退与告警。"""
import json
import threading
import unittest

import rush
from tests.helpers import IsolatedData


class ConfigIOTest(unittest.TestCase):
    def setUp(self):
        self._data = IsolatedData()
        self.td = self._data.__enter__()

    def tearDown(self):
        self._data.__exit__(None, None, None)

    def test_save_creates_backup_and_roundtrips(self):
        cfg = rush.load_config()
        cfg["target"]["seatNames"] = ["4F-A101"]
        rush.save_config(cfg)
        self.assertTrue(rush.CONFIG_PATH.exists())
        self.assertEqual(rush.load_config()["target"]["seatNames"], ["4F-A101"])
        # 第二次保存时会把上一版留成 .bak
        cfg["target"]["seatNames"] = ["4F-A102"]
        rush.save_config(cfg)
        self.assertTrue((self.td / "config.json.bak").exists())
        self.assertEqual(rush.load_config()["target"]["seatNames"], ["4F-A102"])
        tmp_left = [p.name for p in self.td.glob(".*.tmp")]
        self.assertEqual(tmp_left, [])

    def test_save_last_is_atomic(self):
        rush.save_last({"type": "check", "status": "ok"})
        data = rush.read_last()
        self.assertEqual(data["status"], "ok")
        self.assertIn("time", data)
        self.assertEqual([p.name for p in self.td.glob(".*.tmp")], [])

    def test_concurrent_read_write_no_error(self):
        errors = []
        stop = threading.Event()

        def writer(i):
            for n in range(25):
                cfg = rush.load_config()
                cfg["target"]["seatNames"] = ["seat-%d-%d" % (i, n)]
                try:
                    rush.save_config(cfg)
                except Exception as e:  # pragma: no cover
                    errors.append(("write", e))

        def reader():
            while not stop.is_set():
                try:
                    rush.load_config()
                except Exception as e:  # pragma: no cover
                    errors.append(("read", e))

        rt = threading.Thread(target=reader, daemon=True)
        rt.start()
        threads = [threading.Thread(target=writer, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        stop.set()
        rt.join(timeout=2)
        self.assertEqual(errors, [])
        self.assertEqual([p.name for p in self.td.glob(".*.tmp")], [])

    def test_corrupt_config_falls_back_with_warning(self):
        rush.CONFIG_PATH.write_text('{"target": {"seatNames": [', encoding="utf-8")
        cfg = rush.load_config()
        self.assertEqual(cfg, rush.DEFAULTS)
        self.assertTrue((self.td / "config.json.bad").exists())
        logs = "".join(p.read_text(encoding="utf-8") for p in (self.td / "logs").glob("*.log"))
        self.assertIn("WARN", logs)
        self.assertIn("配置文件读取失败", logs)

    def test_password_roundtrip(self):
        rush.save_password("S3cret!Pass")
        self.assertTrue(rush.has_password())
        self.assertEqual(rush.load_password(), "S3cret!Pass")
        self.assertEqual([p.name for p in self.td.glob(".*.tmp")], [])


if __name__ == "__main__":
    unittest.main()
