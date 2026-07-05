"""Stage 1: 音频提取

使用 ffmpeg 将输入的视频/音频文件转换为 Whisper 所需的 16kHz 单声道 WAV。

输入:
    --input  媒体文件路径（视频或音频）
    --config 配置文件路径

输出:
    {workdir}/audio.wav   16kHz 单声道 PCM WAV

调用示例:
    python src/stage1_extract_audio.py --input video.mp4 --config config/default.yaml

扩展说明:
    修改 config/default.yaml 中 audio.* 字段可调整采样率、声道、格式。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

# 将项目根目录加入 sys.path 以导入 common 模块
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common.config import resolve_config
from src.common.logger import setup_logger
from src.common.audio_utils import ensure_dir

logger = setup_logger("stage1")


def extract_audio(input_file: str, output_file: str, audio_cfg: dict) -> None:
    """调用 ffmpeg 提取并转换音频。

    Args:
        input_file: 输入媒体文件路径。
        output_file: 输出 WAV 文件路径。
        audio_cfg: audio 配置段（含 sample_rate/mono/format）。

    Raises:
        FileNotFoundError: 输入文件不存在。
        RuntimeError: ffmpeg 调用失败。
    """
    input_file = Path(input_file)
    if not input_file.exists():
        raise FileNotFoundError(f"输入文件不存在: {input_file}")

    ensure_dir(Path(output_file).parent)

    sample_rate = audio_cfg.get("sample_rate", 16000)
    mono = audio_cfg.get("mono", True)
    fmt = audio_cfg.get("format", "wav")

    # 构建 ffmpeg 命令
    # 完整命令: ffmpeg -y -i input.mp4 -vn -ac 1 -ar 16000 -acodec pcm_s16le -f wav audio.wav
    # -y          覆盖输出
    # -i          输入文件
    # -vn         丢弃视频流
    # -ac 1       单声道
    # -ar 16000   采样率
    # -acodec pcm_s16le  16-bit PCM（Whisper 兼容）
    cmd = [
        "ffmpeg", "-y",
        "-i", str(input_file),
        "-vn",
        "-ac", "1" if mono else "2",
        "-ar", str(sample_rate),
        "-acodec", "pcm_s16le",
        "-f", fmt,
        str(output_file),
    ]

    logger.info(f"提取音频: {input_file} -> {output_file}")
    logger.debug(f"ffmpeg 命令: {' '.join(cmd)}")

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        logger.error(f"ffmpeg 失败: {result.stderr}")
        raise RuntimeError(f"ffmpeg 音频提取失败: {result.stderr[-500:]}")

    logger.info("音频提取完成")


def run(cfg: dict, input_file: str) -> str:
    """阶段核心逻辑：提取音频并转为 16kHz 单声道 WAV。

    供 main.py 编排器直接调用，无需 subprocess。

    Args:
        cfg: 已解析的配置字典（paths.workdir 已转为绝对路径）。
        input_file: 输入媒体文件路径。

    Returns:
        输出音频文件路径。
    """
    workdir = cfg["paths"]["workdir"]
    output_file = str(Path(workdir) / "audio.wav")
    extract_audio(input_file, output_file, cfg["audio"])
    return output_file


def main():
    """独立运行入口（调试用）。"""
    parser = argparse.ArgumentParser(description="Stage 1: 音频提取")
    parser.add_argument("--input", required=True, help="输入媒体文件路径")
    parser.add_argument("--config", default=None, help="配置文件路径（默认自动查找）")
    args = parser.parse_args()

    cfg = resolve_config(args.config)
    output_file = run(cfg, args.input)
    # 输出路径到 stdout，便于编排器或其他阶段获取
    print(output_file)


if __name__ == "__main__":
    main()
