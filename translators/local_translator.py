"""本地翻译后端。

使用 HuggingFace Transformers 加载本地日译中翻译模型，
默认使用 Helsinki-NLP/opus-mt-ja-zh（轻量、离线可运行）。

如需更高质量，可在 config 中替换为更大的模型 ID。
"""

from __future__ import annotations

from typing import Iterable

from translators.base import Translator


class LocalTranslator(Translator):
    """基于本地 transformers 模型的日译中翻译器。

    Attributes:
        model_id: 模型 ID（HuggingFace/ModelScope 通用）。
        device: 推理设备。
        pipe:    transformers translation pipeline。
    """

    def __init__(self, model_id: str, device: str = "auto"):
        from transformers import pipeline, AutoTokenizer, AutoModelForSeq2SeqLM
        from src.common.config import get_device

        self.model_id = model_id
        self.device = get_device(device)

        # 日译中：源语言 ja，目标语言 zh
        # Helsinki-NLP opus-mt 模型的 tokenizer 用语言代码区分源/目标
        # 对于 opus-mt-ja-zh，tokenizer 需要 src_lang=ja, tgt_lang=zh
        tokenizer = AutoTokenizer.from_pretrained(model_id)
        model = AutoModelForSeq2SeqLM.from_pretrained(model_id)
        model.to(self.device)

        self._tokenizer = tokenizer
        self._model = model
        # translation pipeline 的 src_lang/tgt_lang 在调用时指定
        self.pipe = pipeline(
            "translation",
            model=model,
            tokenizer=tokenizer,
            device=0 if self.device.startswith("cuda") else -1,
        )

    def translate(self, text: str) -> str:
        """单条翻译。

        Args:
            text: 日语文本。

        Returns:
            中文译文。
        """
        if not text.strip():
            return ""
        # opus-mt-ja-zh 模型直接翻译为中文，无需指定 tgt_lang
        result = self.pipe(text, max_length=512)
        return result[0]["translation_text"].strip()

    def translate_batch(self, texts: Iterable[str]) -> list[str]:
        """批量翻译，利用 pipeline 的批处理能力。"""
        texts = list(texts)
        if not texts:
            return []
        # 过滤空文本，保留索引映射
        non_empty_idx = [i for i, t in enumerate(texts) if t.strip()]
        non_empty_texts = [texts[i] for i in non_empty_idx]
        if not non_empty_texts:
            return [""] * len(texts)

        results = self.pipe(non_empty_texts, max_length=512, batch_size=8)
        translated = [r["translation_text"].strip() for r in results]

        # 回填
        output = [""] * len(texts)
        for idx, trans in zip(non_empty_idx, translated):
            output[idx] = trans
        return output
