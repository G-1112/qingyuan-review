"""OpenAI 兼容协议异步 LLM 客户端（DeepSeek 等任选）。

- 信号量并发限制；指数退避重试；
- 模块级日配额计数（公网挂真实 Key 的成本刹车）；
- 无 Key / PUBLIC_DEPLOY 时上层直接走离线路径，不会实例化本客户端。
"""

from __future__ import annotations

import asyncio
import itertools
import threading
from contextlib import contextmanager
from contextvars import ContextVar

from openai import AsyncOpenAI

from api.config import get_settings

# 请求级调用计数：list 对象被父任务与子任务共享，避免 asyncio 子任务
# 修改 ContextVar 后父任务读不到的问题。
_CALLS: ContextVar[list[int] | None] = ContextVar("qingyuan_llm_calls", default=None)


class LLMBudgetExceeded(Exception):
    """日配额耗尽。"""


class _EmptyContentError(Exception):
    """供应商偶发空回复（如 GLM 思考模式吞答案），可重试。"""


class LLMClient:
    def __init__(self) -> None:
        s = get_settings()
        self._client = AsyncOpenAI(
            api_key=s.llm_api_key,
            base_url=s.llm_base_url,
            timeout=s.llm_timeout_seconds,
            max_retries=s.llm_max_retries,
        )
        self._model = s.llm_model
        self._temperature = s.llm_temperature
        self._max_tokens = s.llm_max_tokens
        self._extra_body = s.llm_extra_body_dict
        self._max_retries = max(0, s.llm_max_retries)
        self._sem = asyncio.Semaphore(max(1, s.llm_concurrency))
        self.calls_made = 0

    @contextmanager
    def request_scope(self):
        """请求级调用计数；并发请求互不串数。"""
        counter: list[int] = [0]
        token = _CALLS.set(counter)
        try:
            yield counter
        finally:
            _CALLS.reset(token)

    # ---- 日配额（进程级） ----
    _daily_lock = threading.Lock()
    _daily_counter: dict[str, int] = {}

    @classmethod
    def _check_budget(cls) -> None:
        s = get_settings()
        if s.llm_daily_budget <= 0:
            return
        with cls._daily_lock:
            used = cls._daily_counter.get("global", 0)
            if used >= s.llm_daily_budget:
                raise LLMBudgetExceeded(
                    f"LLM 日配额已用尽（{s.llm_daily_budget} 次/天）"
                )

    @classmethod
    def _record_call(cls) -> None:
        s = get_settings()
        if s.llm_daily_budget <= 0:
            return
        with cls._daily_lock:
            cls._daily_counter["global"] = cls._daily_counter.get("global", 0) + 1

    @classmethod
    def reset_budget(cls) -> None:
        with cls._daily_lock:
            cls._daily_counter.clear()

    @classmethod
    def budget_metrics(cls) -> dict:
        """给 /api/meta 与前端展示的配额快照；limit=0 表示不限。"""
        limit = max(0, get_settings().llm_daily_budget)
        with cls._daily_lock:
            used = cls._daily_counter.get("global", 0)
        return {
            "limit": limit,
            "used": used,
            "remaining": max(0, limit - used) if limit else None,
            "unlimited": limit == 0,
        }

    # ---- 调用 ----

    async def chat(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        force_json: bool = False,
    ) -> object:
        """一次补全调用。返回 message 对象（含 content / tool_calls）。"""
        self._check_budget()
        async with self._sem:
            kwargs: dict = {
                "model": self._model,
                "messages": messages,
                "temperature": self._temperature,
            }
            if self._max_tokens > 0:
                kwargs["max_tokens"] = self._max_tokens
            if tools:
                kwargs["tools"] = tools
            if force_json:
                kwargs["response_format"] = {"type": "json_object"}
            if self._extra_body:
                kwargs["extra_body"] = self._extra_body
            # 重试分工：瞬时网络错误 / 429 / 5xx 由 SDK 内部 max_retries 处理；
            # 4xx（鉴权、参数错误等不可重试错误）由 SDK 直接抛出，外层绝不重试。
            # 外层循环只负责一种可重试故障：供应商返回 200 但内容为空（GLM 思考模式等）。
            for attempt in itertools.count():
                resp = await self._client.chat.completions.create(**kwargs)
                self.calls_made += 1
                scope = _CALLS.get()
                if scope is not None:
                    scope[0] += 1
                self._record_call()
                msg = resp.choices[0].message
                if (getattr(msg, "content", None) or "").strip() or getattr(
                    msg, "tool_calls", None
                ):
                    return msg
                # 空回复且无工具调用：视为供应商偶发故障，有限重试后抛错
                if attempt >= self._max_retries:
                    raise _EmptyContentError("empty content response")
                await asyncio.sleep(min(2**attempt * 0.5, 4.0))

    async def chat_json(self, messages: list[dict]) -> dict:
        """要求 JSON 输出的对话，带健壮解析（截取首个 { 到末个 }）。"""
        msg = await self.chat(messages, force_json=True)
        content = (getattr(msg, "content", None) or "").strip()
        return extract_json(content)


def extract_json(content: str) -> dict:
    """从模型输出中稳健提取 JSON 对象。"""
    content = content.strip()
    if content.startswith("```"):
        content = content.strip("`")
        if content.startswith("json"):
            content = content[4:]
        content = content.strip()
    lo = content.find("{")
    hi = content.rfind("}")
    if lo != -1 and hi > lo:
        content = content[lo : hi + 1]
    import json

    return json.loads(content)
