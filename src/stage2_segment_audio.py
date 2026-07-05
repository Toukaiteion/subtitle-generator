"""Stage 2: 音频分段

将长音频切分为 ≤28 秒的短段，且在句尾静音处切分，避免破坏完整句子。

算法:
    1. 用 ffmpeg silencedetect 检测所有静音区间
    2. 贪心策略：从音频起点开始，累计到接近 max_segment_length 时，
       选择最近的静音中点作为切分点
    3. 若长时间无静音点（连续说话），在 force_split_length 处强制切分并警告

输入:
    {workdir}/audio.wav   Stage 1 输出

输出:
    {workdir}/segments/seg_XXXX.wav   分段音频文件
    {workdir}/segments.json           分段元数据
        [{
          "index": 0,
          "start": 0.0,
          "end": 25.3,
          "duration": 25.3,
          "file": "segments/seg_0000.wav"
        }, ...]

调用示例:
    python src/stage2_segment_audio.py --config config/default.yaml

扩展说明:
    如需更精确的 VAD，可替换 detect_silences() 函数为 silero-vad 等实现，
    保持返回 [(start, end), ...] 格式即可。
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common.config import resolve_config
from src.common.logger import setup_logger
from src.common.audio_utils import ensure_dir, write_json, get_audio_duration

logger = setup_logger("stage2")


def detect_silences(
    audio_path: str,
    threshold_db: float = -40,
    min_duration: float = 0.5,
) -> list[tuple[float, float]]:
    """使用 ffmpeg silencedetect 检测静音区间。

    解析 ffmpeg stderr 中的 silence_start / silence_end 行。

    Args:
        audio_path: 音频文件路径。
        threshold_db: 静音阈值（dBFS）。
        min_duration: 最短静音时长（秒）。

    Returns:
        静音区间列表 [(start, end), ...]，仅保留时长 ≥ min_duration 的区间。
    """
    # 完整命令: ffmpeg -i audio.wav -af silencedetect=noise=-40dB:d=0.5 -f null -
    # 输出在 stderr（silence_start / silence_end 行），不产生实际输出文件
    cmd = [
        "ffmpeg", "-i", audio_path,
        "-af", f"silencedetect=noise={threshold_db}dB:d={min_duration}",
        "-f", "null", "-",
    ]
    logger.debug(f"silencedetect 命令: {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True)

    # 解析 stderr
    starts: list[float] = []
    ends: list[float] = []
    start_re = re.compile(r"silence_start: ([\d.]+)")
    end_re = re.compile(r"silence_end: ([\d.]+)")

    for line in result.stderr.splitlines():
        m = start_re.search(line)
        if m:
            starts.append(float(m.group(1)))
        m = end_re.search(line)
        if m:
            ends.append(float(m.group(1)))

    # 配对 start/end
    silences: list[tuple[float, float]] = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else None
        if e is not None:
            silences.append((s, e))

    logger.info(f"检测到 {len(silences)} 个静音区间")
    return silences


def compute_segment_points(
    duration: float,
    silences: list[tuple[float, float]],
    max_length: float = 28,
    force_split: float = 30,
) -> list[tuple[float, float]]:
    """计算分段切分点。

    贪心策略：从 0 出发，每次寻找 [current, current+max_length] 范围内
    最靠后的静音中点作为切分点；若无静音点则在 force_split 处硬切。

    Args:
        duration: 音频总时长。
        silences: 静音区间列表。
        max_length: 单段最大目标时长。
        force_split: 无静音点时的硬切时长。

    Returns:
        分段区间列表 [(start, end), ...]。
    """
    segments: list[tuple[float, float]] = []
    current = 0.0

    while current < duration - 0.01:
        target_end = current + max_length

        # 如果剩余不足 max_length，直接到结尾
        if target_end >= duration:
            segments.append((current, duration))
            break

        # 在 [current, target_end] 范围内寻找最靠后的静音中点
        best_cut = None
        for s, e in silences:
            mid = (s + e) / 2
            if current < mid <= target_end:
                if best_cut is None or mid > best_cut:
                    best_cut = mid

        if best_cut is not None:
            segments.append((current, best_cut))
            current = best_cut
        else:
            # 无静音点，检查是否到达 force_split 上限
            if current + force_split >= duration:
                segments.append((current, duration))
                break
            else:
                hard_end = current + force_split
                logger.warning(
                    f"在 [{current:.1f}, {hard_end:.1f}] 范围内未找到静音点，"
                    f"将在 {hard_end:.1f}s 处强制切分（可能切断句子）"
                )
                segments.append((current, hard_end))
                current = hard_end

    return segments


def split_audio(audio_path: str, segments: list[tuple[float, float]], out_dir: str) -> list[dict]:
    """根据切分点用 ffmpeg 切分音频文件。

    Args:
        audio_path: 源音频路径。
        segments: 切分区间列表。
        out_dir: 输出目录。

    Returns:
        分段元数据列表。
    """
    out_dir = ensure_dir(out_dir)
    metadata = []

    for idx, (start, end) in enumerate(segments):
        duration = end - start
        seg_file = out_dir / f"seg_{idx:04d}.wav"

        # 完整命令: ffmpeg -y -i audio.wav -ss 0.0 -t 25.3 -acodec pcm_s16le -ar 16000 -ac 1 seg_0000.wav
        # -ss 在 -i 之后为精确 seek（慢但准）；-ss 在 -i 之前为快速 seek（快但可能不准）
        # 这里用精确 seek 保证切分精度
        cmd = [
            "ffmpeg", "-y",
            "-i", audio_path,
            "-ss", str(start),
            "-t", str(duration),
            "-acodec", "pcm_s16le",
            "-ar", "16000",
            "-ac", "1",
            str(seg_file),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(
                f"切分段 {idx} 失败: {result.stderr[-300:]}"
            )

        meta = {
            "index": idx,
            "start": round(start, 3),
            "end": round(end, 3),
            "duration": round(duration, 3),
            "file": f"segments/seg_{idx:04d}.wav",
        }
        metadata.append(meta)
        logger.debug(f"切分段 {idx}: {start:.2f}s - {end:.2f}s ({duration:.2f}s)")

    return metadata


def run(cfg: dict) -> list[dict]:
    """阶段核心逻辑：按静音切分音频为 ≤28s 的段。

    供 main.py 编排器直接调用，无需 subprocess。

    Args:
        cfg: 已解析的配置字典（paths.workdir 已转为绝对路径）。

    Returns:
        分段元数据列表。
    """
    workdir = Path(cfg["paths"]["workdir"])
    audio_path = str(workdir / "audio.wav")
    seg_dir = workdir / "segments"

    if not Path(audio_path).exists():
        raise FileNotFoundError(
            f"音频文件不存在: {audio_path}，请先运行 Stage 1"
        )

    seg_cfg = cfg["segmentation"]
    max_length = seg_cfg["max_segment_length"]
    threshold = seg_cfg["silence_threshold_db"]
    min_dur = seg_cfg["min_silence_duration"]
    force_split = seg_cfg.get("force_split_length", 30)

    # 1. 查询总时长
    duration = get_audio_duration(audio_path)
    logger.info(f"音频总时长: {duration:.2f}s")

    # 2. 检测静音
    silences = detect_silences(audio_path, threshold, min_dur)

    # 3. 计算切分点
    segments = compute_segment_points(duration, silences, max_length, force_split)
    logger.info(f"分为 {len(segments)} 段，平均时长 {duration/len(segments):.2f}s")

    # 4. 切分音频
    metadata = split_audio(audio_path, segments, seg_dir)

    # 5. 写入元数据
    write_json(metadata, workdir / "segments.json")
    logger.info(f"分段元数据已写入: {workdir / 'segments.json'}")
    return metadata


def main():
    """独立运行入口（调试用）。"""
    parser = argparse.ArgumentParser(description="Stage 2: 音频分段")
    parser.add_argument("--config", default=None, help="配置文件路径（默认自动查找）")
    args = parser.parse_args()

    cfg = resolve_config(args.config)
    run(cfg)


if __name__ == "__main__":
    main()
