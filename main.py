"""日语字幕生成器 - Python CLI 入口

从视频/音频文件生成日语+中文双语字幕的命令行工具。
本文件是主入口，可直接运行，也作为打包成可执行文件的入口点。

用法:
    python main.py <输入媒体文件> [选项]

示例:
    python main.py video.mp4
    python main.py video.mp4 -o ./my_output -w ./tmp
    python main.py video.mp4 --stage 3        # 只跑阶段 3
    python main.py video.mp4 --no-bilingual    # 不生成双语字幕

打包说明:
    后续可用 PyInstaller 打包为单文件可执行程序：
        pyinstaller --onefile --name subtitle-generator main.py
    打包后路径解析基于当前工作目录，无需配置文件即可运行（内置默认配置）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 将项目根目录加入 sys.path（开发期运行 main.py 时需要）
# 打包后此路径仍有效，因为 PyInstaller 会把 src/ 打包进来
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.common.config import resolve_config
from src.common.logger import setup_logger
from src.common.audio_utils import ensure_dir

logger = setup_logger("main")


def parse_args() -> argparse.Namespace:
    """解析命令行参数。

    所有路径参数未指定时使用配置默认值（基于 cwd 解析）。
    """
    parser = argparse.ArgumentParser(
        prog="subtitle-generator",
        description="日语字幕生成器：从视频/音频生成日语+中文双语 SRT 字幕",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python main.py video.mp4\n"
            "  python main.py video.mp4 -o ./out -w ./tmp\n"
            "  python main.py video.mp4 --stage 2\n"
        ),
    )
    # 位置参数：输入文件（必填）
    parser.add_argument(
        "input",
        help="输入媒体文件路径（视频或音频）",
    )
    # 配置文件
    parser.add_argument(
        "-c", "--config",
        default=None,
        help="配置文件路径（默认自动查找 config/default.yaml，找不到用内置默认）",
    )
    # 输出目录
    parser.add_argument(
        "-o", "--output",
        default=None,
        help="字幕输出目录（默认 ./output，基于当前目录；覆盖配置）",
    )
    # 工作目录
    parser.add_argument(
        "-w", "--workdir",
        default=None,
        help="中间产物工作目录（默认 ./workdir，基于当前目录；覆盖配置）",
    )
    # 单阶段运行
    parser.add_argument(
        "-s", "--stage",
        type=int,
        choices=[1, 2, 3, 4, 5],
        default=None,
        help="只运行指定阶段（1-5），默认运行全部。单阶段运行时前面阶段的产物须已存在",
    )
    # 调试日志
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="输出调试级别日志",
    )
    # 不生成双语字幕
    parser.add_argument(
        "--no-bilingual",
        action="store_true",
        help="不生成双语合并字幕（仍生成 .ja.srt 和 .zh.srt）",
    )
    return parser.parse_args()


def run_pipeline(cfg: dict, input_file: str, start_stage: int | None = None) -> None:
    """按顺序运行 5 个阶段。

    直接 import 各阶段的 run() 函数调用，不使用 subprocess
    （打包后无独立 Python 解释器，必须如此）。

    Args:
        cfg: 已解析的配置字典。
        input_file: 输入媒体文件路径。
        start_stage: 若指定，只运行该单个阶段（1-5）。
    """
    # 输入文件名（用于命名输出字幕）
    input_name = Path(input_file).name

    # 确保工作目录与输出目录存在
    ensure_dir(cfg["paths"]["workdir"])
    ensure_dir(cfg["paths"]["output"])

    # 阶段定义：(编号, 名称, 可调用对象, 额外参数)
    # 用延迟导入避免在 --help 时加载 torch 等重依赖
    def stage1():
        from src.stage1_extract_audio import run as run1
        run1(cfg, input_file)

    def stage2():
        from src.stage2_segment_audio import run as run2
        run2(cfg)

    def stage3():
        from src.stage3_transcribe import run as run3
        run3(cfg)

    def stage4():
        from src.stage4_translate import run as run4
        run4(cfg)

    def stage5():
        from src.stage5_subtitle import run as run5
        run5(cfg, input_name=input_name)

    stages = {
        1: ("音频提取", stage1),
        2: ("音频分段", stage2),
        3: ("Whisper 转写", stage3),
        4: ("日译中翻译", stage4),
        5: ("字幕生成", stage5),
    }

    if start_stage is not None:
        # 单阶段模式
        name, fn = stages[start_stage]
        logger.info(f"[Stage {start_stage}/5] {name}（单阶段模式）")
        fn()
        return

    # 全流程模式
    total = len(stages)
    for stage_num in range(1, total + 1):
        name, fn = stages[stage_num]
        logger.info(f"[Stage {stage_num}/{total}] {name}...")
        fn()
        logger.info(f"[Stage {stage_num}/{total}] 完成")


def main():
    """主入口。"""
    args = parse_args()

    # 验证输入文件存在
    input_path = Path(args.input).expanduser()
    if not input_path.exists():
        logger.error(f"输入文件不存在: {input_path}")
        sys.exit(1)

    # 加载配置 + 应用 CLI 覆盖
    cfg = resolve_config(
        config_path=args.config,
        output=args.output,
        workdir=args.workdir,
        bilingual=False if args.no_bilingual else None,
    )

    # 打印运行信息
    logger.info("=" * 42)
    logger.info("日语字幕生成器")
    logger.info(f"  输入: {input_path}")
    logger.info(f"  工作目录: {cfg['paths']['workdir']}")
    logger.info(f"  输出目录: {cfg['paths']['output']}")
    logger.info(f"  翻译后端: {cfg['translation']['backend']}")
    if args.stage:
        logger.info(f"  运行模式: 单阶段 (Stage {args.stage})")
    logger.info("=" * 42)

    # 运行流水线
    try:
        run_pipeline(cfg, str(input_path), start_stage=args.stage)
    except FileNotFoundError as e:
        logger.error(f"缺少必要文件: {e}")
        logger.error("若使用 --stage 跳过前置阶段，请确保工作目录中已有前序产物")
        sys.exit(1)
    except KeyboardInterrupt:
        logger.info("用户中断")
        sys.exit(130)

    logger.info("=" * 42)
    logger.info("全部完成！字幕文件:")
    output_dir = Path(cfg["paths"]["output"])
    for srt in sorted(output_dir.glob("*.srt")):
        logger.info(f"  {srt}")
    logger.info("=" * 42)


if __name__ == "__main__":
    main()
