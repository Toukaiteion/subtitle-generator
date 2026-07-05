"""Stage 5: 字幕文件生成

读取 Stage 4 的翻译结果，生成标准 SRT 字幕文件。
支持三种输出：日语、中文、双语合并。

输入:
    {workdir}/translation.json   Stage 4 输出
        [{start, end, ja, zh}, ...]

输出（到 {output}/ 目录）:
    {输入名}.ja.srt          仅日语
    {输入名}.zh.srt          仅中文
    {输入名}.bilingual.srt   双语（日语行 + 中文行）

字幕规则:
    - 单条字幕时长 ≤ max_duration，超长则按句号/逗号二次切分
    - 每行 ≤ max_chars_per_line 字符，超出则折行
    - 最小字幕时长 min_duration，避免闪烁
    - 字幕间最小间隔 min_gap

调用示例:
    python src/stage5_subtitle.py --config config/default.yaml --input-name video.mp4

    （--input-name 用于命名输出文件，可选；默认用 "output"）
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common.config import resolve_config
from src.common.logger import setup_logger
from src.common.audio_utils import read_json, ensure_dir

logger = setup_logger("stage5")


def format_timestamp(seconds: float) -> str:
    """将秒数格式化为 SRT 时间戳 HH:MM:SS,mmm。

    Args:
        seconds: 时间（秒）。

    Returns:
        SRT 格式时间戳字符串。
    """
    if seconds < 0:
        seconds = 0
    ms = int(round((seconds - int(seconds)) * 1000))
    s = int(seconds)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    # 处理 ms 进位（如 999.6ms -> 1000ms）
    if ms >= 1000:
        ms -= 1000
        s += 1
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def wrap_text(text: str, max_chars: int) -> str:
    """按最大字符数折行文本。

    优先在标点（空格、逗号、句号）处折行；找不到则在硬字符上限处折行。

    Args:
        text: 原文本。
        max_chars: 每行最大字符数。

    Returns:
        折行后的文本（可能含换行符）。
    """
    if len(text) <= max_chars:
        return text

    lines = []
    remaining = text
    while len(remaining) > max_chars:
        # 在 [0, max_chars] 范围内寻找最后一个分隔符
        cut = max_chars
        for sep in [" ", "　", "，", "、", "。", "！", "？", ",", ".", "!", "?"]:
            pos = remaining.rfind(sep, 0, max_chars)
            if pos > 0:
                cut = pos + len(sep)
                break
        lines.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()

    if remaining:
        lines.append(remaining)

    return "\n".join(lines)


def split_long_entry(
    entry: dict,
    max_duration: float,
    max_chars: int,
) -> list[dict]:
    """将超长字幕条目按标点切分为多条。

    Args:
        entry: {start, end, ja, zh}
        max_duration: 单条最大时长。
        max_chars: 每行最大字符数（用于判断是否需要切分）。

    Returns:
        切分后的条目列表。
    """
    duration = entry["end"] - entry["start"]
    if duration <= max_duration:
        return [entry]

    # 尝试按句号/逗号切分日语文本
    ja = entry["ja"]
    zh = entry["zh"]

    # 按句末标点切分（保留标点）
    sentences = re.split(r"(?<=[。！？\.\!\?])\s*", ja)
    sentences = [s for s in sentences if s.strip()]

    if len(sentences) <= 1:
        # 无法切分，保持原样（加 warning）
        logger.warning(
            f"字幕 [{entry['start']:.1f}-{entry['end']:.1f}] 时长 {duration:.1f}s "
            f"超过 {max_duration}s 但无法按标点切分"
        )
        return [entry]

    # 按比例分配时间
    total_chars = sum(len(s) for s in sentences)
    result = []
    cur_start = entry["start"]
    for s in sentences:
        ratio = len(s) / total_chars
        seg_duration = duration * ratio
        result.append({
            "start": round(cur_start, 3),
            "end": round(cur_start + seg_duration, 3),
            "ja": s,
            "zh": zh,  # 中文整体保留（无法精确对齐切分）
        })
        cur_start += seg_duration

    return result


def adjust_timing(entries: list[dict], min_duration: float, min_gap: float) -> list[dict]:
    """调整时间轴，确保最小时长与最小间隔。

    Args:
        entries: 字幕条目列表。
        min_duration: 最小字幕时长。
        min_gap: 字幕间最小间隔。

    Returns:
        调整后的条目列表。
    """
    adjusted = []
    for i, e in enumerate(entries):
        start = e["start"]
        end = e["end"]

        # 最小时长
        if end - start < min_duration:
            end = start + min_duration

        # 与下一条间隔
        if i + 1 < len(entries):
            next_start = entries[i + 1]["start"]
            if end > next_start - min_gap:
                end = max(start + min_duration, next_start - min_gap)

        adjusted.append({**e, "start": round(start, 3), "end": round(end, 3)})

    return adjusted


def render_srt(entries: list[dict], field: str, max_chars: int) -> str:
    """渲染 SRT 字幕文本。

    Args:
        entries: 字幕条目列表。
        field: 取值字段名（'ja' 或 'zh'）。'bilingual' 表示双语合并。
        max_chars: 每行最大字符数。

    Returns:
        SRT 格式字符串。
    """
    lines = []
    for idx, e in enumerate(entries, 1):
        if field == "bilingual":
            ja = wrap_text(e["ja"], max_chars)
            zh = wrap_text(e["zh"], max_chars)
            text = f"{ja}\n{zh}"
        else:
            text = wrap_text(e[field], max_chars)

        lines.append(str(idx))
        lines.append(f"{format_timestamp(e['start'])} --> {format_timestamp(e['end'])}")
        lines.append(text)
        lines.append("")  # 空行分隔

    return "\n".join(lines)


def run(cfg: dict, input_name: str = "output") -> list[Path]:
    """阶段核心逻辑：生成 SRT 字幕文件。

    供 main.py 编排器直接调用，无需 subprocess。

    Args:
        cfg: 已解析的配置字典（paths.workdir/output 已转为绝对路径）。
        input_name: 输入文件名（用于命名输出字幕），可为完整文件名或纯名称。

    Returns:
        生成的字幕文件路径列表。
    """
    workdir = Path(cfg["paths"]["workdir"])
    output_dir = ensure_dir(Path(cfg["paths"]["output"]))

    translation = read_json(workdir / "translation.json")
    logger.info(f"读取 {len(translation)} 条翻译结果")

    sub_cfg = cfg["subtitle"]
    max_chars = sub_cfg.get("max_chars_per_line", 20)
    max_duration = sub_cfg.get("max_duration", 7)
    min_duration = sub_cfg.get("min_duration", 1.0)
    min_gap = sub_cfg.get("min_gap", 0.1)
    bilingual = sub_cfg.get("bilingual", True)

    # 1. 切分超长条目
    expanded = []
    for e in translation:
        expanded.extend(split_long_entry(e, max_duration, max_chars))
    logger.info(f"切分后 {len(expanded)} 条字幕")

    # 2. 时间轴调整
    entries = adjust_timing(expanded, min_duration, min_gap)

    # 3. 输出文件名（取 stem，去扩展名）
    name = Path(input_name).stem if input_name else "output"

    # 4. 生成 SRT
    ja_srt = render_srt(entries, "ja", max_chars)
    zh_srt = render_srt(entries, "zh", max_chars)

    ja_path = output_dir / f"{name}.ja.srt"
    zh_path = output_dir / f"{name}.zh.srt"

    ja_path.write_text(ja_srt, encoding="utf-8")
    zh_path.write_text(zh_srt, encoding="utf-8")
    logger.info(f"日文字幕: {ja_path}")
    logger.info(f"中文字幕: {zh_path}")

    outputs = [ja_path, zh_path]

    if bilingual:
        bi_srt = render_srt(entries, "bilingual", max_chars)
        bi_path = output_dir / f"{name}.bilingual.srt"
        bi_path.write_text(bi_srt, encoding="utf-8")
        logger.info(f"双语字幕: {bi_path}")
        outputs.append(bi_path)

    return outputs


def main():
    """独立运行入口（调试用）。"""
    parser = argparse.ArgumentParser(description="Stage 5: 字幕生成")
    parser.add_argument("--config", default=None, help="配置文件路径（默认自动查找）")
    parser.add_argument(
        "--input-name", default=None,
        help="输入文件名（用于命名输出字幕），未指定则用 'output'",
    )
    args = parser.parse_args()

    cfg = resolve_config(args.config)
    run(cfg, input_name=args.input_name or "output")


if __name__ == "__main__":
    main()
