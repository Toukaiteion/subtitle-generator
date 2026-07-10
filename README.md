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
[Stage 2] 静音检测+去静音拼接 ──► segments/*.wav + segments.json (含 chunks 时间戳映射)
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
├── main.py                         # Python CLI 入口（可打包为可执行文件）
├── run.sh                          # Shell 编排脚本（开发期便捷用）
├── requirements.txt                # Python 依赖
├── config/default.yaml             # 配置文件
├── src/
│   ├── common/                     # 共享模块（配置、日志、工具）
│   ├── stage1_extract_audio.py     # 音频提取
│   ├── stage2_segment_audio.py     # 去静音+拼接分段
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

### Python CLI 入口（推荐，可打包）

```bash
python main.py video.mp4
```

常用选项：

```bash
python main.py video.mp4 -o ./my_output          # 指定输出目录
python main.py video.mp4 -w ./tmp                 # 指定工作目录
python main.py video.mp4 -c my_config.yaml        # 指定配置文件
python main.py video.mp4 --stage 2                # 只运行阶段 2
python main.py video.mp4 --no-bilingual           # 不生成双语字幕
python main.py video.mp4 -v                       # 调试日志
python main.py --help                             # 查看所有参数
```

参数优先级：**CLI 参数 > 配置文件 > 内置默认**。未指定路径时基于当前工作目录解析（`./output`、`./workdir`），目录不存在自动创建。无配置文件时使用代码内置默认配置。

### Shell 脚本入口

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
python src/stage1_extract_audio.py --input video.mp4

# Stage 2: 音频分段
python src/stage2_segment_audio.py

# Stage 3: Whisper 转写
python src/stage3_transcribe.py

# Stage 4: 翻译
python src/stage4_translate.py

# Stage 5: 生成字幕
python src/stage5_subtitle.py --input-name video.mp4
```

> 所有阶段都支持 `--config` 指定配置文件，省略时自动查找。

### 打包为可执行文件

后续可用 PyInstaller 打包为单文件可执行程序：

```bash
pip install pyinstaller
pyinstaller --onefile --name subtitle-generator main.py
```

打包后无需 Python 环境即可运行，配置文件可选（内置默认兜底）：

```bash
./dist/subtitle-generator video.mp4 -o ./subtitles
```

## ffmpeg 命令参考

项目内部通过 `subprocess` 调用以下 ffmpeg/ffprobe 命令，列出便于手动复现与调试。

### 1. 音频提取（Stage 1）

将视频/音频转为 16kHz 单声道 PCM WAV（Whisper 输入要求）。

```bash
ffmpeg -y -i input.mp4 -vn -ac 1 -ar 16000 -acodec pcm_s16le -f wav audio.wav
```

| 参数 | 含义 |
|------|------|
| `-y` | 覆盖已存在输出 |
| `-i input.mp4` | 输入文件 |
| `-vn` | 丢弃视频流（只处理音频） |
| `-ac 1` | 单声道 |
| `-ar 16000` | 采样率 16kHz |
| `-acodec pcm_s16le` | 16-bit PCM 编码（Whisper 兼容） |
| `-f wav` | 输出 WAV 容器 |

### 2. 静音检测（Stage 2）

检测音频中的静音区间，用于在句尾处切分。

```bash
ffmpeg -i audio.wav -af silencedetect=noise=-40dB:d=0.5 -f null -
```

| 参数 | 含义 |
|------|------|
| `-i audio.wav` | 输入音频 |
| `-af silencedetect=noise=-40dB:d=0.5` | 静音检测滤镜：阈值 -40dB、最短持续 0.5s |
| `-f null -` | 不输出实际文件（结果在 stderr） |

输出解析自 stderr 中的 `silence_start:` / `silence_end:` 行。

### 3. 非静音拼接（Stage 2）

丢弃静音段，把多个非静音区间拼接成单个 wav（≤28s），用 ffmpeg `atrim`+`concat` filter_complex 单命令完成。

```bash
ffmpeg -y -i audio.wav -filter_complex "
[0:a]atrim=start=0:end=8.2,asetpts=PTS-STARTPTS[a0];
[0:a]atrim=start=10.5:end=18.3,asetpts=PTS-STARTPTS[a1];
[0:a]atrim=start=22.1:end=30.6,asetpts=PTS-STARTPTS[a2];
[a0][a1][a2]concat=n=3:v=0:a=1[out]
" -map "[out]" -ar 16000 -ac 1 -acodec pcm_s16le seg_0000.wav
```

| 参数 | 含义 |
|------|------|
| `-y` | 覆盖已存在输出 |
| `-i audio.wav` | 输入音频（同一个源多次 atrim） |
| `atrim=start=S:end=E` | 截取 [S, E] 区间的音频（非静音段） |
| `asetpts=PTS-STARTPTS` | 重置时间戳从 0 开始（拼接必需） |
| `concat=n=3:v=0:a=1` | 拼接 3 段音频（无视频流） |
| `-map "[out]"` | 取 filter 输出 |
| `-ar 16000 -ac 1 -acodec pcm_s16le` | 16kHz 单声道 16-bit PCM |

> 拼接后音频时长 = 各非静音段时长之和（静音被丢弃）。chunks 映射表记录每段在拼接音频与原音频中的时间戳对应关系，供 Stage 3 还原绝对时间。

### 4. 时长查询（audio_utils）

查询音频总时长。

```bash
ffprobe -v error -show_entries format=duration -of json audio.wav
```

| 参数 | 含义 |
|------|------|
| `-v error` | 只输出错误级别日志 |
| `-show_entries format=duration` | 只显示 format 容器的 duration 字段 |
| `-of json` | 输出 JSON 格式 |

返回示例：`{"format": {"duration": "123.456"}}`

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

```shell
# 使用whisper-cli，vad自动切分长音频，最终识别字幕，可行命令
# 已经基本可用，正常对话正确率很高；但是在背景音，人物语气，喘息等非对话声音较多的场景下，识别效果有限
.\whisper-cli.exe -m G:\project\subtitle-generator\workdir\models\whisper-cli\whisper.cpp\models\ggml-large-v3-q5_0.bin -f G:\project\subtitle-generator\workdir\audio.wav -l auto --vad -vm G:\project\subtitle-generator\workdir\models\whisper-cli\whisper.cpp\ggml-silero-v6.2.0.bin --vad-min-silence-duration-ms 500 -nth 0.8 -sns --vad-max-speech-duration-s 15 -osrt -mc 0 -ojf -vt 0.8
```
