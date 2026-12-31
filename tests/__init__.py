"""栖座 QiZuo 回归测试包（纯标准库 unittest，零额外依赖）。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
