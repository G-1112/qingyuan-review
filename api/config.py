"""清源审校 · 全局配置。

所有可调参数集中于此，便于复现与评审核对。
优先从环境变量读取（.env 由下方轻量加载器注入），未设置时回退安全默认值。
"""

from __future__ import annotations

import json
import os
import secrets
from functools import lru_cache
from pathlib import Path

# 项目根目录（api/ 的上一级）
ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
LEXICON_DIR = DATA_DIR / "lexicon"
CORPUS_DIR = DATA_DIR / "corpus"


def _load_env_file(path: Path) -> None:
    """把 .env 中的 KEY=VALUE 注入环境变量（不覆盖已存在的变量）。

    只解析 KEY=VALUE（跳过注释/空行/无等号行），不引入 python-dotenv，
    保持依赖极简。环境变量优先于 .env，便于部署平台直接注入覆盖。
    """
    if not path.is_file():
        return
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key:
            continue
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_env_file(ROOT_DIR / ".env")


def _flag(name: str, default: str = "") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


# 未显式配置会话密钥时，用进程级随机值而不是硬编码常量。
# 生产环境必须设置 REVIEW_SESSION_SECRET / REVIEW_ACCESS_CODE；此回退只保证本地开发
# 不出现"人人可伪造令牌"的固定密钥。同一进程内保持稳定，重启后旧令牌自然失效。
_FALLBACK_SESSION_SECRET = secrets.token_hex(32)


