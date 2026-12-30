# Litematic Viewer Benchmark (高压五项全能基准测试)

面向 Minecraft `.litematic` 投影查看器（如 **RaXhine**、**Blockscope**、**TuffViewer**）的高压五项全能基准测试套件。

设计目标：**保持千万级体素 / 万级实体与方块实体的真实高压**，同时针对不同渲染架构（Vulkan Compute DDA、Greedy/Culled Meshing、混合路径）设置均衡的五维压力，避免单一病理用例（如极疏大包围盒、病态 16× 实体重叠）导致某一家白嫖或单方面崩溃。

## Heavy 五项

[五个 `_Heavy.litematic` 文件](bench_suite/)与原版并存。S1 扩为 320×256×320；S2 增加多部件模型，填充率升至 72%；S3 透明层间距从 6 格缩到 4 格；S4 增至 49,152 个实体；S5 包含 24,576 块告示牌和等量箱子/熔炉，并增加双面发光文字。可用 `python generate.py bench_suite --heavy-suite` 重新生成。默认不带 `--heavy` 仍使用原版。

**查看器单轮**：1920×1080，15/15 项通过。[原始记录](assets/heavy_results.json) · [对比图](assets/heavy_comparison.png)。RaXhine 661.29、TuffViewer v0.1.4 536.75、Blockscope **发布版 v0.6.1** 137.98。该榜与下面的生图测试使用不同的 Blockscope 构建和计时边界。另附[原版三轮 Tuff 原生采集与历史 HUD 比较](assets/full_tuff_v014_native_3r.json)，其中仅新增的 Tuff 项为重测。

## 无窗口 PNG 生图基准

**原版 16×16 方块材质，3840×2160 透明 PNG，每轴 2× 超采（每像素 4 个采样点）。** 两家读取同一份未经修改的 Minecraft Java 1.20.1 客户端 JAR，采用正交投影、偏航 45°、仰角 30°、16 像素边距和相同场景边界。每张图独立启动进程，轮换程序和场景顺序。计时从创建进程前开始，到首次读到 PNG 末尾 `IEND` 为止，不含验图、比较和进程退出。

### Heavy：TuffViewer 与 Blockscope 主分支构建

