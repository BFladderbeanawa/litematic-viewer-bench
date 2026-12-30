# Litematic Viewer Benchmark (高压五项全能基准测试)

面向 Minecraft `.litematic` 投影查看器（如 **RaXhine**、**Blockscope**、**TuffViewer**）的高压五项全能基准测试套件。

设计目标：**保持千万级体素 / 万级实体与方块实体的真实高压**，同时针对不同渲染架构（Vulkan Compute DDA、Greedy/Culled Meshing、混合路径）设置均衡的五维压力，避免单一病理用例（如极疏大包围盒、病态 16× 实体重叠）导致某一家白嫖或单方面崩溃。

## 无窗口 PNG 生图基准

**原版 16×16 方块材质，3840×2160 透明 PNG，每轴 2× 超采（每像素 4 个采样点）。** 两家读取同一份未经修改的 Minecraft Java 1.20.1 客户端 JAR，采用正交投影、偏航 45°、仰角 30°、16 像素边距和相同场景边界。每张图独立启动进程，轮换程序和场景顺序。计时从创建进程前开始，到首次读到 PNG 末尾 `IEND` 为止，不含验图、比较和进程退出。

**30 张全部通过输出校验，但五项都没有逐像素匹配，不评等画质总名次。** 下表为三轮端到端中位数。轮廓重合率是两张中位耗时图中非透明像素的交并比（IoU），只衡量覆盖范围，不衡量颜色、光照、细节或清晰度。差异像素是任一 RGBA 通道不同的位置数。

| 场景 | Blockscope 90a2142 (ms) | TuffViewer 9a5d43c (ms) | 轮廓重合率 | 差异像素 |
|---|---:|---:|---:|---:|
| S1 | 1,083.39 | 937.33 | 99.958% | 3,401,101 |
| S2 | 2,437.37 | 975.08 | 99.942% | 3,256,180 |
| S3 | 11,918.18 | 1,132.38 | 99.824% | 3,562,813 |
| S4 | 1,585.80 | 953.78 | 99.734% | 3,307,421 |
| S5 | 1,506.90 | 908.67 | 99.982% | 3,260,244 |

[30 次原始测量、资源和图像指纹](assets/png_results.json)。从左至右 S1–S5，上排 Blockscope，下排 TuffViewer，取中位耗时对应的原图等比缩小。

![两款程序的原生 PNG 样张](assets/png_samples.png)

