"""翻译器抽象基类。

定义统一的翻译接口，所有翻译后端需继承并实现 translate()。
"""

from __future__ import annotations

import abc
from typing import Iterable


class Translator(abc.ABC):
    """日译中翻译器抽象基类。

    子类必须实现 translate() 方法。批量翻译默认逐条调用 translate()，
    子类可重写 translate_batch() 以利用批处理加速。
    """

    @abc.abstractmethod
    def translate(self, text: str) -> str:
        """将单条日语文本翻译为中文。

        Args:
            text: 日语文本。

        Returns:
            中文译文。
        """
        raise NotImplementedError

    def translate_batch(self, texts: Iterable[str]) -> list[str]:
        """批量翻译。

        默认实现为逐条调用 translate()。子类可重写以利用批处理。

        Args:
            texts: 日语文本列表。

        Returns:
            中文译文列表（与输入等长、同序）。
        """
        return [self.translate(t) for t in texts]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """资源清理钩子，子类可重写以释放模型/连接。"""
        pass
