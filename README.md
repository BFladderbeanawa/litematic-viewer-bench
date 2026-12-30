# Litematic Viewer Benchmark (高压五项全能基准测试)

面向 Minecraft `.litematic` 投影查看器（如 **RaXhine**、**Blockscope**、**TuffViewer**）的高压五项全能基准测试套件。

设计目标：**保持千万级体素 / 万级实体与方块实体的真实高压**，同时针对不同渲染架构（Vulkan Compute DDA、Greedy/Culled Meshing、混合路径）设置均衡的五维压力，避免单一病理用例（如极疏大包围盒、病态 16× 实体重叠）导致某一家白嫖或单方面崩溃。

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

每项满分 1000。按每个场景的实际渲染后端选择指标，`得分 = Σ[1000 × 权重 / (1 + 用量 / 参考值)] / Σ有效权重`。分子和分母只包含适用指标，参考值处得到该项一半分数。下表为归一化前的权重。

- **GPU 渲染**：CPU 占用、累计 CPU 时间和单帧 CPU 时间只记录，不计分。其余五项权重之和为 0.95，除以 0.95 后满分仍为 1000。缺少 CPU 读数不影响 GPU 得分。PB、WS 是进程内存，仍计分。
- **CPU 渲染**：六项都计分，权重和为 1。CPU 占用越低得分越高。后端未识别的成功记录不出分，不按 CPU 占用大小或 DDA 开关猜测后端。

| 成本 | 权重 | 参考值 | 口径 |
|---|---:|---:|---|
| 加载 | 22.5% | 1000 ms | 见各查看器计时边界 |
| 帧耗时 | 52.5% | 1000/60 ms | 分别为帧间隔、重绘或离屏渲染，计时边界不同 |
| PB | 5% | 1024 MiB | Windows `PeakPagefileUsage`，进程峰值私有提交量，不是实际换出量 |
| WS | 5% | 1024 MiB | `PeakWorkingSetSize`，进程物理驻留峰值，含共享页；不与 PB 相加 |
| 专用显存 | 10% | 512 MiB | `GPU Process Memory(*) / Dedicated Usage` 同 PID 各适配器求和后取观测峰值，不含共享显存 |
| CPU（仅 CPU 渲染） | 5% | 10% | `100 × (用户 + 内核 CPU 秒) / 进程存活秒 / 逻辑处理器数`，不是单帧 CPU 时间 |

每个进程退出后从保留的句柄读取内存峰值和 CPU 时间。显存目标采样间隔 50 ms，可能漏掉短峰。仅在明确为 CPU 后端、至少两次有效采样且未发现该 PID、无查询错误时，才把无实例记为观测到 0 MiB。计数器不可用或缺少必需读数记 `null`，不奖励，也不跳过缺项计算均分。超时、进程异常或内存保护触发的场景计 0 分。五项得分等权平均。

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

将待测查看器可执行文件放入对应目录（或在 `bench_suite.py` 顶部修改 `RXHN_EXE` / `BS_EXE` / `TUFF_EXE` 路径）：

```bash
# 运行全部三家
python bench_suite.py

# 或单独运行某一家
python bench_suite.py raxhine
python bench_suite.py blockscope
python bench_suite.py tuffviewer
```

Windows x64。完整运行写 `bench_results.json`，按查看器运行另存带名称后缀的 JSON；可用 `--output 文件名` 指定。单进程私有提交超过 8 GiB 或系统可用 RAM 低于 3 GiB 时停止。RaXhine 与 Blockscope 单进程限时 60 秒，TuffViewer 限时 45 秒。只运行自己的查看器实例，运行前关闭其他 RaXhine 窗口以免设置互相覆盖。

### 4. 采集与复核

- **RaXhine**：`--no-limits`，S3 强制 `RXHN_RENDER_MODE=rasterized`。临时设置移动分辨率 100%、静止目标 16 spp，退出恢复；这不代表逐帧验证了采样数。内置轨道测试请求 201 帧，去掉无前序测量的首行，对其余 200 个 `interval_ms` 求均值和 1% Low。本次五项 `trace_sizes` 均为 `1920x1080`。加载从 `Opening file` 到上传完成或 DDA 首次交换，日志缺少起点时使用 mesh_ready + 上传时间。首帧从启动到收到 DDA 首次交换日志，光栅路径没有该事件。
- **Blockscope**：`--backend auto --greedy-mesh --supersample 1 --force-limits --json`，1920×1080。分成 1 + 33 + 33 + 33 次渲染，保留单进程保护。加载取四批 `parseMs + meshMs` 均值，帧时间按批次帧数加权，峰值取最大，CPU 按总存活时间归一化。首张离屏图为首批解析、构网、渲染之和，不含启动和 PNG 编码。100 次的最慢 1% 恰为四批最大渲染时间中的最大值，**不是显示帧间隔**。
- **TuffViewer**：完整模式，需要前台桌面，按本次 2560×1440 桌面、1936×1205 窗口和 F2 布局定位控件。脚本会移动鼠标并点击，运行时请勿操作；焦点或布局不符会中止。F2 设置移动 100%、静止目标 16 spp；按 D 移动 1.8 秒后截一次 F3。加载取读取 + 打包 + 上传，帧时间取该次重绘，非 `1000 / DDA FPS`，也不是多帧均值。启动时每次等待 80 ms 再采集候选画面，首帧为从启动到首次核实场景截图的上界，包含截图开销，早于画质设置。F3 不提供逐帧序列。