[原始记录与指纹](assets/heavy_png_results.json) · [Blockscope d86b856](https://github.com/Linvin-1233/Blockscope/commit/d86b85670f3075ce91c213172c90e8f9e56ca771) · [TuffViewer 3f57ed1](https://github.com/Melationin/TuffViewer/commit/3f57ed17ddc9ef08218b9ba21c09d2a8d53027fd)。下表为三轮中位数。Blockscope 使用 `auto`、未启用 Greedy Mesh，实际为 CPU；TuffViewer 使用 RTX 4060 Vulkan，调用 `Renderer::exportPng`，独立管线缓存仅在本套测试内复用。

| Heavy | TuffViewer (ms) | Blockscope (ms) | 轮廓 IoU |
|---|---:|---:|---:|
| S1 | 868.58 | 902.50 | 99.983% |
| S2 | 899.07 | 1,905.52 | 99.946% |
| S3 | 925.86 | 4,708.46 | 99.839% |
| S4 | 899.89 | 1,420.43 | 99.020% |
| S5 | 1,421.88 | 3,058.03 | 99.978% |

30 张均通过校验，无内容诊断。五项的解码 RGBA 均不同，所以只比较各自的端到端耗时，不给等画质总排名。下图取中位耗时样张，裁掉左右透明边距，上排 Blockscope，下排 TuffViewer。

![Heavy 生图样张](assets/heavy_png_samples.png)

### 原版场景历史记录（90a2142 与 9a5d43c）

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

按下方快速开始安装 Python 依赖，准备 MinGW-w64、CMake、Ninja 与 Vulkan SDK（含 `glslc`、GLM、VMA，设置 `VULKAN_SDK`）。生图无需 `StressColors.zip`。本次使用 [Windows CI 的 blockscope-msi](https://github.com/Linvin-1233/Blockscope/actions/runs/52797875008)，将其中的程序放到 `blockscope-win-x64/d86b856/blockscope.exe`。此程序仍自报 0.6.1，请核对 SHA-256 为 `9bce98b7de8e278edbc55b077ae00463d3d109c19316adb029fb0e5e6220988a`，并非发布版。`--blockscope-commit` 记录指定的源码版本，不会下载或切换程序。

```powershell
git init tuffviewer-src-3f57ed1
git -C tuffviewer-src-3f57ed1 fetch --depth=1 https://github.com/Melationin/TuffViewer.git 3f57ed17ddc9ef08218b9ba21c09d2a8d53027fd
git -C tuffviewer-src-3f57ed1 switch --detach FETCH_HEAD
cmake -S tuff_png -B build-tuff-v014 -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=g++ -DCMAKE_C_COMPILER=gcc
cmake --build build-tuff-v014 --target tuff_png --parallel 5
Get-FileHash blockscope-win-x64/d86b856/blockscope.exe -Algorithm SHA256
python png_bench.py --heavy --rounds 3 --client-jar tuff-deps/1.20.1.jar --blockscope-exe blockscope-win-x64/d86b856/blockscope.exe --blockscope-commit d86b85670f3075ce91c213172c90e8f9e56ca771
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

将 RaXhine 放在 `rxhn-win-x64/rxhn.exe`，[Blockscope v0.6.1](https://github.com/Linvin-1233/Blockscope/releases/tag/v0.6.1) 放在 `blockscope-win-x64/blockscope-v0.6.1-x86_64-pc-windows-msvc/blockscope.exe`，原版客户端放在 `tuff-deps/1.20.1.jar`。按上方生图步骤准备 TuffViewer v0.1.4 源码和工具链，单独编译交互测试版，不使用 PNG 导出程序代替。仓库不分发查看器或客户端。

```powershell
cmake -S tuff_interactive -B build-tuff-interactive -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=g++ -DCMAKE_C_COMPILER=gcc
cmake --build build-tuff-interactive --target tuff_viewer --parallel 5
python bench_suite.py --heavy --rounds 1
python plot_bench.py bench_results_heavy.json --output heavy.png
```

```bash
# 默认三轮；正式对比可用五轮，单轮仅用于快速检查
python bench_suite.py
python bench_suite.py --rounds 5 --output comparison.json

# 或单独运行某一家
python bench_suite.py raxhine
python bench_suite.py blockscope
python bench_suite.py tuffviewer
```

Windows x64。完整运行写 `bench_results.json`，Heavy 写 `bench_results_heavy.json`，按查看器运行另存带名称后缀的 JSON；可用 `--output 文件名` 指定。单进程私有提交超过 8 GiB 或系统可用 RAM 低于 3 GiB 时停止。查看器单进程限时 60 秒。运行前关闭其他 RaXhine 窗口以免设置互相覆盖。

### 4. 采集与复核

每轮为每个查看器的每个场景重新启动进程，轮换查看器和场景的起始顺序，不清空系统缓存。默认 3 轮，共 45 组场景测试；`--rounds 1` 可单轮运行。每次启动的完整读数保留在 `runs`，先按加载和帧耗时逐轮打分，再取每个场景的分数中位数，最后对五个场景等权取算术平均。**不是先把各项指标取中位数再算分。**

图中柱高是各指标的中位数，线段为最小值至最大值。`variability` 另含样本数、中位绝对偏差（MAD）与极差占中位数的百分比。失败轮按 0 分参与分数统计，原始指标只统计成功轮；查看 `successful_runs`，避免中位数掩盖失败。未集齐指定轮数、HUD 未导入、缺少必需读数、轮间切换后端或渲染模式均不出综合分。

- **RaXhine**：`--no-limits`，S3 强制 `RXHN_RENDER_MODE=rasterized`。临时设置移动分辨率 100%、静止目标 16 spp，退出恢复；这不代表逐帧验证了采样数。内置轨道测试请求 201 帧，去掉无前序测量的首行，对其余 200 个 `interval_ms` 求均值和 1% Low。本次五项 `trace_sizes` 均为 `1920x1080`。加载从 `Opening file` 到上传完成或 DDA 首次交换，日志缺少起点时使用 mesh_ready + 上传时间。首帧从启动到收到 DDA 首次交换日志，光栅路径没有该事件。
- **Blockscope**：`--backend auto --greedy-mesh --supersample 1 --force-limits --json`，1920×1080。Heavy 额外加载原版客户端补齐材质和字体。先单独渲染一张，再按前一批耗时动态分批（每批最多 33 张），每轮共 100 张。加载取各批 `parseMs + meshMs` 均值；帧耗时按批次张数加权，不含解析、构网和 PNG 编码。1% Low 按最慢一张计算，不是交互帧率。
- **TuffViewer**：Vulkan、1920×1080、运动 1 spp。测试版自动记录 200 次轨道重绘，不再读取 F3 截图。加载取读取、打包与上传之和；使用重绘均值计分，单独记录呈现间隔和首帧。`--import-hud` 仅用于历史截图。

### 5. VS Code 性能分析

通过“运行任务”选择 RaXhine、Tuff 或 Blockscope 的 `profile` 任务，再选普通或 Heavy 场景。结果位于 `bench_suite/profile/`，不参与计分。Tuff 分析构建使用 `build-tools/bin/ninja.exe` 与 `tuff-deps/SDK` 下的 Vulkan SDK。WPR 任务需要管理员权限；普通帧分析不需要。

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