- **Blockscope** 使用 `render --backend auto --force-limits --supersample 2 --background transparent --json`，不启用 Greedy Mesh。15 次均为 CPU，内部尺寸 7680×4320，未报告纹理或文字缺失。
- **TuffViewer** 使用 [tuff_png](tuff_png/main.cpp) 调用查看器 `Projection` 和 [`exportPng`](https://github.com/Melationin/TuffViewer/blob/9a5d43ca03249b271d0986452ae4b30b2106754d/src/viewer_export.hpp)，匹配 [Blockscope 正交相机](https://github.com/Linvin-1233/Blockscope/blob/90a21425f30d03f004ae84864bae3ebc38e4f7de/crates/render/src/camera.rs)。15 次均为 RTX 4060 Vulkan DDA，程序生成的替代贴图层为 0。不使用内置 4×4 包。原版动画、实体图集和字体保持原资源，不强制缩成 16×16。
- 两家均保留实体和方块实体细节。TuffViewer 每轮解析 S4 的 24,576 个实体和 S5 的 12,288 块告示牌；Blockscope 不报告实体/文字缺失诊断。S2 历史投影含不存在的 `minecraft:copper_slab`，仅在生图副本中改为 `minecraft:cut_copper_slab`，两家共用该副本。原投影及下方查看器榜不变。
- 每次导出状态 `OK` 表示成功成图，不代表两家输出相同。严格比较以解码后的 RGBA 为准，不比较 PNG 压缩字节。只有五项全部完成、各程序在每项内后端和设备稳定、无内容诊断且各轮图像一致时才给出五项中位数之和。资源占用不计分。RaXhine 未发现原生 PNG 入口，不用截图代替。

### 复现生图测试

按下方快速开始安装 Python 依赖并放置 Blockscope Windows 版。使用仓库内五个投影，生图无需 `StressColors.zip`。按[上游构建说明](https://github.com/Melationin/TuffViewer/blob/9a5d43ca03249b271d0986452ae4b30b2106754d/docs/Build.md)准备 MinGW-w64、CMake、Ninja 与 Vulkan SDK（含 `glslc`、GLM、VMA，设置 `VULKAN_SDK` 环境变量）。在仓库根目录运行：

```powershell
git init tuffviewer-src-9a5d43c
git -C tuffviewer-src-9a5d43c fetch --depth=1 https://github.com/Melationin/TuffViewer.git 9a5d43ca03249b271d0986452ae4b30b2106754d
git -C tuffviewer-src-9a5d43c switch --detach FETCH_HEAD
cmake -S tuff_png -B build-tuff -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=g++ -DCMAKE_C_COMPILER=gcc
cmake --build build-tuff --target tuff_png --parallel 5
python png_bench.py --rounds 3 --client-jar "$env:APPDATA\.minecraft\versions\1.20.1\1.20.1.jar"
```

已有对应版本的源码时可省略前三行，配置时指定 `-DTUFF_SOURCE=源码目录`。`--client-jar` 指向本地 Minecraft Java 1.20.1 原版客户端文件，仓库不分发 JAR。启动前校验 SHA-256，文件不符或缺失时停止，不回退。运行结果写入 `bench_suite/png/run_*/`，包括原图、S2 副本和 `results.json`。单进程限时 180 秒，验证 PNG 结构、解码、分辨率、透明通道和非空内容。

## 独立的查看器时间榜

以下沿用之前的三轮加载和帧耗时记录，按时间重新计分，不使用上面的 PNG 成绩。

![Benchmark Comparison](assets/bench_comparison.png)

## 五项全能场景设计

| 场景 | 尺寸 / 体量 | 构成 | 核心考察维度 |
|---|---|---|---|
| **S1_HeteroCity** | `256×192×256` (12.6M 体积 / ~9.34M 块) | 4×3×4 个 64³ 相邻 region，31 种不透明方块高频交错，~25% 细碎空气孔洞 | 解码吞吐、体素遍历（打破 DDA 空砖跳空与 Greedy Mesh 合并） |
| **S2_ComplexModels** | `192×160×192` (5.9M 体积 / ~3.54M 块) | 3×2×3 个 region，~160 种复杂非立方体 blockstate（楼梯、半砖、栅栏/墙、漏斗、铁轨、红石、活板门等） | 大调色板、非立方体模型烘焙与复杂几何光栅/DDA |
| **S3_TranslucentDepth** | `192×128×192` (4.7M 体积 / ~1.75M 块) | 2×1×2 个 region，不透明框架 + 水池 + 交错染色玻璃/玻璃板，典型视线穿透 16–32 层透明界面 | 多层透明透射、体素步进深度与透明排序混合 |
| **S4_EntityLayers** | `128×96×128` (~254k 块 + **24,576 实体**) | 多层展厅建筑 + 混合合法实体（`block_display`、`armor_stand`、`item_frame`），2–4 层自然遮挡 | 万级实体 NBT 解析、网格化与叠加渲染 |
| **S5_BlockEntityMix** | `128×96×128` (~233k 块 + **24,576 BE**) | 2×1×2 个 region，12,288 个多朝向告示牌（含 10% 双面/发光）+ 12,288 个箱子/熔炉 + 非立方体装饰 | 万级方块实体解析、字体/文字绘制与批次提交 |

## 评分公式

每项满分 1000。CPU 和 GPU 使用相同公式：`得分 = 300 / (1 + 加载毫秒 / 1000) + 700 / (1 + 帧毫秒 / (1000/60))`。加载占 30%，帧耗时占 70%。加载和帧时间必须为正，成功记录必须有可识别的实际后端。超时、进程异常或触发内存保护的轮次计 0 分。

**PB、WS、显存、CPU 等资源指标只记录，不计分，缺失也不会阻止计分**。PB 为 Windows 进程峰值私有提交量，WS 为物理驻留峰值，二者不相加。专用显存按 PID 汇总各适配器，目标间隔 50 ms，可能漏掉短峰。仅在 CPU 后端至少两次有效采样且未发现该 PID、无查询错误时把无实例记为观测到 0 MiB，否则缺测记 `null`。CPU 为进程累计 CPU 时间除以进程存活时间和逻辑处理器数，按整机百分比报告。

首帧与 1% Low **只报告，不计分**：三种接口没有共同的呈现事件。1% Low 取 `1000 / 最慢 ceil(N/100) 帧的平均毫秒数`，不足 100 个有效间隔不报。不能用平均 FPS 或一张 HUD 反推帧尾。

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 准备资源包和投影

在仓库根目录运行 `python _pack.py`，生成测试所需的 `StressColors.zip`。

五个投影已放在 [bench_suite/](bench_suite/)，可以直接使用。仅在需要重新生成时运行以下命令：

```bash
mkdir -p bench_suite
python generate.py bench_suite/S1_HeteroCity.litematic 256 s1_city --height 192
python generate.py bench_suite/S2_ComplexModels.litematic 192 s2_complex --height 160
python generate.py bench_suite/S3_TranslucentDepth.litematic 192 s3_aquarium --height 128
python generate.py bench_suite/S4_EntityLayers.litematic 128 s4_entities --height 96
python generate.py bench_suite/S5_BlockEntityMix.litematic 128 s5_be_text --height 96
```

### 3. 运行基准测试

将待测查看器可执行文件放入对应目录（或在 `bench_suite.py` 顶部修改 `RXHN_EXE` / `BS_EXE` / `TUFF_EXE` 路径）。Blockscope 默认使用 **Windows x64 90a2142（PR #55 预发行版）**，将 `blockscope-90a2142-windows-x64.zip` 解压到 `blockscope-win-x64/`，使程序路径为 `blockscope-win-x64/blockscope-90a2142-windows-x64/blockscope.exe`。此构建的 `--version` 仍显示 `0.6.1`；结果的 `exe_sha256` 记录实际程序指纹，本次使用 `f6003787787b0069cc89e52d41c2bcd410454d8475f07a45a881e4d586531c27`。仓库不分发查看器。

```bash
# 默认三轮；正式对比可用五轮，单轮仅用于快速检查
python bench_suite.py
python bench_suite.py --rounds 5 --output comparison.json

# 或单独运行某一家
python bench_suite.py raxhine
python bench_suite.py blockscope
python bench_suite.py tuffviewer
```

Windows x64。完整运行写 `bench_results.json`，按查看器运行另存带名称后缀的 JSON；可用 `--output 文件名` 指定。单进程私有提交超过 8 GiB 或系统可用 RAM 低于 3 GiB 时停止。RaXhine 与 Blockscope 单进程限时 60 秒，TuffViewer 限时 45 秒。只运行自己的查看器实例，运行前关闭其他 RaXhine 窗口以免设置互相覆盖。

### 4. 采集与复核

每轮为每个查看器的每个场景重新启动进程，轮换查看器和场景的起始顺序，不清空系统缓存。默认 3 轮，共 45 组场景测试；`--rounds 1` 可单轮运行。每次启动的完整读数保留在 `runs`，先按加载和帧耗时逐轮打分，再取每个场景的分数中位数，最后对五个场景等权取算术平均。**不是先把各项指标取中位数再算分。**

图中柱高是各指标的中位数，线段为最小值至最大值。`variability` 另含样本数、中位绝对偏差（MAD）与极差占中位数的百分比。失败轮按 0 分参与分数统计，原始指标只统计成功轮；查看 `successful_runs`，避免中位数掩盖失败。未集齐指定轮数、HUD 未导入、缺少必需读数、轮间切换后端或渲染模式均不出综合分。

- **RaXhine**：`--no-limits`，S3 强制 `RXHN_RENDER_MODE=rasterized`。临时设置移动分辨率 100%、静止目标 16 spp，退出恢复；这不代表逐帧验证了采样数。内置轨道测试请求 201 帧，去掉无前序测量的首行，对其余 200 个 `interval_ms` 求均值和 1% Low。本次五项 `trace_sizes` 均为 `1920x1080`。加载从 `Opening file` 到上传完成或 DDA 首次交换，日志缺少起点时使用 mesh_ready + 上传时间。首帧从启动到收到 DDA 首次交换日志，光栅路径没有该事件。
- **Blockscope**：`--backend auto --greedy-mesh --supersample 1 --force-limits --json`，1920×1080。分成 1 + 33 + 33 + 33 次渲染，保留单进程保护。加载取四批 `parseMs + meshMs` 均值，帧时间按批次帧数加权，峰值取最大，CPU 按总存活时间归一化。首张离屏图为首批解析、构网、渲染之和，不含启动和 PNG 编码。100 次的最慢 1% 恰为四批最大渲染时间中的最大值，**不是显示帧间隔**。
- **TuffViewer**：完整模式，需要前台桌面，按本次 2560×1440 桌面、1936×1205 窗口和 F2 布局定位控件。脚本会移动鼠标并点击，运行时请勿操作；焦点或布局不符会中止。F2 设置移动 100%、静止目标 16 spp；按 D 移动 1.8 秒后截一次 F3。加载取读取 + 打包 + 上传，帧时间取该次重绘，非 `1000 / DDA FPS`，也不是多帧均值。启动时每次等待 80 ms 再采集候选画面，首帧为从启动到首次核实场景截图的上界，包含截图开销，早于画质设置。F3 不提供逐帧序列。

TuffViewer 初始状态为 `HUD_PENDING`。每次启动套件会打印独立的 `HUD directory`，其中按轮次和场景分别保存截图（如 `r02_S1_HeteroCity.png`）。复制目录中的 `template.json` 为 `verified.json`，保留截图指纹，逐张核对并填入读取、打包、上传、重绘（`frame_ms`）、DDA FPS、GPU ms、视口（`1920x1080`）和移动 spp（`1`）。仅当对应 `_first.png` 已显示投影而非进度条时，把 `first_scene_verified` 改为 `true`。

```bash
# 若只跑了 tuffviewer，导入时也加 tuffviewer；指定过 --output 时沿用同一路径
# 将 run_xxx 换成此次打印的目录名
python bench_suite.py --import-hud bench_suite/captures/run_xxx/verified.json
python plot_bench.py bench_results.json
# 不装查看器也可直接从已发布的样本重画
python plot_bench.py assets/results.json
```

Blockscope 的每轮 100 张离屏图与独立轮次不同：每批 `renderMs.mean` 是一张图的平均渲染毫秒数，按实际张数加权，`(t₁ + 33t₂ + 33t₃ + 33t₄) / 100`。解析、构网和 PNG 编码分别计时，不纳入这个均值。它的倒数表示离屏出图速率，不是交互 FPS。

## 查看器三轮实测重算：1920×1080，RTX 4060，24 个逻辑处理器

五项均分：**RaXhine 670.20 · TuffViewer 595.35 · Blockscope 322.84**。原 45 组测试中 42 组成功。RaXhine 在 S2、S4、S5 领先，TuffViewer 在 S1、S3 领先。

**Blockscope Windows 90a2142 在旧 `bench` 的 S3 三轮均触发单进程 60 秒超时**，按规则每轮计 0 分，仍占总分的五分之一。超时进程没有返回后端或完整渲染计时，原始记录仍有 CPU 和内存读数。单独诊断时，同配置 `bench --iterations 1` 返回 CPU，渲染 16,418 ms、解析 20 ms、构网 257 ms。按此速度，33 张一批会超过 60 秒；原记录未保存失败批号。原生出图使用不同命令和材质包，不用它补填这三次超时。其余四项每批均报告 `cpu`。RaXhine 全程使用 D3D12（S1–S2 为 DDA，S3–S5 为光栅化），TuffViewer 使用 Vulkan Compute DDA。

[逐轮原始记录、分批统计和逐帧间隔](assets/results.json)。各列为中位数，分数范围为三轮最低分至最高分。时间单位 ms，PB / WS / VRAM 单位 MiB，CPU 为整机百分比，1% Low 单位 FPS。星号表示离屏值；横线表示无有效读数。

| 查看器 | 场景 | 加载 | 帧耗时 | PB | WS | VRAM | CPU % | 首帧 | 1% Low | 得分 | 分数范围 | 成功轮数 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| RaXhine | S1 | 104.78 | 6.951 | 377.25 | 324.76 | 145.516 | 2.623 | 1353.49 | 139.7 | 765.53 | 764.73–767.46 | 3/3 |
| RaXhine | S2 | 66.36 | 18.473 | 386.46 | 318.39 | 148.98 | 1.254 | 1324.69 | 44.13 | 613.34 | 613.22–619.96 | 3/3 |
| RaXhine | S3 | 738.73 | 24.859 | 3817.77 | 3521.74 | 404.727 | 15.131 | — | 20.26 | 456.67 | 427.73–458.27 | 3/3 |
| RaXhine | S4 | 102.9 | 6.828 | 288.29 | 290.03 | 79.02 | 2.231 | — | 121.77 | 768.58 | 755.10–781.27 | 3/3 |
| RaXhine | S5 | 186.32 | 6.951 | 460.77 | 390.29 | 143.316 | 2.494 | — | 135.66 | 746.86 | 733.13–747.84 | 3/3 |
| TuffViewer | S1 | 54 | 6.91 | 521.63 | 374.64 | 172.336 | 1.203 | 606.86 | — | 779.47 | 758.76–782.39 | 3/3 |
| TuffViewer | S2 | 75 | 22.38 | 508.71 | 363.73 | 172.32 | 0.825 | 737.19 | — | 577.60 | 431.12–582.44 | 3/3 |
| TuffViewer | S3 | 36 | 49.42 | 509.12 | 360.42 | 176.262 | 0.944 | 701.46 | — | 466.67 | 459.63–473.63 | 3/3 |
| TuffViewer | S4 | 50 | 19.97 | 658.25 | 407.09 | 287.18 | 1.241 | 650.92 | — | 604.16 | 588.11–605.04 | 3/3 |
| TuffViewer | S5 | 64 | 26.17 | 708.7 | 453.95 | 331.059 | 1.352 | 711.5 | — | 548.85 | 532.71–555.92 | 3/3 |
| Blockscope | S1 | 224.16 | 106.577 | 1436.21 | 726.27 | 0 | 29.83 | 330.88* | 8.56* | 339.87 | 336.71–340.45 | 3/3 |
| Blockscope | S2 | 2365.76 | 373.673 | 3816.98 | 2786.75 | 0 | 35.135 | 2831.41* | 2.4* | 119.02 | 116.68–122.54 | 3/3 |
| Blockscope | S3 | — | — | — | — | — | — | — | — | 0.00 | 0.00–0.00 | 0/3 |
| Blockscope | S4 | 315.48 | 20.366 | 497.66 | 378.16 | 0 | 18.242 | 340.39* | 39.23* | 541.45 | 532.37–545.30 | 3/3 |
| Blockscope | S5 | 73.04 | 18.24 | 259.11 | 193.36 | 0 | 18.63 | 89.97* | 38.76* | 613.86 | 603.82–614.51 | 3/3 |

TuffViewer 的 S2 重绘耗时分别为 22.38、21.79、60.46 ms，中位数为 22.38 ms。第三轮读数保留在图中和原始记录中。

CPU 占用覆盖整个进程，包括 TuffViewer 的设置操作和 Blockscope 的 PNG 编码。Blockscope 的 S4 每批报告 8,192 条实体纹理缺失，S5 每批报告 12,288 条文字缺失。三种查看器的计时边界和实际绘制内容不同，得分不能视为相同画面下的交互帧率排名。

下图从上到下分别为第 1、2、3 轮，从左到右为 S1–S5。每轮上排为移动时的 F3，下排为首帧场景裁剪。

![TuffViewer F3 和首帧](assets/tuff_huds_all5.png)

## License

MIT
