"""测试公共工具：把配置/凭证/日志路径隔离到临时目录，避免碰真实的 config.json / cred.dat。"""
from __future__ import annotations

import tempfile
from pathlib import Path

import rush


class IsolatedData:
    """上下文管理器：rush 的读写路径全部重定向到临时目录，退出时恢复并清理。"""

    _FIELDS = ("CONFIG_PATH", "LAST_PATH", "CRED_PATH", "LOG_DIR", "QUIET")

    def __enter__(self) -> Path:
        self._td = tempfile.TemporaryDirectory(prefix="qizuo_test_")
        td = Path(self._td.name)
        self._saved = {k: getattr(rush, k) for k in self._FIELDS}
        rush.CONFIG_PATH = td / "config.json"
        rush.LAST_PATH = td / "last_result.json"
        rush.CRED_PATH = td / "cred.dat"
        rush.LOG_DIR = td / "logs"
        rush.QUIET = True
        return td

    def __exit__(self, *exc) -> bool:
        for k, v in self._saved.items():
            setattr(rush, k, v)
        self._td.cleanup()
        return False