TuffViewer 初始状态为 `HUD_PENDING`。复制 `bench_suite/captures/template.json` 为同目录的 `verified.json`，保留截图指纹，逐张核对同名 PNG，填入读取、打包、上传、重绘（`frame_ms`）、DDA FPS、GPU ms、视口（`1920x1080`）和移动 spp（`1`）。仅当 `_first.png` 已显示投影而非进度条时，把 `first_scene_verified` 改为 `true`。再次运行会替换截图，请先完成导入。

```bash
# 若只跑了 tuffviewer，导入时也加 tuffviewer；指定过 --output 时沿用同一路径
python bench_suite.py --import-hud bench_suite/captures/verified.json
python plot_bench.py bench_results.json
# 不装查看器也可直接从已发布的样本重画
python plot_bench.py assets/results.json
```

## 本轮实测：1920×1080，RTX 4060，24 个逻辑处理器

[原始记录、分批统计和逐帧间隔](assets/results.json)。下表时间单位 ms，PB / WS / VRAM 单位 MiB，CPU 为整机百分比，1% Low 单位 FPS。星号代表离屏值；横线代表接口无对应数据。

本表沿用原 15 组读数重新计分。RaXhine 原汇总未保留 `backend`，同配置逐场景补测均返回 D3D12（S1–S2 是 GPU DDA，S3–S5 是 GPU 光栅化）。TuffViewer 五项均为 Vulkan Compute DDA。两者 CPU 列只供观察。Blockscope 的 `auto` 是请求值，四批实际后端在五项均为 `cpu`，只有它的 CPU 占用参与本表得分。

| 查看器 | 场景 | 加载 | 帧耗时 | PB | WS | VRAM | CPU % | 首帧 | 1% Low | 得分 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| RaXhine | S1 | 101.13 | 6.951 | 392.36 | 319.65 | 145.547 | 2.901 | 1382.27 | 138.31 | 765.20 |
| RaXhine | S2 | 70.89 | 17.468 | 414.51 | 345.31 | 148.98 | 1.571 | 1318.87 | 46.39 | 649.36 |
| RaXhine | S3 | 686.72 | 23.63 | 3878.59 | 3539.9 | 404.855 | 13.377 | — | 24.75 | 450.57 |
| RaXhine | S4 | 123.21 | 6.759 | 290.94 | 288.61 | 79.012 | 1.998 | — | 140.57 | 777.28 |
| RaXhine | S5 | 171.66 | 6.952 | 450.18 | 381.21 | 143.242 | 2.062 | — | 136.62 | 749.27 |
| TuffViewer | S1 | 52 | 6.83 | 492.96 | 372.96 | 149.867 | 1.014 | 630.89 | — | 772.66 |
| TuffViewer | S2 | 70 | 54.07 | 509.25 | 363.74 | 172.301 | 0.82 | 606.68 | — | 504.30 |
| TuffViewer | S3 | 35 | 60.32 | 511.38 | 360 | 176.27 | 0.79 | 610.78 | — | 500.82 |
| TuffViewer | S4 | 48 | 19.89 | 650.87 | 399.16 | 287.168 | 0.956 | 644 | — | 615.43 |
| TuffViewer | S5 | 60 | 25.96 | 720.39 | 463.21 | 331.062 | 1.184 | 713.65 | — | 570.57 |
| Blockscope | S1 | 250.46 | 130.884 | 896.42 | 800.55 | 0 | 28.62 | 392.56* | 6.81* | 406.90 |
| Blockscope | S2 | 1654.8 | 434.606 | 3187.75 | 2864.35 | 0 | 38.177 | 2337.28* | 1.95* | 239.84 |
| Blockscope | S3 | 215 | 750.871 | 1594.68 | 1402.45 | 0 | 28.784 | 975.53* | 1.30* | 350.13 |
| Blockscope | S4 | 398.56 | 41.962 | 339.64 | 280.59 | 0 | 10.399 | 439.96* | 21.01* | 511.43 |
| Blockscope | S5 | 86.97 | 34.53 | 221.06 | 195.39 | 0 | 10.922 | 122.93* | 24.68* | 584.92 |

五项均分：**RaXhine 678.34 · TuffViewer 592.76 · Blockscope 418.64**。与此前六项统一计分的分差来自评分规则调整，不代表渲染速度变化。

注意：CPU 包括启动、等待和退出，TuffViewer 含设置操作，Blockscope 含 PNG 编码，不能看作纯渲染负载。Blockscope 五项均选择 CPU；S4 每批报告 8,192 条实体纹理缺失，S5 每批报告 12,288 条文字缺失。三种查看器的时间边界和实际绘制内容不同，这不是画面完全等价的排名。

下图从左至右为 S1–S5，上排为移动时的 F3，下排为核验首帧时的场景裁剪。

![TuffViewer F3 和首帧](assets/tuff_huds_all5.png)

## License

MIT
