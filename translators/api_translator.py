"""API 翻译后端。

调用 OpenAI 兼容的 Chat Completions API 进行日译中翻译。
支持 OpenAI 官方、DeepL 兼容服务、本地部署的 LLM（如 vLLM、Ollama）等。

API Key 从环境变量读取，避免硬编码。
"""

from __future__ import annotations

import os
import time
from typing import Iterable

from translators.base import Translator


# 翻译系统提示词，引导模型进行日译中
SYSTEM_PROMPT = (
    "你是一个专业的日译中翻译器。"
    "请将用户提供的日语文文翻译为简体中文。"
    "只输出译文，不要添加解释、注释或原文。"
    "保持译文的自然流畅，符合中文表达习惯。"
)


class APITranslator(Translator):
    """基于 OpenAI 兼容 API 的日译中翻译器。

    Attributes:
        client:     openai.OpenAI 客户端实例。
        model:      模型名称。
        temperature: 生成温度。
        max_tokens:  单次最大 token 数。
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key_env: str = "OPENAI_API_KEY",
        temperature: float = 0.3,
        max_tokens: int = 1000,
        max_retries: int = 3,
    ):
        from openai import OpenAI

        api_key = os.environ.get(api_key_env)
        if not api_key:
            raise RuntimeError(
                f"未在环境变量 {api_key_env} 中找到 API Key，"
                f"请先设置: export {api_key_env}='sk-...'"
            )

        self.client = OpenAI(base_url=base_url, api_key=api_key)
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.max_retries = max_retries

    def translate(self, text: str) -> str:
        """单条翻译，带重试机制。

        Args:
            text: 日语文本。

        Returns:
            中文译文。
        """
        if not text.strip():
            return ""

        last_err = None
        for attempt in range(self.max_retries):
            try:
                resp = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": text},
                    ],
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                )
                return resp.choices[0].message.content.strip()
            except Exception as e:
                last_err = e
                wait = 2 ** attempt
                # 这里用 logger 需要导入，简化为 print 到 stderr
                import sys
                print(
                    f"[APITranslator] 第 {attempt+1}/{self.max_retries} 次重试 "
                    f"({type(e).__name__}: {e})，{wait}s 后重试",
                    file=sys.stderr,
                )
                time.sleep(wait)

        raise RuntimeError(f"API 翻译失败（重试 {self.max_retries} 次）: {last_err}")

    def translate_batch(self, texts: Iterable[str]) -> list[str]:
        """批量翻译。

        当前实现为逐条调用。如需并发可改用 asyncio 或线程池，
        注意 API 速率限制。
        """
        return [self.translate(t) for t in texts]
