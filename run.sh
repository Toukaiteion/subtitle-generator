#!/bin/bash
# 日语字幕生成器 - 主编排脚本
#
# 串联 5 个阶段，从媒体文件生成日语+中文双语字幕。
#
# 用法:
#   bash run.sh <输入媒体文件> [配置文件]
#
# 示例:
#   bash run.sh video.mp4
#   bash run.sh video.mp4 config/default.yaml
#
# 各阶段可单独运行（详见 README.md）。

set -euo pipefail

# ===== 参数解析 =====
if [ $# -lt 1 ]; then
    echo "用法: bash run.sh <输入媒体文件> [配置文件]" >&2
    exit 1
fi

INPUT_FILE="$1"
CONFIG="${2:-config/default.yaml}"

# 项目根目录（本脚本所在目录）
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# 输入文件名（不含扩展名），用于命名输出字幕
INPUT_NAME="$(basename "$INPUT_FILE")"
INPUT_STEM="${INPUT_NAME%.*}"

echo "=========================================="
echo "日语字幕生成器"
echo "  输入: $INPUT_FILE"
echo "  配置: $CONFIG"
echo "  输出前缀: $INPUT_STEM"
echo "=========================================="

# ===== Stage 1: 音频提取 =====
echo ""
echo "[Stage 1/5] 音频提取..."
python src/stage1_extract_audio.py \
    --input "$INPUT_FILE" \
    --config "$CONFIG"

# ===== Stage 2: 音频分段 =====
echo ""
echo "[Stage 2/5] 音频分段..."
python src/stage2_segment_audio.py \
    --config "$CONFIG"

# ===== Stage 3: Whisper 转写 =====
echo ""
echo "[Stage 3/5] Whisper 转写..."
python src/stage3_transcribe.py \
    --config "$CONFIG"

# ===== Stage 4: 日译中翻译 =====
echo ""
echo "[Stage 4/5] 日译中翻译..."
python src/stage4_translate.py \
    --config "$CONFIG"

# ===== Stage 5: 字幕生成 =====
echo ""
echo "[Stage 5/5] 字幕生成..."
python src/stage5_subtitle.py \
    --config "$CONFIG" \
    --input-name "$INPUT_NAME"

echo ""
echo "=========================================="
echo "完成！字幕文件已生成到 output/ 目录:"
ls -1 output/*.srt 2>/dev/null | sed 's/^/  /'
echo "=========================================="
