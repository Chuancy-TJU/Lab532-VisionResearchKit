# Lab532-VisionResearchKit (`vrk`)

面向计算成像与底层视觉实验室的**零侵入、轻量级、AI-Native 科研工具包**，覆盖 **RGB/HDR、RAW、Event、Video** 四种模态与去噪、超分、去摩尔纹、HDR、RAW 压缩、视频恢复等任务。

> **设计原则**：不侵入训练框架（不改 `train.py`）· 核心层零依赖 · 公共底座与任务代码严格分层 · 零外网 CDN · 内置 `AGENTS.md` 方便每位同学用 AI 秒速扩展。

---

## 快速安装与本地维护（只读拉取 → 本机扩展）

```bash
git clone https://github.com/Chuancy-TJU/Lab532-VisionResearchKit.git
cd Lab532-VisionResearchKit

# 方案 A：零安装直接用（裸系统 python3 即可运行 dash/status/new/check-repo）
./bin/vrk --help

# 方案 B：安装为可编辑包（按需勾选可选依赖）
pip install --no-build-isolation --no-deps -e .
# 按需安装模态与绘图依赖：
pip install -e ".[viz,plots]"       # numpy + pillow + scipy + matplotlib
pip install -e ".[raw,event]"       # rawpy (.dng) + h5py (.h5 event)
pip install -e ".[pdf,torch]"       # pymupdf (PDF页数检查) + torch (模型Profiling)
```

> 个人目录配置默认存于本机 `~/.config/lab532-vrk/config.json`，仓库内不包含任何个人路径或数据。

---

## 四层目录结构（复用代码 vs 任务特定代码）

```text
Lab532-VisionResearchKit/
├── src/vrk/
│   ├── core/            # 【复用层】100% 任务/模态无关（dash / viz / qc / passport / paper / hw / repo_check）
│   ├── modalities/      # 【模态层】rgb / raw (+极简可控 ISP) / event / video 统一 IO、预览与物理体检
│   ├── tasks/           # 【任务层】TaskPlugin 接口契约 + 后续内置任务插件
│   ├── registry.py      # 统一插件注册中心与可选依赖探测
│   ├── scaffold.py      # AI-Native 插件脚手架 (`vrk new`)
│   └── cli.py           # 统一入口 `vrk`
├── templates/           # task / modality / project_state.yaml 蓝图
├── AGENTS.md            # 给每位同学的 AI 助手看的扩展规范
└── tests/               # 裸 Python & 完整依赖双环境测试
```

---

## 可视化科研工作台与控制中心（`vrk dash` v0.8.0）

单端口 `8765` 零依赖 Web 界面已同时覆盖 **实时监控 + 无人值守告警/排队 + 点选式科研工作台 + 资产整理与控制中心**（无需额外安装 Streamlit/Node，所有读写严格限制在已配置根目录内，元数据/通知/队列配置统一存放在 `~/.config/lab532-vrk/{workspace_meta,notify,queue}.json`，回收站按根目录存放在 `<root>/.vrk_trash/`，避免占用系统盘）：

| 形式 | 覆盖功能 |
| :--- | :--- |
| **网页点选（GUI）** | GPU↔tmux↔实验自动联动/日志 Follow 与高亮/多指标曲线（1/2/4 格 + Best 点 + Δ 基准 + 预设）；钉钉/飞书/企微/Telegram/通用 Webhook 后台值守告警；单机轻量 GPU 自动排队器（tmux + git 快照）；全局快搜（`Ctrl/Cmd+K`）；残差热力图/像素探针/ROI 2D FFT；实验筛选分组/配置 Diff/磁盘瘦身/详情抽屉/一键入账；可视化网页分组与批量归档；独立「文件整理」工作区 + 回收站；动态质检；血缘护照与账本；论文工作台；`check-repo`；显示设置与内置使用指南 |
| **保留终端（CLI）** | `vrk hw profile --factory pkg:fn`（动态执行用户模型代码与指定 GPU）、`vrk new task\|modality\|state`（AI 扩展脚手架）、`vrk passport pack`（大文件发布打包）、`vrk config init` / 启动训练 |

## 常用命令速查

