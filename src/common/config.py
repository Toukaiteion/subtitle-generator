"""配置加载与校验模块。

提供统一的 YAML 配置加载入口，负责：
- 读取配置文件
- 路径解析（相对路径转为基于项目根目录的绝对路径）
- 必要字段校验
- 默认值填充

所有阶段脚本通过本模块获取配置，避免散落的配置读取逻辑。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


# 项目根目录：本文件位于 src/common/config.py，向上回溯两级
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_config(config_path: str | Path) -> dict[str, Any]:
    """加载 YAML 配置文件并解析路径。

    Args:
        config_path: 配置文件路径（相对或绝对）。

    Returns:
        解析后的配置字典，其中 paths.workdir / paths.output 已转为绝对路径。

    Raises:
        FileNotFoundError: 配置文件不存在。
        KeyError: 缺失必要字段。
    """
    config_path = Path(config_path).expanduser()
    if not config_path.is_absolute():
        config_path = PROJECT_ROOT / config_path
    if not config_path.exists():
        raise FileNotFoundError(f"配置文件不存在: {config_path}")

    with open(config_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    # 必要顶层字段校验
    required_keys = ["paths", "audio", "segmentation", "whisper", "translation", "subtitle"]
    for key in required_keys:
        if key not in cfg:
            raise KeyError(f"配置缺失必要字段: {key}")

    # 将路径相关字段转为绝对路径（基于项目根目录）
    for path_key in ("workdir", "output"):
        p = cfg["paths"].get(path_key)
        if p:
            p = Path(p)
            if not p.is_absolute():
                p = PROJECT_ROOT / p
            cfg["paths"][path_key] = str(p.resolve())

    return cfg


def get_device(device_cfg: str) -> str:
    """解析设备配置，处理 'auto' 情况。

    Args:
        device_cfg: 配置值，可为 'auto'、'cuda:0'、'cpu' 等。

    Returns:
        实际设备字符串。
    """
    if device_cfg == "auto":
        import torch
        return "cuda:0" if torch.cuda.is_available() else "cpu"
    return device_cfg


def get_torch_dtype(dtype_cfg: str):
    """解析 torch dtype 配置。

    Args:
        dtype_cfg: 'auto'、'float16'、'float32'。

    Returns:
        torch.dtype 实例。
    """
    import torch
    if dtype_cfg == "auto":
        return torch.float16 if torch.cuda.is_available() else torch.float32
    if dtype_cfg == "float16":
        return torch.float16
    if dtype_cfg == "float32":
        return torch.float32
    raise ValueError(f"不支持的 torch_dtype: {dtype_cfg}")
