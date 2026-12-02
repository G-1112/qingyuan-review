"""测试全局夹具：确保测试运行在离线/无 Key 模式。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# 在导入 api.* 之前剥离真实 Key，保证测试不消耗词元、不依赖网络
os.environ.pop("LLM_API_KEY", None)
os.environ["LLM_DAILY_BUDGET"] = "0"
os.environ.pop("REVIEW_ACCESS_CODE", None)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
