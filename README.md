# video-distiller

**Version 1.0** · 任意平台视频链接（含分享口令）或本地视频 → 本地客观证据集 → 自由拆解 / 复刻 / 提取素材。

![video-distiller 使用示例](assets/readme-overview.png)

## 核心能力

| 环节 | 做什么 |
|---|---|
| 下载 | 支持分享口令提取与抖音 `modal_id`；国内真直连 / 海外自动代理；yt-dlp 优先（自动对接 `imageio-ffmpeg`），被拦时用独立可见浏览器抓流（含抖音详情接口保底与登录验证等待） |
| 证据 | 抽帧（兼容新老 FFmpeg、支持 `--overwrite`）、切镜检测、硬参数、旋转校正+去切镜干扰的运镜平移测量、音轨提取、多语种自动识别旁白转写 |
| 分析与复刻 | **不设限、不套模板**，由模型根据真实证据和用户意图自由发挥 |
| 可选备选工具 | 内置 `references/replication-contract.md` + `scripts/validate_delivery.py`，默认不触发，仅在用户明确说「按严格格式打包并机检」时使用 |

## 快速开始

```bash
python scripts/bootstrap_dependencies.py --check
python scripts/download_media.py "<视频链接或分享口令>" --output-dir "<工作目录>/source"
python scripts/prepare_video_evidence.py "<视频>" --workspace "<工作目录>/evidence"
python scripts/analyze_camera_motion.py "<视频>" --workspace "<工作目录>/evidence"
python scripts/transcribe_video.py "<视频>" --output-dir "<工作目录>/transcript"
```

## 使用示例

### 示例 1：一条小红书分享链接（实测）

```bash
# 链接带 xsec_token 可直接下载；整段分享口令粘贴进来也行，脚本会自动抠链接
python scripts/download_media.py "https://www.xiaohongshu.com/discovery/item/<id>?xsec_token=<token>&xsec_source=pc_share" --output-dir ./source
# → VIDEO_PATH=./source/source.mp4

python scripts/prepare_video_evidence.py ./source/source.mp4 --workspace ./evidence
python scripts/analyze_camera_motion.py ./source/source.mp4 --workspace ./evidence
python scripts/transcribe_video.py ./source/source.mp4 --output-dir ./transcript
```

实测产出：**44.01 秒 / 1280×720 / 16:9 / 30fps / 21 个切镜点 / 88 张采样帧 / 无旁白**；
联系表覆盖全片，运镜测量显示 14–17 秒位移最大。分析得到「五段结构 + 形似转场」的拆解结论。

### 示例 2：其它平台

```bash
# B站（BV 号，yt-dlp 直连）
python scripts/download_media.py "https://www.bilibili.com/video/BV1PpfbBTEaQ/" --output-dir ./source

# X / Twitter（自动走本地代理）
python scripts/download_media.py "https://x.com/<user>/status/<id>" --output-dir ./source

# 直接粘贴分享口令（抖音/小红书口令文本都可以）
python scripts/download_media.py "复制此链接 https://v.douyin.com/<code>/ 打开抖音" --output-dir ./source
```

### 示例 3：有了证据之后怎么问

> 「拆解一下这条视频：为什么抓人、节奏怎么排、转场怎么用，给我能照着复刻的做法」

模型会读 `contact_sheets/`、`frames_*.jpg`、`metadata.json`、`camera_motion.json`，
按这条片子本身回答——不预设风格、不规定镜头数、不套固定模板。

### 示例 4：拆解结果长什么样（片段）

```text
五段结构：慢起(0–12s) → 密集快切(12–20s, 0.6s/镜) → 放缓(20–33s) → 高潮(33–39s) → 定格(39–44s)
节奏规律：切点密集处 = 运镜最猛处（实测位移 0.592/0.757/0.507）
转场手法：形似（鼓面圆→瓷盘圆→藻井圆）、色似（红日首尾呼应）、动势（火箭→金龙→地球弧线）
复刻要点：按原片节奏排段落；转场只用形似/色似；结尾定格 ≥2 秒
```

## 目录

```text
video-distiller/
├── SKILL.md                         技能主文件（工作流与真实性底线，不设限风格）
├── USAGE-ZH.md                      中文使用说明
├── README.md                        本文件
├── CHANGELOG.md                     版本记录
├── LICENSE                          PolyForm Noncommercial 1.0.0（禁止商用）
├── assets/readme-overview.png       README 展示图
├── agents/openai.yaml               Codex 元数据
├── references/
│   ├── portability.md               跨机部署与故障排查
│   └── replication-contract.md      可选备选：严格格式打包规范（仅明确要求时启用）
└── scripts/
    ├── bootstrap_dependencies.py    依赖自举与体检
    ├── download_media.py            全平台下载（口令解析/代理分流/抖音保底/登录等待）
    ├── prepare_video_evidence.py    抽帧/切镜/硬参数/音轨
    ├── analyze_camera_motion.py     运镜平移测量（竖屏校正/去切镜干扰/长视频限帧）
    ├── transcribe_video.py          多语种自动识别旁白转写
    ├── validate_delivery.py         可选备选：严格格式交付机检脚本
    └── install_portable.py          便携安装脚本
```

## 依赖

- 必需：`yt-dlp`、`numpy`、`requests`、`playwright`、FFmpeg（系统版或 `imageio-ffmpeg`）
- 可选：`faster-whisper`（仅转写旁白需要，可用 `--install --with-whisper` 安装）

## 跨 Agent 通用说明

本 skill 为 Agent 通用技能，可安装到 WorkBuddy（`~/.workbuddy/skills/`）、Codex（`~/.codex/skills/`）、通用目录（`~/.agents/skills/`）、Claude Code（`~/.claude/skills/`）或项目 `.cursor/skills/`。

## 授权

- **本仓库（脚本与文档）**：采用 **PolyForm Noncommercial License 1.0.0**，**禁止商用**。个人学习、研究、非商业使用可以自由使用、修改、分发（保留本授权声明）。
- **第三方依赖**：yt-dlp 为 Unlicense（公有领域）；FFmpeg 许可证按构建版本而定；各自遵循其原有许可证。
- 下载内容的版权与商用授权由使用者自行确认。
