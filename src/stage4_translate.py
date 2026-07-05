"""Stage 4: 日译中翻译

读取 Stage 3 的转写结果，对每条日语文本翻译为中文。
翻译后端通过 config 选择（local 本地模型 / api OpenAI 兼容 API）。

输入:
    {workdir}/transcription.json   Stage 3 输出
        [{start, end, text}, ...]

输出:
    {workdir}/translation.json
        [{start, end, ja, zh}, ...]

调用示例:
    python src/stage4_translate.py --config config/default.yaml

扩展说明:
    新增翻译后端：
    1. 在 translators/ 下新建文件，继承 Translator
    2. 在本文件的 create_translator() 工厂函数中注册新后端
    3. 在 config 中设置 translation.backend 为新后端名
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# 将项目根目录加入 sys.path 以导入 translators 包
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.common.config import resolve_config
from src.common.logger import setup_logger
from src.common.audio_utils import read_json, write_json
from translators.base import Translator
from translators.local_translator import LocalTranslator
from translators.api_translator import APITranslator

logger = setup_logger("stage4")


def create_translator(translation_cfg: dict) -> Translator:
    """翻译后端工厂函数。

    根据 config 的 translation.backend 字段创建对应的翻译器实例。

    Args:
        translation_cfg: translation 配置段。

    Returns:
        Translator 实例。

    Raises:
        ValueError: 不支持的 backend。
    """
    backend = translation_cfg.get("backend", "local")
    logger.info(f"使用翻译后端: {backend}")

    if backend == "local":
        local_cfg = translation_cfg["local"]
        return LocalTranslator(
            model_id=local_cfg["model_id"],
            device=local_cfg.get("device", "auto"),
        )
    elif backend == "api":
        api_cfg = translation_cfg["api"]
        return APITranslator(
            base_url=api_cfg["base_url"],
            model=api_cfg["model"],
            api_key_env=api_cfg.get("api_key_env", "OPENAI_API_KEY"),
            temperature=api_cfg.get("temperature", 0.3),
            max_tokens=api_cfg.get("max_tokens", 1000),
        )
    else:
        raise ValueError(
            f"不支持的翻译后端: {backend}（可选: local / api）"
        )


def run(cfg: dict) -> list[dict]:
    """阶段核心逻辑：将转写结果的日语文本翻译为中文。

    供 main.py 编排器直接调用，无需 subprocess。

    Args:
        cfg: 已解析的配置字典（paths.workdir 已转为绝对路径）。

    Returns:
        翻译结果列表 [{start, end, ja, zh}, ...]。
    """
    workdir = Path(cfg["paths"]["workdir"])

    transcription = read_json(workdir / "transcription.json")
    logger.info(f"读取 {len(transcription)} 条转写文本")

    # 创建翻译器
    with create_translator(cfg["translation"]) as translator:
        ja_texts = [item["text"] for item in transcription]

        logger.info("开始翻译...")
        zh_texts = translator.translate_batch(ja_texts)
        logger.info("翻译完成")

    # 合并结果
    results = []
    for item, zh in zip(transcription, zh_texts):
        results.append({
            "start": item["start"],
            "end": item["end"],
            "ja": item["text"],
            "zh": zh,
        })

    write_json(results, workdir / "translation.json")
    logger.info(f"翻译结果已写入: {workdir / 'translation.json'}")
    return results


def main():
    """独立运行入口（调试用）。"""
    parser = argparse.ArgumentParser(description="Stage 4: 日译中翻译")
    parser.add_argument("--config", default=None, help="配置文件路径（默认自动查找）")
    args = parser.parse_args()

    cfg = resolve_config(args.config)
    run(cfg)


if __name__ == "__main__":
    main()
