"""配置加载与校验模块。

提供统一的配置加载入口，负责：
- 读取 YAML 配置文件（找不到时回退到内置默认配置）
- 路径解析（相对路径基于**当前工作目录**转为绝对路径，兼容打包运行）
- CLI 参数覆盖配置
- 必要字段校验

设计说明：
- 相对路径基于 cwd 解析而非 PROJECT_ROOT，这样打包成可执行文件后
  从任意目录运行都能正确解析到用户当前目录。
- PROJECT_ROOT 仅用于查找可执行文件旁的配置文件。
- 内置 DEFAULT_CONFIG 镜像 config/default.yaml，确保无配置文件时仍可运行。
"""

from __future__ import annotations

import copy
import logging
import sys
from pathlib import Path
from typing import Any

import yaml


# 项目根目录：本文件位于 src/common/config.py，向上回溯两级
# 开发期指向源码根；打包后可能指向临时解压目录，故仅用于辅助查找配置
PROJECT_ROOT = Path(__file__).resolve().parents[2]


# 内置默认配置 —— 镜像 config/default.yaml
# 当外部配置文件缺失时使用此兜底，保证工具在任意环境都能启动
DEFAULT_CONFIG: dict[str, Any] = {
    "paths": {
        "workdir": "./workdir",
        "output": "./output",
    },
    "audio": {
        "sample_rate": 16000,
        "mono": True,
        "format": "wav",
    },
    "segmentation": {
        "max_segment_length": 28,
        "silence_threshold_db": -40,
        "min_silence_duration": 0.5,
        "min_speech_duration": 0.3,
        "force_split_length": 30,
    },
    "whisper": {
        "model_id": "openai-mirror/whisper-large-v3-turbo",
        "device": "auto",
        "torch_dtype": "auto",
        "language": "japanese",
        "task": "transcribe",
        "batch_size": 1,
        "generate_kwargs": {
            "max_new_tokens": 448,
            "num_beams": 1,
            "condition_on_prev_tokens": False,
            "compression_ratio_threshold": 1.35,
            "temperature": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
            "logprob_threshold": -1.0,
            "no_speech_threshold": 0.6,
        },
    },
    "translation": {
        "backend": "local",
        "local": {
            "model_id": "Helsinki-NLP/opus-mt-ja-zh",
            "device": "auto",
        },
        "api": {
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4o-mini",
            "api_key_env": "OPENAI_API_KEY",
            "temperature": 0.3,
            "max_tokens": 1000,
        },
    },
    "subtitle": {
        "max_chars_per_line": 20,
        "max_duration": 7,
        "min_duration": 1.0,
        "min_gap": 0.1,
        "bilingual": True,
    },
}


def _find_config_file(config_path: str | Path | None) -> Path | None:
    """按优先级查找配置文件。

    查找顺序：
        1. 显式指定的 config_path（若提供）
        2. 当前工作目录下的 config/default.yaml
        3. 可执行文件同目录的 config/default.yaml（打包场景）
        4. 项目源码根的 config/default.yaml（开发场景）

    Returns:
        找到的配置文件 Path，或 None。
    """
    # 1. 显式指定
    if config_path is not None:
        p = Path(config_path).expanduser()
        if not p.is_absolute():
            p = Path.cwd() / p
        return p if p.exists() else None

    # 2. cwd/config/default.yaml
    cwd_cfg = Path.cwd() / "config" / "default.yaml"
    if cwd_cfg.exists():
        return cwd_cfg

    # 3. 可执行文件同目录（PyInstaller 打包后 sys.executable 指向 exe）
    try:
        exe_dir = Path(sys.executable).resolve().parent
        exe_cfg = exe_dir / "config" / "default.yaml"
        if exe_cfg.exists():
            return exe_cfg
    except Exception:
        pass

    # 4. 项目源码根（开发场景）
    src_cfg = PROJECT_ROOT / "config" / "default.yaml"
    if src_cfg.exists():
        return src_cfg

    return None


def load_config(config_path: str | Path | None = None) -> dict[str, Any]:
    """加载 YAML 配置文件，找不到时回退到内置默认配置。

    Args:
        config_path: 配置文件路径（相对或绝对）。为 None 时自动查找；
                     找不到任何配置文件则使用 DEFAULT_CONFIG。

    Returns:
        配置字典（深拷贝，调用方可安全修改）。路径字段尚未解析为绝对路径，
        由 resolve_config() 统一处理。

    Raises:
        KeyError: 配置文件存在但缺失必要字段。
    """
    found = _find_config_file(config_path)

    if found is None:
        # 无显式指定且自动查找失败 → 用内置默认
        logging.getLogger("subtitle_generator.config").info(
            "未找到配置文件，使用内置默认配置"
        )
        return copy.deepcopy(DEFAULT_CONFIG)

    with open(found, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    # 必要顶层字段校验
    required_keys = ["paths", "audio", "segmentation", "whisper", "translation", "subtitle"]
    for key in required_keys:
        if key not in cfg:
            raise KeyError(f"配置缺失必要字段: {key}")

    return cfg


def _resolve_path(p: str | Path, base: Path = None) -> str:
    """将相对路径基于 base（默认 cwd）解析为绝对路径字符串。"""
    p = Path(p).expanduser()
    if not p.is_absolute():
        p = (base or Path.cwd()) / p
    return str(p.resolve())


def resolve_config(
    config_path: str | Path | None = None,
    output: str | Path | None = None,
    workdir: str | Path | None = None,
    bilingual: bool | None = None,
) -> dict[str, Any]:
    """加载配置并应用 CLI 覆盖，返回路径已解析的最终配置。

    优先级：CLI 参数 > 配置文件 > 内置默认

    Args:
        config_path: 配置文件路径（可选）。
        output: 输出目录覆盖值（可选）。
        workdir: 工作目录覆盖值（可选）。
        bilingual: 是否生成双语字幕的覆盖值（可选）。

    Returns:
        最终配置字典，paths.workdir / paths.output 已转为绝对路径。
    """
    cfg = load_config(config_path)

    # 应用 CLI 覆盖
    if output is not None:
        cfg["paths"]["output"] = str(output)
    if workdir is not None:
        cfg["paths"]["workdir"] = str(workdir)
    if bilingual is not None:
        cfg["subtitle"]["bilingual"] = bilingual

    # 路径解析为绝对路径（基于 cwd）
    cfg["paths"]["workdir"] = _resolve_path(cfg["paths"].get("workdir", "./workdir"))
    cfg["paths"]["output"] = _resolve_path(cfg["paths"].get("output", "./output"))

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