```bash
# 1. 配置监控目录（每台机器一次）并查看终端速览
vrk config init --roots /path/to/project_a /path/to/project_b --port 8765
vrk status

# 2. 在 tmux 中常驻启动统一观测台（固定单端口长期复用）
tmux new-session -d -s vrk-dash "vrk dash --port 8765"
# 本地电脑终端执行一次端口转发：
ssh -N -L 8765:127.0.0.1:8765 <user>@<server>
# 浏览器打开 http://127.0.0.1:8765/

# 3. 查看已注册模态、任务与可选依赖状态
vrk plugins

# 4. 单文件多模态体检 & 预览导出（RGB/HDR, RAW .npz/.dng, Event .npz/.h5, Video 目录）
vrk preview sample_raw.npz --ev 1.0 --bayer RGGB -o preview.png
vrk preview events.npz --stats-only

# 5. 一行生成离线 A/B 交互对比网页（拉杆 / 闪切 / 网格同步 / 像素探针 / 导出 PNG）
vrk viz ab /path/to/baseline_dir /path/to/new_dir -o outputs/compare_ab/ --label-a Baseline --label-b Ours

# 6. 用脚手架 1 秒新建自定义插件（配合 AGENTS.md 交给 AI 完善）
vrk new task lowlight_event
vrk new modality thermal
vrk new state

# 7. 动态 Worst-K / Top-Regression 质检（无需固化坏例名单）
vrk qc /path/to/pred_dir --baseline /path/to/base_dir --gt /path/to/gt_dir --task demoire -o outputs/qc_demo/

# 8. 数据集血缘护照 & 跨训练集/测试集防口径事故校验 & 合作者打包
vrk passport create /path/to/dataset --modality raw --bayer RGGB --lsc-applied --white-level 16383
vrk passport verify /path/to/test_dataset --ref /path/to/train_dataset/passport.json
vrk passport pack /path/to/project -o release.tar.gz --checkpoints weights/best.pt

# 9. 实验账本（纯文本 JSONL，用于论文溯源与 Rebuttal）
vrk ledger add ledger.jsonl --name ExpA --task demoire --paper-ref "Table 1" --metric psnr=32.45 ssim=0.951
vrk ledger export ledger.jsonl -o paper_table.md

# 10. 论文机审 / 框图体检 / 离线幻灯片 / BenchCard
vrk paper texlint paper/main.tex --max-pages 8 -o texlint.md
vrk paper figlint paper/fig_arch.svg --tex-dir paper/
vrk paper slides talk.md -o slides.html --embed-images
vrk paper bench add card_a.json --name Ours --task demoire --params-m 4.2 --metric psnr=32.4
vrk paper bench compare card_a.json card_b.json -o bench_table.md

# 11. 可选 PyTorch 模型效率 Profiling（Params / MACs / 延迟 / 显存峰值）
vrk hw profile --factory mypkg.models:build_net --input-shape 1 3 256 256 --device cpu

# 12. 提交/分享前防泄密自检（拦截个人绝对路径、硬编码 IP、密钥、大文件）
vrk check-repo .
```

---

## 交互式检视引擎 (`vrk.core.viz`)

- **零 `cv2` 依赖、零外网 CDN**：仅需 `numpy` + `pillow`（`matplotlib` 仅在绘图/静态多宫格函数内按需导入）。
- **三种对比模式**：`拉杆对比`、`闪切对比 (Space)`、**`网格同步 (G)`**（2×2 / 1×N 同步缩放平移）。
- **科研辅助控件**：`1×/2×/3×` 缩放、`像素锐化`、**鼠标悬停像素 RGB 探针**、**一键导出当前视图 PNG**。
- **内置体积护栏**：默认 WebP 压缩 + 分场景拆分（`export_default()` / `export_per_scene()` ≤ 2.0 MB/场景，`export_standalone()` ≤ 4.0 MB）。

---

## 路线图

| 阶段 | 模块 | 状态 |
| :--- | :--- | :--- |
| Phase 1 | `core/dash` v0.1（GPU/tmux/磁盘/曲线/HTML 聚合/A-B） | **DONE** |
| Phase 2 | 更名 `Lab532-VisionResearchKit` + 四层架构 + `core/viz`（零 cv2 + 网格/探针/快照）+ `modalities/`（RGB/RAW/Event/Video）+ `vrk dash` v0.2（日志去重 + 在线 EV 预览）+ `new` / `check-repo` / `AGENTS.md` | **DONE** |
| Phase 3 | `core/qc`（动态 Worst-K 异常挖掘）+ `core/passport`（血缘护照/账本/打包）+ 6 个内置任务插件（`denoising` / `super_res` / `demoire` / `hdr` / `raw_compress` / `video_restore`） | **DONE** |
| Phase 4 | `core/paper`（tex_lint / paperfig SVG+Draw.io / slide_kit / bench_card）+ `core/hw`（PyTorch Profiling） | **DONE** |
| Phase 5 | `core/dash` 可视化科研工作台（`actions.py` + `static/{index.html,style.css,app.js}` + 后台任务 + 路径拾取器 + GPU 60s 空闲告警防抖） | **DONE** |
| Phase 6 | `core/dash` 资产整理与控制中心（`workspace_ops.py` 统一元数据/分盘回收站/文件整理/HTML 伴随资源联动/实验详情/配置 Diff/磁盘瘦身/受保护 tmux 控制/A-B 离线导出） | **DONE** |
| Phase 7 | `core/dash` 日常提效与值守版（GPU↔tmux↔实验联动/日志 Follow 高亮/多指标曲线+Best+Δ 基准+预设/钉钉及多通道 Webhook 值守/单机 GPU 自动排队器/残差热力图+像素探针+2D FFT/全局 `Ctrl+K` 快搜） | **DONE** |
| Phase 8 | `core/dash` 项目层级树与 LQ 对比精修版（全局项目名与筛选/HTML 场景子页折叠/可折叠项目目录树/文件整理左树右表/可视化目录移动弹窗/A/B 层级树与专用 LQ 基准选择器+模糊配对/画布抓手平移+滚轮缩放+框选 ROI FFT/多图曲线悬停 Tooltip） | **DONE** |

---

## 测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
