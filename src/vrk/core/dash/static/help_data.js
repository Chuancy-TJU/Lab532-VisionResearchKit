/* Built-in help documentation for Lab532-VisionResearchKit (`vrk dash`).
 * Pure static asset (zero external CDN, zero personal paths).
 */
window.VRK_HELP_DOCS = [
  {
    id: "general",
    group: "通用概念",
    title: "全局操作与通用控件",
    summary: "本页面将服务器监控、多模态看图、动态质检、数据血缘与论文机审整合在单一本地端口（默认 8765）下，所有文件读写都严格受限于启动时配置的监控根目录，不会改动你的原始数据或训练进程。",
    steps: [
      "在左侧导航栏切换不同功能模块；窄屏窗口下会自动变成顶部横向导航条。",
      "点击右上角「? 本页说明」（或按键盘 ? 键）随时呼出当前页面的快速说明书。",
      "几乎所有工作台卡片底部都会生成一条等效的终端 CLI 命令，点击右侧「复制」即可复用到脚本或 tmux 中。",
      "需要完整检索某个按钮或参数时，进入左侧「使用指南」并直接输入关键词过滤。"
    ],
    controls: [
      { name: "R0 / R1 ...", kind: "下拉框", meaning: "监控根目录编号。你在启动 vrk dash 时通过 --roots 传入的目录会依次编号为 R0、R1...，具体映射见「配置与安全 → 当前监控目录」。" },
      { name: "浏览", kind: "按钮", meaning: "打开安全文件/目录拾取器，只在 R0/R1... 范围内点击选择路径，无需手动输入长路径。" },
      { name: "自动 10s", kind: "开关", meaning: "勾选后每 10 秒自动刷新「总览」中的磁盘、GPU、tmux 和实验列表；查看日志或低频操作时可取消。" },
      { name: "刷新", kind: "按钮", meaning: "立即重新拉取一次「总览」状态；若当前在「训练曲线」页，也会同步重新拉取已选实验曲线。" },
      { name: "回收站", kind: "按钮", meaning: "打开回收站抽屉。所有网页删除操作都先移入对应数据根目录下的 .vrk_trash/（同盘秒移、不占系统盘），支持一键还原或二次确认彻底删除。" },
      { name: "元数据存储位置", kind: "说明", meaning: "别名、标签、备注、星标与归档/废弃状态统一保存在 ~/.config/lab532-vrk/workspace_meta.json（零侵入，不污染项目 git 仓库）。" },
      { name: "显示设置", kind: "按钮", meaning: "打开显示与布局设置抽屉，自由调整全局字号（13–20px）、界面密度（紧凑/标准/宽松）、侧边栏宽度、内容区最大宽度、左右边距与外观模式，全部自动保存在本机浏览器。" },
      { name: "折叠/展开侧边栏 (Ctrl/Cmd+B)", kind: "按钮/快捷键", meaning: "类似 VS Code 一键隐藏或展开左侧导航栏，为曲线图和 A/B 对比留出更大视野。" },
      { name: "侧边栏拖动手柄", kind: "拖动手柄", meaning: "鼠标移到侧边栏右边缘左右拖动即可无级调整宽度（180–400px），双击恢复默认 256px。" },
      { name: "外观: 自动 / 深色 / 浅色", kind: "按钮", meaning: "循环切换界面主题。默认「自动」跟随操作系统浅色/深色设置。" },
      { name: "? 本页说明", kind: "按钮", meaning: "打开右侧滑出帮助抽屉，直接显示当前所在页面的用途、步骤与每个按钮的含义。" },
      { name: "CLI 复制条", kind: "控件", meaning: "每个动作执行后会显示对应的终端命令行，点击「复制」即可用于批处理、复现或写进实验记录。" },
      { name: "全局项目筛选器", kind: "下拉框", meaning: "顶栏显示项目真实名称（如 R0 · project_a），切换后总览实验、训练曲线、HTML 列表与 A/B 树仅显示该项目。" },
      { name: "快捷键 Ctrl/Cmd+K / ? / Esc", kind: "快捷键", meaning: "Ctrl/Cmd+K 打开全局快搜面板；在非输入框状态下按 ? 打开/关闭本页帮助；按 Esc 关闭弹窗或抽屉。" }
    ],
    tips: [
      "网页端不会执行任意用户 Python 代码，也不会覆盖或删除原始数据集与 checkpoint；涉及动态加载模型、脚手架生成和打包发布的命令保留在终端运行。",
      "如果刚更新了代码或样式，直接刷新浏览器即可生效，静态资源已设为 no-store。"
    ]
  },
  {
    id: "overview",
    group: "监控与观测",
    title: "总览",
    summary: "一站式查看服务器磁盘水位、GPU 显存与利用率、活跃 tmux 会话，以及监控目录下所有正在运行或已完成的实验任务进度。",
    steps: [
      "先看页面顶部的告警横幅：只有磁盘空间不足、日志报错/停滞，或 GPU 显存占用高且持续空闲超过 60 秒时才会弹出告警。",
      "点击任意 tmux 会话标签，可在下方黑底抽屉里查看该终端最近 60 行输出，无需切回 SSH。",
      "在「实验任务」表中点击「日志」查看尾部日志，或点击「曲线」直接把该实验加入训练曲线对比。"
    ],
    controls: [
      { name: "磁盘水位卡片", kind: "状态卡", meaning: "按文件系统去重展示剩余容量与使用百分比（ok 正常 / warn 偏低 / crit 紧急）。" },
      { name: "GPU 状态卡片", kind: "状态卡", meaning: "显示 GPU 利用率、显存、温度、功耗和占用进程；自动关联 @用户、可点击 tmux:<会话> 和实验名直达输出。低利用率未满 60 秒显示「验证/防抖 Ns」，满 60 秒才触发「IDLE Ns」。" },
      { name: "Follow 3s / 日志高亮", kind: "抽屉控件", meaning: "在日志抽屉勾选 Follow 3s 可每 3 秒自动追看输出；NaN/OOM/Traceback 标红，WARN 标黄，Validation/PSNR/SSIM 标蓝。" },
      { name: "tmux 会话标签", kind: "按钮", meaning: "绿点代表有客户端 attached，灰点代表 detached 后台运行；点击即抓取最近 60 行终端内容。" },
      { name: "详情", kind: "按钮", meaning: "打开实验详情抽屉：查看 YAML/JSON 配置文件、各子目录磁盘占用明细、磁盘瘦身助手（保留 latest/best 把旧权重移入回收站）、一键记入实验账本、跳转 A/B 看图，以及安全的重命名/归档/删除。" },
      { name: "对比配置 Diff", kind: "按钮", meaning: "在实验表格左侧勾选恰好 2 个实验后点击，红绿高亮对比两者主配置文件差异。" },
      { name: "发送 Ctrl+C / 关闭会话", kind: "按钮", meaning: "在 tmux 输出抽屉中提供受保护的会话控制（需精确输入会话名确认，且拒绝操作 vrk-dash 本身）。" },
      { name: "日志", kind: "按钮", meaning: "在下方打开该实验的最新日志文件尾部（100 行），可点「刷新日志」实时追看。" },
      { name: "曲线", kind: "按钮", meaning: "将该实验加入曲线对比集合，并自动跳转到「训练曲线」页面。" }
    ],
    tips: [
      "实验列表已自动去重队列镜像日志，同一轮训练只会保留规范实验目录里的那一条记录。",
      "训练验证或保存权重时 GPU 利用率经常短暂掉到 0%，60 秒防抖就是为了避免误报。"
    ]
  },
  {
    id: "curves",
    group: "监控与观测",
    title: "训练曲线",
    summary: "在网页端叠加对比多个实验的训练 Loss 或验证指标曲线，支持平滑滤波、对数坐标和悬停对齐读数。",
    steps: [
      "在左侧「选择对比实验」中勾选一个或多个实验（可跨目录同时对比）。",
      "在右侧顶部下拉框中选择要查看的指标（例如 l_pix_rgb、psnr、niqe 等）。",
      "鼠标在曲线图上左右移动，即可看到同一 iteration 附近各实验的精确数值。"
    ],
    controls: [
      { name: "清空", kind: "按钮", meaning: "取消勾选左侧所有已选实验，快速重置对比图。" },
      { name: "指标下拉框", kind: "下拉框", meaning: "列出当前所选实验共同提取到的全部训练/验证指标名称。" },
      { name: "EMA 平滑", kind: "滑块", meaning: "指数移动平均平滑系数（0 为原始折线，越大越平滑，默认 0.60），仅影响视觉显示不改原始日志。" },
      { name: "Log Y", kind: "开关", meaning: "切换纵轴为 log10 对数刻度，适合观察 Loss 后期量级差异（会自动跳过 ≤ 0 的点）。" },
      { name: "单图 / 2 格 / 4 格", kind: "按钮", meaning: "支持 1、2 或 4 个指标同屏对比，每条曲线自动用空心圆标注 Best 极值点（loss 类越低越好，psnr/ssim 类越高越好）。" },
      { name: "Δ 基准 & 对比组预设", kind: "下拉框", meaning: "选定基准实验后图例显示相对 Best 差值；点击「保存预设」可将当前实验与指标组合存入浏览器 localStorage。" },
      { name: "重新拉取", kind: "按钮", meaning: "重新从服务器读取所选实验的最新日志数据（适合训练中更新曲线）。" }
    ],
    tips: [
      "若某个指标只存在于部分实验中，图表中只会画出包含该指标的实验曲线。"
    ]
  },
  {
    id: "html",
    group: "监控与观测",
    title: "可视化网页",
    summary: "自动汇总监控目录下生成的所有离线 HTML 检视网页（如 A/B 对比报告、QC 质检页、幻灯片等），省去逐层找文件的麻烦。",
    steps: [
      "在搜索框中输入关键词，可按网页标题或相对路径即时筛选。",
      "如果刚生成了新的 HTML 页面却没看到，点击「重新扫描」强制刷新缓存。",
      "点击行末「打开」在新标签页浏览该离线网页。"
    ],
    controls: [
      { name: "筛选标题或路径", kind: "输入框", meaning: "实时过滤表格内容（忽略大小写）。" },
      { name: "仅看入口页（折叠场景子页）", kind: "开关", meaning: "默认勾选，将同目录存在 index.html 的场景子页（如 001.html、002.html）折叠在入口页下方，点「展开 N 个场景子页」可随时查看。" },
      { name: "项目层级树 / 全展开 / 全折叠", kind: "控件", meaning: "按监控根目录与子目录层级折叠展示 HTML，记忆展开状态。" },
      { name: "重新扫描", kind: "按钮", meaning: "跳过 15 秒目录缓存，立即全量重扫所有监控根目录下的 .html 文件。" },
      { name: "打开", kind: "按钮", meaning: "通过本地服务在新标签页打开该 HTML 文件及其相对资源。" }
    ],
    tips: [
      "自动跳过工具内置模板目录和 *_assets 子目录，只展示可独立打开的入口 HTML。"
    ]
  },
  {
    id: "ab",
    group: "监控与观测",
    title: "多模态 A/B",
    summary: "无需预先生成报告，直接选取两个包含 RGB / RAW（.npz/.dng）/ Event（.npz/.h5）的目录，实时进行拉杆滑动对比、闪切对比和曝光调节。",
    steps: [
      "在 A / B 下拉框中分别选择两个目录，然后点击「配对加载」（系统按文件名或去扩展名自动配对）。",
      "在「模式: 拉杆」下，可直接按住图像任意位置或中间的 ↔ 圆形手柄左右拖动，也可以拖底部滑条。",
      "需要快速找差异时，按空格键或点「闪切 (Space)」在 A/B 之间原地切换；确认要深入排查退化样本时，点「发送到 QC 质检」。"
    ],
    controls: [
      { name: "过滤目录", kind: "输入框", meaning: "按路径关键字筛选 A/B 目录列表（列表前缀标出文件数及是否含 RAW/EVT）。" },
      { name: "重扫目录", kind: "按钮", meaning: "跳过缓存，重新扫描包含图像或 RAW/Event 文件的结果目录。" },
      { name: "配对加载", kind: "按钮", meaning: "匹配 A、B 两个目录的同名样本，并显示匹配数与各自独有文件数。" },
      { name: "导出离线分享网页", kind: "按钮", meaning: "后台调用 vrk.core.viz 把当前 A/B 配对目录打包成零外网离线 HTML（支持发给导师或同学打开），完成后自动出现在「可视化网页」中。" },
      { name: "隐藏归档/废弃", kind: "开关", meaning: "默认勾选，自动隐藏已在「文件整理」或标注中设为已归档/已废弃的目录。" },
      { name: "发送到 QC 质检", kind: "按钮", meaning: "一键把当前选中的 A、B 目录分别填入「动态质检」的 Candidate 和 Baseline 输入框并跳转。" },
      { name: "← 上一张 / 下一张 →", kind: "按钮/快捷键", meaning: "在已配对样本间切换（支持键盘 ← / → 方向键）。" },
      { name: "EV 滑块", kind: "滑块", meaning: "曝光补偿（-3.0 至 +3.0 EV，每档 2 倍亮度），用于看清暗部噪声或 RAW/HDR 细节；仅对 /api/preview 实时渲染生效。" },
      { name: "模式: 拉杆", kind: "按钮", meaning: "在「拉杆分屏」和「整图闪切」两种查看模式间切换。" },
      { name: "闪切 (Space)", kind: "按钮/快捷键", meaning: "切换为闪切模式并在 A/B 图像间原地翻转，适合用肉眼捕捉极细微伪影变化。" },
      { name: "树形选择 A / B", kind: "按钮", meaning: "打开按「项目 → 实验 → 数据集 → iter（倒序）」组织的层级树弹窗，告别百字长路径下拉框。" },
      { name: "选择 LQ 文件夹 / A vs LQ / 收藏 B 为 LQ", kind: "按钮", meaning: "专为「预测输出 vs 网络输入(LQ)」对比设计：支持任意目录浏览（含 data/）并收藏为常用 LQ 预设（存于 workspace_meta.json），自动模糊匹配如 001_200000.png ↔ 001.png / 001_lq.png。" },
      { name: "抓手平移 / Ctrl+滚轮 / 重置视图", kind: "控件", meaning: "放大（1×–6×）后可点「抓手平移」或按住 Shift 拖动查看边角细节。" },
      { name: "框选 ROI FFT / 全图 FFT", kind: "按钮", meaning: "开启「框选 ROI FFT」后在图像上拖拽矩形即可仅针对局部区域计算 2D FFT 频谱与高频能量比。" },
      { name: "残差热力图 / ×Gain", kind: "按钮", meaning: "切换为 |A - B| × Gain 的 Inferno 热力图模式；切回拉杆/闪切或按 Space 会自动关闭热力图避免遮挡。" },
      { name: "像素探针", kind: "按钮", meaning: "开启后鼠标悬停图像即可实时显示精确 (x, y)、RGB/RAW 数值与差值。" },
      { name: "2D FFT 频谱", kind: "按钮", meaning: "计算当前图像 A/B 与差异的 2D FFT 频谱（共享色阶）与高频能量比值，用于诊断摩尔纹残余和网格伪影。" },
      { name: "1× / 2× / 3×", kind: "按钮", meaning: "循环切换放大倍率。" },
      { name: "像素锐化", kind: "开关", meaning: "开启 nearest-neighbor 渲染（image-rendering: pixelated），放大后看清真实像素块与锯齿，不做双线性模糊。" },
      { name: "中间 ↔ 手柄 / 底部滑条", kind: "控件", meaning: "均可直接拖动控制 A/B 分割线位置（已禁用浏览器原生拖拽图片）。" }
    ],
    tips: [
      "对于 .npz/.npy/.dng/.h5 文件，后端会自动调用对应模态适配器渲染成 RGB 并缓存预览。"
    ]
  },
  {
    id: "queue",
    group: "监控与观测",
    title: "任务队列（单机 GPU 自动排队）",
    summary: "面向单机多卡服务器的轻量 FIFO 排班工具，基于具名 tmux 自动启动实验，支持按空闲 GPU 或前序 tmux 结束触发，并自动记录启动前 git commit + diff 快照。",
    steps: [
      "填写任务名（同步作为 tmux 会话名）、工作目录与启动命令。",
      "选择触发模式：「空闲 GPU 触发」（如 any 任意卡、≥16000 MiB、连续稳定 60 秒）或「等待前序 tmux 结束」。",
      "点击「+ 加入队列」，后台巡检线程会在条件稳定满足后自动开 tmux 启动并发送钉钉通知（若已启用）。"
    ],
    controls: [
      { name: "暂停/继续调度", kind: "按钮", meaning: "临时挂起队列派发，不影响已经在运行中的 tmux 任务。" },
      { name: "自动导出 CUDA_VISIBLE_DEVICES", kind: "开关", meaning: "启动时自动根据匹配到的 GPU 编号设置 CUDA_VISIBLE_DEVICES，绝不抢占他人的卡。" },
      { name: "启动前保存 git 快照", kind: "开关", meaning: "将命令、git HEAD、status 与 diff 写入 outputs/vrk_workbench/run_snapshots/，方便事后复现。" },
      { name: "↑ / ↓ / 取消 / 移除", kind: "按钮", meaning: "调整排队顺序、取消排队任务或从历史列表移除记录。" }
    ],
    tips: [
      "队列状态持久化在 ~/.config/lab532-vrk/queue.json，重启 vrk-dash 不会丢失排队任务。"
    ]
  },
  {
    id: "qc",
    group: "质量与数据",
    title: "动态质检",
    summary: "针对不同任务自动挖掘当前模型「表现最差 / 退化最明显」的 Top-K 样本（Worst-K / Top-Regression），无需手工维护固定坏例名单。耗时任务在后台异步运行，不阻塞页面。",
    steps: [
      "选择 Candidate 预测目录（必填）；若要做回归对比，再选 Baseline 目录；若有真值，再选 GT 目录。",
      "选择任务插件（如 denoising / demoire / super_res / hdr / raw_compress / video_restore）、模态和 Top-K 数量。",
      "点击「运行动态质检」，等待状态栏提示完成后查看聚合指标与 Worst-K 表格，并点击「打开交互式检视网页」逐张深查。"
    ],
    controls: [
      { name: "Candidate 预测目录", kind: "路径", meaning: "待评估的新方案输出目录（必须）。" },
      { name: "Baseline 对照目录", kind: "路径", meaning: "可选。填入后会计算相对 Baseline 的回归分，优先暴露「新不如旧」的退化样本。" },
      { name: "GT 参考目录", kind: "路径", meaning: "可选。填入后会启用 PSNR/SSIM 等有参考指标；留空则使用无参考异常检测。" },
      { name: "任务", kind: "下拉框", meaning: "自动从已注册任务插件读取，不同任务对应不同指标、诊断标签与特征视图。" },
      { name: "模态", kind: "下拉框", meaning: "auto 会按文件后缀自动识别；也可强制指定 rgb / raw / event / video。" },
      { name: "Top-K", kind: "数字", meaning: "最终导出到重点报告和交互网页的前 K 个最差/最退化样本数量（1–50）。" },
      { name: "EV", kind: "数字", meaning: "生成可视化预览图时的统一曝光补偿（-6 至 +6）。" },
      { name: "Candidate / Baseline 标签", kind: "输入框", meaning: "交互式检视网页里显示的方案名称。" },
      { name: "运行动态质检", kind: "按钮", meaning: "提交后台异步任务并自动轮询进度；完成后提供 qc_report.json、qc_summary.md 和检视网页入口。" }
    ],
    tips: [
      "你可以先在「多模态 A/B」里选好目录，直接点「发送到 QC 质检」省去重复选择。",
      "产物默认写入 outputs/vrk_workbench/qc_<task>_<timestamp>/，不会改动输入目录。"
    ]
  },
  {
    id: "data",
    group: "质量与数据",
    title: "血缘与账本",
    summary: "左侧「数据集血缘护照」用于防止 RAW/LSC/Bayer/曝光口径不一致导致静默训崩；右侧「实验账本」用追加式 JSONL 维护论文指标溯源并一键导出 Markdown 表格。",
    steps: [
      "护照：先选训练集目录填好 Bayer / LSC / 黑白电平，点「生成护照」写入 passport.json。",
      "口径校验：再把目标目录切换为测试集，基准选训练集的 passport.json，点「校验 / 对比口径」，红绿卡片会立即列出不匹配项。",
      "账本：指定 ledger.jsonl 路径点「加载」，填好实验名与指标（如 psnr=32.45 ssim=0.951）点「+ 新增记录」，完成后点「复制 Markdown 表」粘贴进论文或周报。"
    ],
    controls: [
      { name: "生成护照", kind: "按钮", meaning: "计算目录文件清单哈希与采样统计，并在该数据集目录下生成 passport.json。" },
      { name: "校验 / 对比口径", kind: "按钮", meaning: "验证数据集完整性；若同时填写了基准 passport.json，还会比对模态、Bayer 排列、LSC、黑白电平与曝光均值漂移。" },
      { name: "LSC", kind: "下拉框", meaning: "镜头阴影校正（Lens Shading Correction）状态：已应用 / 未应用 / 未指定，避免混用校正前后数据。" },
      { name: "黑电平 / 白电平", kind: "数字", meaning: "RAW 传感器 Black/White Level，用于归一化口径核验。" },
      { name: "漂移阈值", kind: "数字", meaning: "校验时若两套数据采样均值比例超过该倍数（默认 1.8×），会触发曝光漂移告警。" },
      { name: "加载", kind: "按钮", meaning: "读取指定 ledger.jsonl 并按任务 / Paper Ref 过滤显示（文件不存在时会提示，新增首条记录会自动创建）。" },
      { name: "复制 Markdown 表", kind: "按钮", meaning: "将当前显示的账本记录以标准 Markdown 表格格式复制到剪贴板。" },
      { name: "+ 新增记录", kind: "按钮", meaning: "向账本末尾追加一条不可覆盖的历史记录（指标使用 key=value 空格分隔）。" }
    ],
    tips: [
      "大体积项目交付打包（vrk passport pack）保留在终端运行，命令模板见「配置与安全」。"
    ]
  },
  {
    id: "files",
    group: "质量与数据",
    title: "文件整理",
    summary: "面向监控根目录（R0/R1...）的安全文件管理与归档工作区，支持新建文件夹、重命名、批量移动归档、打标签写备注、在线预览以及移入回收站。",
    steps: [
      "选择根目录并点击文件夹逐层浏览，或点击顶部面包屑快速跳转上级目录。",
      "使用类型筛选胶囊（目录/图像/HTML/配置/日志/权重）和搜索框定位散落文件。",
      "勾选多个条目后点「批量移动」归档，或点「批量移入回收站」安全清理（HTML 会自动连带配套 *_assets 目录）。"
    ],
    controls: [
      { name: "+ 新建文件夹", kind: "按钮", meaning: "在当前目录新建子文件夹（如 archive_v4）。" },
      { name: "预览", kind: "按钮", meaning: "在弹窗内预览文本/YAML/JSON/日志/图像/RAW/Event，或跳转打开 HTML。" },
      { name: "标注", kind: "按钮", meaning: "设置展示别名、星标、归类（正常/已归档/已废弃）、标签与备注，写入统一的 workspace_meta.json。" },
      { name: "重命名 / 删除", kind: "按钮", meaning: "重命名（HTML 自动同步改名 *_assets 并更新引用）或移入 .vrk_trash 回收站（运行中实验自动禁止物理操作）。" }
    ],
    tips: [
      "移动、重命名或删除目录时，系统会自动保护正在 running 的训练实验，防止误伤正在运行的任务。"
    ]
  },
  {
    id: "paper",
    group: "论文与工具",
    title: "论文工作台",
    summary: "包含 4 个独立子工具（顶部 Segmented 切换）：LaTeX 确定性静态机审、SVG/光栅框图出版体检、Markdown 一键生成离线 16:9 幻灯片、BenchCard 模型对比表。",
    steps: [
      "LaTeX 机审：选择 .tex 文件或论文目录，点「开始机审」，可用 ALL / ERROR / WARN / INFO 胶囊按钮按严重级别筛选。",
      "框图体检：选择 .svg 或位图文件（可选关联 .tex 目录做符号一致性检查），点「体检并预览」同时看图和问题表。",
      "离线幻灯片：点「填入示例模板」熟悉语法（--- 分页），改好后点「生成并打开」直接新标签预览。",
      "BenchCard 对比：选择一个或多个 JSON 文件（或目录）点「生成对比表」，一键复制 Markdown。"
    ],
    controls: [
      { name: "LaTeX 机审 · 开始机审", kind: "按钮", meaning: "检查工程术语泄露（TF32/batch_size/ckpt/snake_case）、破折号与括号密度、长句、重复 \\label、悬空 \\ref、缺失 \\cite、@source 表格数值与 bold_not_best、.log Overfull 以及可选 PDF 页数上限。" },
      { name: "LaTeX 机审 · 复制 MD 报告", kind: "按钮", meaning: "把机审结果复制为 Markdown 表格，方便发给 AI 逐条修订。" },
      { name: "LaTeX 机审 · 页数上限", kind: "数字", meaning: "可选。若环境安装了 PyMuPDF（[pdf]）且同目录有 PDF，会校验总页数是否超限。" },
      { name: "框图体检 · 体检并预览", kind: "按钮", meaning: "检查 SVG 字号是否小于最小字号、文字是否重叠、元素是否越界、留白比例是否过大，以及与 .tex 数学符号的一致性。" },
      { name: "离线幻灯片 · 填入示例模板", kind: "按钮", meaning: "自动填入包含标题、要点、表格、演讲备注的双页 Markdown 模板。" },
      { name: "离线幻灯片 · Base64 内嵌图片", kind: "开关", meaning: "勾选后将引用的本地图片编码进单个 HTML 文件，方便微信/邮件单文件发送（不依赖外网 CDN）。" },
      { name: "离线幻灯片 · 生成并打开", kind: "按钮", meaning: "将 Markdown 编译为零外网 16:9 HTML 幻灯片（支持 ←/→/Space 翻页、O 概览、点击放大与打印转 PDF）。" },
      { name: "BenchCard · 生成对比表 / 复制 Markdown", kind: "按钮", meaning: "汇总多个模型基准卡 JSON 中的 Params / MACs / Latency / FPS / VRAM 与任务指标，导出可比表格。" }
    ],
    tips: [
      "在 LaTeX 表格上方添加注释 `% @source: metrics.json` 和 `% @row: ours.psnr, ours.ssim`，即可让 texlint 自动核对论文表格数字与实验 JSON 是否一致。"
    ]
  },
  {
    id: "config",
    group: "论文与工具",
    title: "配置与安全",
    summary: "展示当前 SSH 端口转发命令、监控根目录编号映射（R0/R1...）、仓库分享前防泄密体检、适合保留在终端的 CLI 速查表及模块路线图。",
    steps: [
      "初次在本地电脑访问时，复制「SSH 本地端口转发」命令在本地终端执行，然后打开 http://127.0.0.1:8765/。",
      "在向实验室同学共享仓库前，选择仓库目录点击「扫描安全卫生」，确认 errors=0、warnings=0。"
    ],
    controls: [
      { name: "告警推送（钉钉 / Webhook）", kind: "卡片", meaning: "配置钉钉群机器人（支持加签 Secret 与自定义关键词）、飞书、企业微信、Telegram 或通用 Webhook；开启后台巡检后可在 NaN/OOM/训练完成/停滞/GPU 空转/磁盘告警/队列事件时自动推送，支持冷却防刷屏与一键测试。" },
      { name: "复制（SSH 转发）", kind: "按钮", meaning: "复制 `ssh -N -L 8765:127.0.0.1:8765 <user>@<server>` 端口转发命令。" },
      { name: "当前监控目录", kind: "列表", meaning: "展示 R0、R1... 对应的服务器实际路径，网页内所有「浏览」操作都限定在这些目录内。" },
      { name: "大文件阈值 (MB)", kind: "数字", meaning: "check-repo 扫描时会把超过该体积的文件标记出来，避免误提交数据集或权重。" },
      { name: "扫描安全卫生", kind: "按钮", meaning: "运行 check-repo，检查个人绝对路径、硬编码 IP、密钥/Token 以及超大文件。" },
      { name: "CLI 保留命令表", kind: "速查", meaning: "集中提供 `vrk new`、`vrk passport pack`、`vrk hw profile` 三个适合在终端执行的命令模板与复制按钮。" }
    ],
    tips: [
      "若要增减监控目录，在服务器终端重启 tmux 会话 `vrk-dash` 并传入新的 `--roots` 即可。"
    ]
  }
];
