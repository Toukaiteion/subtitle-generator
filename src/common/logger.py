"""统一日志模块。

为各阶段脚本提供带阶段标识的结构化日志输出。
所有日志同时输出到 stderr，便于 shell 编排器捕获。
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

# 全局标记，避免重复配置
_configured = False


def setup_logger(stage: str = "main", verbose: bool = True) -> logging.Logger:
    """初始化并返回带阶段标识的 logger。

    Args:
        stage: 阶段标识（如 'stage1'、'stage2'），用于日志前缀。
        verbose: 是否输出 DEBUG 级别日志。

    Returns:
        配置好的 logging.Logger 实例。
    """
    global _configured
    logger = logging.getLogger(f"subtitle_generator.{stage}")

    if _configured:
        return logger

    logger.setLevel(logging.DEBUG if verbose else logging.INFO)

    # 控制台输出（stderr，不干扰 stdout 数据流）
    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(logging.DEBUG if verbose else logging.INFO)
    formatter = logging.Formatter(
        fmt="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)

    logger.propagate = False
    _configured = True
    return logger
