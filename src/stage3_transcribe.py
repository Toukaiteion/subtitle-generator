"""Stage 3: Whisper 语音转写

使用 ModelScope 提供的 Whisper large-v3-turbo 模型，对每个音频分段进行
日语语音识别，输出带时间戳的文本。

输入:
    {workdir}/audio.wav           Stage 1 输出（用于整体参考）
    {workdir}/segments/*.wav      Stage 2 切分的音频段
    {workdir}/segments.json       Stage 2 分段元数据

输出:
    {workdir}/transcription.json
        [{
          "start": 0.0,        # 绝对开始时间（段偏移 + 段内偏移）
          "end": 2.3,
          "text": "こんにちは"
        }, ...]

调用示例:
    python src/stage3_transcribe.py --config config/default.yaml

扩展说明:
    切换模型只需修改 config 中 whisper.model_id。
    支持所有 ModelScope 上的 Whisper 系列检查点。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common.config import resolve_config, get_device, get_torch_dtype
from src.common.logger import setup_logger
from src.common.audio_utils import read_json, write_json

logger = setup_logger("stage3")

import faulthandler
faulthandler.enable(all_threads=True)

def load_whisper_pipeline(whisper_cfg: dict):
    """加载 Whisper ASR pipeline。

    使用 ModelScope 的 AutoModelForSpeechSeq2Seq 与 pipeline 构建
    自动语音识别管线。

    Args:
        whisper_cfg: whisper 配置段。

    Returns:
        modelscope pipeline 对象。
    """
    import torch
    from modelscope import AutoModelForSpeechSeq2Seq, AutoProcessor, pipeline

    model_id = whisper_cfg["model_id"]
    device = get_device(whisper_cfg.get("device", "auto"))
    torch_dtype = get_torch_dtype(whisper_cfg.get("torch_dtype", "auto"))

    logger.info(f"加载 Whisper 模型: {model_id} (device={device}, dtype={torch_dtype})")

    model = AutoModelForSpeechSeq2Seq.from_pretrained(
        model_id,
        torch_dtype=torch_dtype,
        low_cpu_mem_usage=True,
        use_safetensors=True,
    )
    model.to(device)

    processor = AutoProcessor.from_pretrained(model_id)

    pipe = pipeline(
        "automatic-speech-recognition",
        model=model,
        tokenizer=processor.tokenizer,
        feature_extractor=processor.feature_extractor,
        torch_dtype=torch_dtype,
        device=device,
    )

    logger.info("Whisper 模型加载完成")
    return pipe


def transcribe_segment(pipe, segment_audio_path: str, whisper_cfg: dict) -> list[dict]:
    """转写单个音频分段，返回带时间戳的文本块。

    Args:
        pipe: modelscope ASR pipeline。
        segment_audio_path: 分段音频文件路径。
        whisper_cfg: whisper 配置段。

    Returns:
        该段内的文本块列表 [{start, end, text}, ...]，
        start/end 为段内相对时间戳。
    """
    gen_kwargs = whisper_cfg.get("generate_kwargs", {})
    # 确保返回时间戳
    gen_kwargs["return_timestamps"] = True
    gen_kwargs["max_new_tokens"] = 438
    # 语言与任务
    gen_kwargs.setdefault("language", whisper_cfg.get("language", "japanese"))
    gen_kwargs.setdefault("task", whisper_cfg.get("task", "transcribe"))

    result = pipe(segment_audio_path, generate_kwargs=gen_kwargs)

    # 提取 chunks（带时间戳）
    chunks = result.get("chunks", [])
    blocks = []
    for chunk in chunks:
        ts = chunk.get("timestamp", [None, None])
        start = ts[0] if ts[0] is not None else 0.0
        end = ts[1] if ts[1] is not None else start
        text = chunk.get("text", "").strip()
        if text:
            blocks.append({
                "start": round(float(start), 3),
                "end": round(float(end), 3),
                "text": text,
            })

    # 若无 chunks（某些模型不返回），用整体文本兜底
    if not blocks:
        text = result.get("text", "").strip()
        if text:
            blocks.append({"start": 0.0, "end": 0.0, "text": text})

    return blocks


def map_concat_to_orig(t: float, chunks: list[dict]) -> float:
    """拼接音频时间戳 → 原音频时间戳。

    每个 chunk 在拼接音频和原音频中都是直接复制（无变速），
    因此 chunk 内可线性映射：orig = orig_start + (t - concat_start)。

    Args:
        t: 拼接音频内的时间戳（秒）。
        chunks: chunks 映射表 [{concat_start, concat_end, orig_start, orig_end}, ...]。

    Returns:
        原音频中的绝对时间戳（秒）。
    """
    for c in chunks:
        if c["concat_start"] <= t <= c["concat_end"]:
            return c["orig_start"] + (t - c["concat_start"])
    # 超出最后一个 chunk（Whisper 偶尔会返回略超的 end）→ 钳到末尾
    if chunks:
        return chunks[-1]["orig_end"]
    return t


def run(cfg: dict) -> list[dict]:
    """阶段核心逻辑：用 Whisper 转写所有音频分段。

    供 main.py 编排器直接调用，无需 subprocess。

    Args:
        cfg: 已解析的配置字典（paths.workdir 已转为绝对路径）。

    Returns:
        转写结果列表 [{start, end, text}, ...]。
    """
    workdir = Path(cfg["paths"]["workdir"])
    segments_meta = read_json(workdir / "segments.json")

    # 加载 Whisper pipeline
    pipe = load_whisper_pipeline(cfg["whisper"])

    all_blocks = []
    for seg in segments_meta:
        seg_idx = seg["index"]
        chunks = seg["chunks"]  # 拼接音频 → 原音频的时间戳映射
        seg_file = workdir / seg["file"]

        logger.info(f"转写段 {seg_idx}/{len(segments_meta)-1} ({seg['duration']:.1f}s)")
        blocks = transcribe_segment(pipe, str(seg_file), cfg["whisper"])

        # 按 chunks 映射表把拼接音频时间戳还原为原音频绝对时间戳
        for b in blocks:
            abs_start = map_concat_to_orig(b["start"], chunks)
            abs_end = map_concat_to_orig(b["end"], chunks)
            all_blocks.append({
                "start": round(abs_start, 3),
                "end": round(abs_end, 3),
                "text": b["text"],
            })

        logger.debug(f"段 {seg_idx} 得到 {len(blocks)} 个文本块")

    write_json(all_blocks, workdir / "transcription.json")
    logger.info(f"转写完成，共 {len(all_blocks)} 个文本块 -> {workdir / 'transcription.json'}")
    return all_blocks


def main():
    """独立运行入口（调试用）。"""
    parser = argparse.ArgumentParser(description="Stage 3: Whisper 转写")
    parser.add_argument("--config", default=None, help="配置文件路径（默认自动查找）")
    args = parser.parse_args()

    cfg = resolve_config(args.config)
    run(cfg)


if __name__ == "__main__":
    main()
