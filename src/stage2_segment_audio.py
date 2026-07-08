"""Stage 2: 音频分段（从非静音起点切 30s 连续段）

检测音频中的静音区间，从非静音起点开始切 max_segment_length（默认 30s）的连续段。
段内保留所有内容（含静音），段间静音自然跳过——切完一段后，下一段从下一个非静音
起点开始，超过 30s 的静音区间不会被记录。

算法:
    1. 用 ffmpeg silencedetect 检测所有静音区间
    2. 反求非静音区间（静音之间的部分），过滤掉过短的噪声碎片
    3. 从非静音起点开始切 ≤max_length 连续段：
       - 若当前位置在非静音区间内 → 从当前位置切（连续说话的后续切分）
       - 若当前位置在静音间隙中 → 跳到下一个非静音起点开始切
       - 切分点取 max_length 窗口内最后一个静音的中点（避免切断句子）
       - 窗口内无静音则硬切
    4. 每段用 ffmpeg -ss + -t 提取连续音频（保留段内静音）

输入:
    {workdir}/audio.wav   Stage 1 输出

输出:
    {workdir}/segments/seg_XXXX.wav   连续音频段（段内含静音）
    {workdir}/segments.json           分段元数据（含 chunks 时间戳映射）
        [{
          "index": 0,
          "file": "segments/seg_0000.wav",
          "duration": 30.0,
          "chunks": [
            {"concat_start": 0.0, "concat_end": 30.0, "orig_start": 0.0, "orig_end": 30.0}
          ]
        }, ...]
        每段仅 1 个 chunk（连续提取无拼接），orig_start/orig_end 即段在原音频中的区间。
        段间 orig_end → 下一 orig_start 的间隙 = 被跳过的静音。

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


def create_segments(
    duration: float,
    intervals: list[tuple[float, float]],
    silences: list[tuple[float, float]],
    max_length: float,
) -> list[tuple[float, float]]:
    """从非静音起点切 ≤max_length 连续段，在最后一个静音中点切分。

    每段从非静音起点开始，目标长度 max_length。在 [seg_start, target_end] 窗口内
    找最后一个静音段，在其中点切分（避免切断句子）。窗口内无静音则硬切。

    - 若当前位置在非静音区间内 → 从当前位置切（连续说话的后续切分）
    - 若当前位置在静音间隙中 → 跳到下一个非静音起点开始切

    Args:
        duration: 音频总时长。
        intervals: 非静音区间列表 [(start, end), ...]，须按时间排序。
        silences: 静音区间列表 [(start, end), ...]，须按时间排序。
        max_length: 单段最大时长。

    Returns:
        段列表 [(seg_start, seg_end), ...]。
    """
    segments: list[tuple[float, float]] = []
    current_pos = 0.0
    i = 0
    n = len(intervals)

    while True:
        # 跳过已结束的非静音区间
        while i < n and intervals[i][1] <= current_pos:
            i += 1

        if i >= n:
            break  # 没有更多非静音内容

        ns_start, _ = intervals[i]

        # 确定段起点
        if current_pos >= ns_start:
            # 当前位置在该非静音区间内 → 从当前位置切
            seg_start = current_pos
        else:
            # 当前位置在静音间隙中 → 跳到下一个非静音起点
            seg_start = ns_start

        target_end = min(seg_start + max_length, duration)

        # 在 [seg_start, target_end] 窗口内找最后一个静音，取其中点作为切分点
        cut_point = target_end
        for s, e in silences:
            if s >= target_end:
                break  # silences 已排序，后续不会再有
            if s < seg_start:
                continue
            midpoint = (s + e) / 2
            if midpoint <= target_end:
                cut_point = midpoint

        seg_end = cut_point
        segments.append((seg_start, seg_end))
        current_pos = seg_end

        if seg_end >= duration:
            break

    logger.info(f"切分为 {len(segments)} 段，每段 ≤{max_length}s")
    return segments


def extract_segment(
    audio_path: str,
    seg_start: float,
    seg_end: float,
    out_file: Path,
) -> dict:
    """用 ffmpeg 从原音频提取 [seg_start, seg_end] 连续区间为单个 wav。

    保留区间内所有内容（含静音），不拼接、不删除。

    完整命令:
        ffmpeg -y -i audio.wav -ss {seg_start} -t {duration} \
            -ar 16000 -ac 1 -acodec pcm_s16le seg_0000.wav

    Args:
        audio_path: 源音频路径。
        seg_start: 段起始时间（秒）。
        seg_end: 段结束时间（秒）。
        out_file: 输出文件路径。

    Returns:
        该段的元数据 {file, duration, chunks}。
    """
    duration = seg_end - seg_start
    cmd = [
        "ffmpeg", "-y",
        "-i", audio_path,
        "-ss", f"{seg_start:.6f}",
        "-t", f"{duration:.6f}",
        "-ar", "16000",
        "-ac", "1",
        "-acodec", "pcm_s16le",
        str(out_file),
    ]

    logger.debug(f"extract 命令: {' '.join(cmd[:3])} ... seg_start={seg_start:.3f} dur={duration:.3f}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"提取失败: {result.stderr[-500:]}")

    return {
        "file": f"segments/{out_file.name}",
        "duration": round(duration, 3),
        "chunks": [{
            "concat_start": 0.0,
            "concat_end": round(duration, 3),
            "orig_start": round(seg_start, 3),
            "orig_end": round(seg_end, 3),
        }],
    }


def run(cfg: dict) -> list[dict]:
    """阶段核心逻辑：从非静音起点切 ≤30s 连续段，保留段内静音。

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

    # 3. 反求非静音区间
    intervals = compute_non_silent_intervals(duration, silences, min_speech)

    # 4. 从非静音起点切 max_length 连续段（在最后一个静音中点切分）
    segments = create_segments(duration, intervals, silences, max_length)

    # 5. 提取每段
    seg_dir = ensure_dir(seg_dir)
    metadata = []
    for idx, (seg_start, seg_end) in enumerate(segments):
        seg_file = seg_dir / f"seg_{idx:04d}.wav"
        meta = extract_segment(audio_path, seg_start, seg_end, seg_file)
        meta = {"index": idx, **meta}
        metadata.append(meta)
        logger.debug(
            f"段 {idx}: {meta['duration']:.1f}s "
            f"[{seg_start:.1f}-{seg_end:.1f}]"
        )

    logger.info(f"生成 {len(metadata)} 段")

    # 6. 写入元数据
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
