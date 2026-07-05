"""Stage 2: 音频分段（丢弃静音、拼接非静音段）

检测音频中的静音区间，**丢弃静音**，只把非静音段拼接成 ≤28s 的段送给 Whisper。
拼接时保留每个非静音片段的原始时间戳（chunks 映射表），供 Stage 3 还原绝对时间。

算法:
    1. 用 ffmpeg silencedetect 检测所有静音区间
    2. 反求非静音区间（静音之间的部分），过滤掉过短的噪声碎片
    3. 对超过 max_segment_length 的非静音区间强制切分（连续说话无停顿的兜底）
    4. 贪心打包：累加非静音区间，加入下一段会超 max_segment_length 则闭合当前组
    5. 每组用 ffmpeg atrim+concat 拼接成单个 wav（丢弃组内静音）

输入:
    {workdir}/audio.wav   Stage 1 输出

输出:
    {workdir}/segments/seg_XXXX.wav   拼接后的音频段（已去静音）
    {workdir}/segments.json           分段元数据（含 chunks 时间戳映射）
        [{
          "index": 0,
          "file": "segments/seg_0000.wav",
          "duration": 24.5,
          "chunks": [
            {"concat_start": 0.0, "concat_end": 8.2, "orig_start": 0.0, "orig_end": 8.2},
            {"concat_start": 8.2, "concat_end": 16.0, "orig_start": 10.5, "orig_end": 18.3}
          ]
        }, ...]
        chunks 间 orig_end → 下一 orig_start 的间隙 = 被丢弃的静音。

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


def compute_non_silent_intervals(
    duration: float,
    silences: list[tuple[float, float]],
    min_speech: float = 0.3,
) -> list[tuple[float, float]]:
    """由静音区间反求非静音区间。

    非静音 = [0, silence1.start] ∪ [silence1.end, silence2.start] ∪ ... ∪ [silenceN.end, duration]

    Args:
        duration: 音频总时长。
        silences: 静音区间列表 [(start, end), ...]，须按时间排序。
        min_speech: 非静音段最短时长，短于此值视为噪声丢弃。

    Returns:
        非静音区间列表 [(start, end), ...]。
    """
    # 构造边界点序列：0, s1, e1, s2, e2, ..., duration
    boundaries = [0.0]
    for s, e in silences:
        boundaries.append(s)
        boundaries.append(e)
    boundaries.append(duration)

    # 相邻边界两两配对，奇数索引为非静音段
    intervals = []
    for i in range(0, len(boundaries) - 1, 2):
        seg_start = boundaries[i]
        seg_end = boundaries[i + 1]
        if seg_end - seg_start >= min_speech:
            intervals.append((seg_start, seg_end))

    logger.info(
        f"非静音区间 {len(intervals)} 段，"
        f"总时长 {sum(e-s for s,e in intervals):.2f}s / 音频 {duration:.2f}s"
    )
    return intervals


def split_long_intervals(
    intervals: list[tuple[float, float]],
    max_length: float,
) -> list[tuple[float, float]]:
    """对超过 max_length 的非静音区间强制切分。

    连续说话无停顿时，单个非静音区间可能很长，按 max_length 切成多段。
    子区间时间戳连续（无间隙），各自独立打包。

    Args:
        intervals: 非静音区间列表。
        max_length: 单段最大时长。

    Returns:
        切分后的区间列表。
    """
    result = []
    for s, e in intervals:
        if e - s <= max_length:
            result.append((s, e))
        else:
            # 按 max_length 切分
            cur = s
            while cur < e - 0.001:
                seg_end = min(cur + max_length, e)
                result.append((cur, seg_end))
                cur = seg_end
            logger.warning(
                f"非静音区间 [{s:.1f}, {e:.1f}] 时长 {e-s:.1f}s 超过 {max_length}s，"
                f"已强制切分（可能切断句子）"
            )
    return result


def pack_into_groups(
    intervals: list[tuple[float, float]],
    max_length: float,
) -> list[list[tuple[float, float]]]:
    """贪心打包非静音区间为 ≤max_length 的组。

    累加区间时长，加入下一段会超 max_length 则闭合当前组、开启新组。

    Args:
        intervals: 非静音区间列表（须已 split_long_intervals 处理）。
        max_length: 单组最大时长。

    Returns:
        组列表 [[(s,e), ...], ...]。
    """
    groups = []
    current = []
    current_dur = 0.0

    for s, e in intervals:
        dur = e - s
        if current and current_dur + dur > max_length:
            # 闭合当前组
            groups.append(current)
            current = []
            current_dur = 0.0
        current.append((s, e))
        current_dur += dur

    if current:
        groups.append(current)

    logger.info(f"打包为 {len(groups)} 组，每组 ≤{max_length}s")
    return groups


def concat_audio_group(
    audio_path: str,
    group: list[tuple[float, float]],
    out_file: Path,
) -> dict:
    """用 ffmpeg atrim+concat 拼接一组非静音区间为单个 wav。

    完整命令示例:
        ffmpeg -y -i audio.wav -filter_complex "
        [0:a]atrim=start=0:end=8.2,asetpts=PTS-STARTPTS[a0];
        [0:a]atrim=start=10.5:end=18.3,asetpts=PTS-STARTPTS[a1];
        [a0][a1]concat=n=2:v=0:a=1[out]
        " -map "[out]" -ar 16000 -ac 1 -acodec pcm_s16le seg_0000.wav

    Args:
        audio_path: 源音频路径。
        group: 非静音区间列表 [(start, end), ...]。
        out_file: 输出文件路径。

    Returns:
        该段的元数据 {index, file, duration, chunks}。
    """
    # 构建 filter_complex 字符串与 chunks 映射
    filter_parts = []
    concat_inputs = []
    chunks = []
    concat_offset = 0.0

    for i, (s, e) in enumerate(group):
        dur = e - s
        filter_parts.append(
            f"[0:a]atrim=start={s:.6f}:end={e:.6f},asetpts=PTS-STARTPTS[a{i}]"
        )
        concat_inputs.append(f"[a{i}]")
        chunks.append({
            "concat_start": round(concat_offset, 3),
            "concat_end": round(concat_offset + dur, 3),
            "orig_start": round(s, 3),
            "orig_end": round(e, 3),
        })
        concat_offset += dur

    n = len(group)
    filter_complex = (
        ";".join(filter_parts)
        + f";{''.join(concat_inputs)}concat=n={n}:v=0:a=1[out]"
    )

    # 完整命令: ffmpeg -y -i audio.wav -filter_complex "<filters>" -map "[out]" -ar 16000 -ac 1 -acodec pcm_s16le seg_0000.wav
    cmd = [
        "ffmpeg", "-y",
        "-i", audio_path,
        "-filter_complex", filter_complex,
        "-map", "[out]",
        "-ar", "16000",
        "-ac", "1",
        "-acodec", "pcm_s16le",
        str(out_file),
    ]

    logger.debug(f"concat 命令: {' '.join(cmd[:3])} ... (filter_complex 长度 {len(filter_complex)})")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"拼接失败: {result.stderr[-500:]}")

    total_dur = sum(e - s for s, e in group)
    return {
        "file": f"segments/{out_file.name}",
        "duration": round(total_dur, 3),
        "chunks": chunks,
    }


def run(cfg: dict) -> list[dict]:
    """阶段核心逻辑：丢弃静音、拼接非静音段为 ≤28s 的段。

    供 main.py 编排器直接调用，无需 subprocess。

    Args:
        cfg: 已解析的配置字典（paths.workdir 已转为绝对路径）。

    Returns:
        分段元数据列表（含 chunks 时间戳映射）。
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
    min_speech = seg_cfg.get("min_speech_duration", 0.3)

    # 1. 查询总时长
    duration = get_audio_duration(audio_path)
    logger.info(f"音频总时长: {duration:.2f}s")

    # 2. 检测静音
    silences = detect_silences(audio_path, threshold, min_dur)

    # 3. 反求非静音区间（丢弃静音）
    intervals = compute_non_silent_intervals(duration, silences, min_speech)

    # 4. 强制切分超长区间
    intervals = split_long_intervals(intervals, max_length)

    # 5. 贪心打包为 ≤max_length 的组
    groups = pack_into_groups(intervals, max_length)

    # 6. 拼接每组并生成元数据
    seg_dir = ensure_dir(seg_dir)
    metadata = []
    total_speech = 0.0
    for idx, group in enumerate(groups):
        seg_file = seg_dir / f"seg_{idx:04d}.wav"
        meta = concat_audio_group(audio_path, group, seg_file)
        meta = {"index": idx, **meta}
        metadata.append(meta)
        total_speech += meta["duration"]
        logger.debug(
            f"段 {idx}: {meta['duration']:.1f}s, "
            f"{len(group)} 个非静音片段"
        )

    saved = duration - total_speech
    logger.info(
        f"生成 {len(metadata)} 段，有效语音 {total_speech:.2f}s / {duration:.2f}s，"
        f"丢弃静音 {saved:.2f}s"
    )

    # 7. 写入元数据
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
