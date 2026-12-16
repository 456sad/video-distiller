# video-distiller

**Version 1.0** · 任意平台视频链接（含分享口令）或本地视频 → 本地客观证据集 → 自由拆解 / 复刻 / 提取素材。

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

## 目录

```text
video-distiller/
├── SKILL.md                         技能主文件（工作流与真实性底线，不设限风格）
├── USAGE-ZH.md                      中文使用说明
├── README.md                        本文件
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
