"""翻译后端模块。

提供日译中的统一抽象接口与多种实现：
- LocalTranslator: 本地 transformers 模型（离线）
- APITranslator:   OpenAI 兼容 API（在线）

通过 config 的 translation.backend 字段切换后端。
新增后端只需继承 Translator 并在 stage4 工厂函数注册。
"""

from translators.base import Translator
from translators.local_translator import LocalTranslator
from translators.api_translator import APITranslator

__all__ = ["Translator", "LocalTranslator", "APITranslator"]
