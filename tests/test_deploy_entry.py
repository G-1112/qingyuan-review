"""部署入口契约锁定（对齐契约眼 SITES_START_FAILED 教训）：

平台对 Python 项目执行根目录 `python main.py`，该文件必须：
1. 存在于仓库根目录；
2. 读取 $PORT（默认 3000）；
3. 绑定 0.0.0.0。
缺任何一条都会 SITES_START_FAILED，且沙箱替换会连带分享链接不可用。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_main_entry_exists():
    assert (ROOT / "main.py").is_file()


def test_main_entry_binds_public_host_and_port():
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "0.0.0.0" in src
    assert 'os.getenv("PORT"' in src
    assert "api.main:app" in src


def test_site_build_output_present_for_single_port_hosting():
    """单端口托管要求前端产物在 web/site（部署排除 dist/ 但不排除 site/）。"""
    site = ROOT / "web" / "site"
    assert (site / "index.html").is_file()
    assets = site / "assets"
    assert assets.is_dir() and any(assets.glob("*.js"))


def test_no_env_with_key_in_deploy_dir():
    """部署目录内不得存在含真实 Key 的 .env（Key 只入 .secrets/ 平台环境变量）。

    注意：公网挂 Key 的注入走平台环境变量（环境变量优先于 .env），
    项目目录里的 .env 只允许存在 .env.example 模板。
    """
    assert not (ROOT / ".env").is_file(), "项目目录内出现 .env：部署会被整目录上传，Key 有泄露风险"
    assert (ROOT / ".env.example").is_file()
