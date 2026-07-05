"""音频处理共享工具。

提供各阶段共用的音频查询能力，避免重复实现。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path


def get_audio_duration(audio_path: str | Path) -> float:
    """通过 ffprobe 查询音频时长（秒）。

    Args:
        audio_path: 音频文件路径。

    Returns:
        时长（秒，浮点）。

    Raises:
        RuntimeError: ffprobe 调用失败。
    """
    audio_path = str(audio_path)
    # 完整命令: ffprobe -v error -show_entries format=duration -of json audio.wav
    # 返回 JSON: {"format": {"duration": "123.456"}}
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "json",
        audio_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe 查询时长失败: {result.stderr}")
    info = json.loads(result.stdout)
    return float(info["format"]["duration"])


def ensure_dir(path: str | Path) -> Path:
    """确保目录存在，不存在则创建。

    Args:
        path: 目录路径。

    Returns:
        Path 对象。
    """
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_json(data, path: str | Path) -> None:
    """将数据以 JSON 写入文件（UTF-8，缩进 2 空格）。

    Args:
        data: 可序列化对象。
        path: 输出路径。
    """
    path = Path(path)
    ensure_dir(path.parent)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def read_json(path: str | Path):
    """读取 JSON 文件。"""
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
