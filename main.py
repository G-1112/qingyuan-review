"""公网部署入口（平台契约：以根目录 `python main.py` 启动）。

平台（WorkBuddy）对 Python 项目的启动探测是根目录 main.py：
- 必须读取环境变量 $PORT（平台注入，默认 3000）；
- 必须绑定 0.0.0.0（只听 127.0.0.1 容器外不可达）；
- 单端口同时托管前端构建产物（web/site）与 /api/*。
本地开发不受影响，仍用 `python -m uvicorn api.main:app --port 8000`。
"""

from __future__ import annotations

import os

if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "3000"))
    # proxy_headers=False：不让 uvicorn 用客户端可伪造的 X-Forwarded-For
    # 覆盖 request.client.host，否则基于对端 IP 的限流会被绕过。
    uvicorn.run("api.main:app", host="0.0.0.0", port=port, proxy_headers=False)