class Settings:
    """运行时设置。"""

    # ---- LLM ----
    _llm_api_key: str = os.getenv("LLM_API_KEY", "").strip()
    llm_base_url: str = os.getenv("LLM_BASE_URL", "https://api.deepseek.com").strip()
    llm_model: str = os.getenv("LLM_MODEL", "deepseek-chat").strip()
    llm_extra_body: str = os.getenv("LLM_EXTRA_BODY", "").strip()
    llm_temperature: float = float(os.getenv("LLM_TEMPERATURE", "0"))
    llm_max_retries: int = int(os.getenv("LLM_MAX_RETRIES", "2"))
    llm_timeout_seconds: float = float(os.getenv("LLM_TIMEOUT_SECONDS", "60"))
    llm_concurrency: int = int(os.getenv("LLM_CONCURRENCY", "4"))
    # 单次输出上限：成本刹车的一部分（0 = 不显式限制）
    llm_max_tokens: int = int(os.getenv("LLM_MAX_TOKENS", "1200"))

    # 公网部署保险丝：置 1 后强制离线，Key 连读都不允许，杜绝误用烧额度。
    public_deploy: bool = _flag("PUBLIC_DEPLOY")

    # 生产模式校验：无访问码 / 无成本上限时拒绝启动，避免 fail-open。
    require_secure: bool = _flag("REQUIRE_SECURE")

    # 报告静态加密密钥；为空时退回访问口令派生（本地无口令则明文，仅限开发）。
    report_secret: str = os.getenv("REPORT_SECRET", "").strip()

    # 存储后端：json（默认，内存+磁盘 JSON 双写）/ sqlite（WAL，多实例部署兜底）。
    store_backend: str = os.getenv("STORE_BACKEND", "json").strip().lower()

    # LLM 日配额（成本刹车）。0 = 不限（本地开发）。
    llm_daily_budget: int = int(os.getenv("LLM_DAILY_BUDGET", "0"))

    # ---- 服务 ----
    host: str = os.getenv("HOST", "127.0.0.1")
    port: int = int(os.getenv("PORT", "8000"))
    upload_dir: Path = Path(os.getenv("UPLOAD_DIR", str(DATA_DIR / "uploads")))
    max_upload_bytes: int = int(os.getenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))

    # ---- 评审访问门禁 ----
    # 留空（默认）= 不启用门禁，本地开发行为不变。
    # 设置后 /api/* 业务端点需带 X-Review-Code / X-Review-Session 头或 ?code= 参数。
    review_access_code: str = os.getenv("REVIEW_ACCESS_CODE", "").strip()
    review_username: str = os.getenv("REVIEW_USERNAME", "reviewer").strip()
    review_session_ttl: int = int(os.getenv("REVIEW_SESSION_TTL", "7200"))
    # 多用户：{"alice":{"code":"...","role":"reviewer"}, "admin":{...}}
    review_users_json: str = os.getenv("REVIEW_USERS", "").strip()
    review_session_secret: str = os.getenv("REVIEW_SESSION_SECRET", "").strip()

    # ---- 业务参数 ----
    max_paragraphs: int = int(os.getenv("MAX_PARAGRAPHS", "100"))  # 单篇送审段落数上限
    max_para_chars: int = 1500        # 单段送审字符上限（截断，控制词元成本）
    # 单篇送审总字符预算（规则+LLM 逐段）：替代原先单纯按段数截断，
    # 真实长稿按预算截断并显式上报 coverage；0 = 不限
    max_review_chars: int = int(os.getenv("MAX_REVIEW_CHARS", "30000"))
    max_total_chars: int = 4500       # 一致性核查单窗口字符预算（滑窗覆盖全文，不再整篇截断）
    rag_top_k: int = 3                # 每段检索语料条目数
    verify_agent_max_tools: int = 6   # 复审 Agent 工具调用轮次上限
    verify_agent_max_items: int = 8   # 单次复审送核发现数上限

    @property
    def review_users(self) -> dict[str, dict]:
        """多用户配置；未配置时退回单用户 REVIEW_USERNAME/REVIEW_ACCESS_CODE。"""
        if self.review_users_json:
            try:
                data = json.loads(self.review_users_json)
                if isinstance(data, dict):
                    out = {}
                    for name, value in data.items():
                        if isinstance(value, str):
                            out[str(name)] = {"code": value, "role": "reviewer"}
                        elif isinstance(value, dict) and value.get("code"):
                            out[str(name)] = {
                                "code": str(value["code"]),
                                "role": str(value.get("role", "reviewer")),
                            }
                    if out:
                        return out
            except json.JSONDecodeError:
                pass
        if self.review_access_code:
            return {
                self.review_username: {
                    "code": self.review_access_code,
                    "role": "admin",
                }
            }
        return {}

    @property
    def gate_enabled(self) -> bool:
        return bool(self.review_users)

    @property
    def session_secret(self) -> str:
        return self.review_session_secret or self.review_access_code or _FALLBACK_SESSION_SECRET

    def validate_runtime(self) -> None:
        """生产模式 fail-closed：缺门禁或缺成本上限直接拒绝启动。"""
        if not self.require_secure:
            return
        if not self.review_access_code:
            raise RuntimeError("REQUIRE_SECURE=1 但未设置 REVIEW_ACCESS_CODE，拒绝启动")
        if self.llm_enabled and self.llm_daily_budget <= 0:
            raise RuntimeError("REQUIRE_SECURE=1 但 LLM_DAILY_BUDGET<=0，拒绝启动")

    @property
    def llm_api_key(self) -> str:
        """公网部署下始终返回空串：Key 连读都不允许。"""
        if self.public_deploy:
            return ""
        return self._llm_api_key

    @llm_api_key.setter
    def llm_api_key(self, value: str) -> None:
        self._llm_api_key = (value or "").strip()

    @property
    def llm_enabled(self) -> bool:
        """是否启用真实 LLM（有 key 才启用，否则仅规则引擎离线可用）。"""
        if self.public_deploy:
            return False
        return bool(self.llm_api_key)

    @property
    def llm_extra_body_dict(self) -> dict:
        """供应商私有参数（JSON 文本），如 GLM 关闭思考：{"thinking":{"type":"disabled"}}。"""
        if not self.llm_extra_body:
            return {}
        try:
            import json

            parsed = json.loads(self.llm_extra_body)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}

    @property
    def upload_dir_abs(self) -> Path:
        p = Path(self.upload_dir)
        if not p.is_absolute():
            p = ROOT_DIR / p
        p.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
