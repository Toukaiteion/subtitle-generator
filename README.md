# 日语字幕生成器 (Subtitle Generator)

从视频/音频文件自动生成 **日语 + 中文双语字幕** 的流水线工具。

## 功能

- ffmpeg 提取音频
- 基于静音检测的智能分段（在句尾切分，不破坏完整句子）
- Whisper large-v3-turbo 日语语音识别（ModelScope 源）
- 日译中翻译（本地模型 / API 两种后端可配置切换）
- 生成标准 SRT 字幕（日语、中文、双语三种文件）

## 架构

```
媒体文件
   │
   ▼
[Stage 1] ffmpeg 提取音频 ──► 16kHz mono WAV
   │
   ▼
[Stage 2] 静音检测分段   ──► segments/*.wav + segments.json
   │
   ▼
[Stage 3] Whisper 转写    ──► transcription.json (日语 + 时间戳)
   │
   ▼
[Stage 4] 日译中翻译      ──► translation.json (日语 + 中文 + 时间戳)
   │
   ▼
[Stage 5] 字幕生成        ──► *.ja.srt / *.zh.srt / *.bilingual.srt
```

### 目录结构

```
subtitle-generator/
├── run.sh                          # 主编排脚本
├── requirements.txt                # Python 依赖
├── config/default.yaml             # 配置文件
├── src/
│   ├── common/                     # 共享模块（配置、日志、工具）
│   ├── stage1_extract_audio.py     # 音频提取
│   ├── stage2_segment_audio.py     # 音频分段
│   ├── stage3_transcribe.py        # Whisper 转写
│   ├── stage4_translate.py         # 日译中
│   └── stage5_subtitle.py          # 字幕生成
└── translators/                    # 翻译后端（本地 + API）
    ├── base.py
    ├── local_translator.py
    └── api_translator.py
```

## 安装

### 1. 系统依赖

```bash
# ffmpeg（必需）
sudo apt install ffmpeg          # Debian/Ubuntu
# brew install ffmpeg            # macOS
```

### 2. Python 依赖

```bash
pip install -r requirements.txt
```

> 首次运行 Whisper 时会自动从 ModelScope 下载模型（约 800MB）。

## 使用

### 端到端运行

```bash
bash run.sh /path/to/video.mp4
```

可选指定配置文件：

```bash
bash run.sh /path/to/video.mp4 config/default.yaml
```

### 单独运行某个阶段

每个阶段可独立执行，便于调试：

```bash
# Stage 1: 提取音频
python src/stage1_extract_audio.py --input video.mp4 --config config/default.yaml

# Stage 2: 音频分段
python src/stage2_segment_audio.py --config config/default.yaml

# Stage 3: Whisper 转写
python src/stage3_transcribe.py --config config/default.yaml

# Stage 4: 翻译
python src/stage4_translate.py --config config/default.yaml

# Stage 5: 生成字幕
python src/stage5_subtitle.py --config config/default.yaml
```

## 配置

所有参数集中在 `config/default.yaml`，关键配置项：

| 配置 | 说明 |
|------|------|
| `audio.sample_rate` | 音频采样率（Whisper 要求 16000） |
| `segmentation.max_segment_length` | 单段最大时长（秒） |
| `segmentation.silence_threshold_db` | 静音检测阈值 |
| `whisper.model_id` | Whisper 模型 ID |
| `whisper.device` | 推理设备（auto/cuda:0/cpu） |
| `translation.backend` | 翻译后端（local/api） |
| `translation.local.model_id` | 本地翻译模型 ID |
| `translation.api.base_url` | API 翻译服务地址 |
| `subtitle.max_chars_per_line` | 每行最大字符数 |

### 翻译后端切换

**本地模型**（默认，离线）：

```yaml
translation:
  backend: "local"
  local:
    model_id: "Helsinki-NLP/opus-mt-ja-zh"
```

**API**（高质量，需联网和 key）：

```yaml
translation:
  backend: "api"
  api:
    base_url: "https://api.openai.com/v1"
    model: "gpt-4o-mini"
    api_key_env: "OPENAI_API_KEY"
```

```bash
export OPENAI_API_KEY="sk-..."
```

## 扩展指南

### 新增翻译后端

1. 继承 `translators/base.py` 的 `Translator` 抽象类
2. 实现 `translate(text: str) -> str` 方法
3. 在 `src/stage4_translate.py` 的工厂函数中注册新后端

### 替换分段算法

Stage 2 抽象了分段逻辑，可替换为 silero-vad 等更精确的 VAD：
修改 `src/stage2_segment_audio.py` 中的检测函数，保持 `segments.json` 输出格式即可。

### 切换 Whisper 模型

修改 `config/default.yaml` 中 `whisper.model_id`，例如：
- `openai-mirror/whisper-large-v3`（更准但更慢）
- `openai-mirror/whisper-base`（更快但精度低）

## 输出说明

运行完成后，`output/` 目录生成三个文件：

| 文件 | 内容 |
|------|------|
| `{输入名}.ja.srt` | 仅日语字幕 |
| `{输入名}.zh.srt` | 仅中文字幕 |
| `{输入名}.bilingual.srt` | 双语字幕（日语行 + 中文行） |

SRT 格式示例：

```
1
00:00:01,200 --> 00:00:03,800
こんにちは世界
你好世界
```
