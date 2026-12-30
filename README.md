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

每项满分 1000，五项取算术平均（超时/失败计 0 分）：

$$
S_{\text{load}} = \frac{1000}{1 + \text{load\_ms} / 1000}, \quad
S_{\text{frame}} = \frac{1000}{1 + \text{frame\_ms} / 16.6667}
$$

$$
\text{Score} = 0.30 \cdot S_{\text{load}} + 0.70 \cdot S_{\text{frame}}
$$

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 生成五项全能高压投影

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

- **RaXhine**：`1920×1080`，`ddaMotionPercent=100`，`ddaSamples=16`，`--no-limits` + 内置 `RXHN_BENCH_FILE` 采集（`S3_TranslucentDepth` 使用 `RXHN_RENDER_MODE=rasterized`）。
- **Blockscope**：`1920×1080`，`--backend auto --greedy-mesh --supersample 1 --force-limits --json` 采集。
- **TuffViewer**：窗口内视口 `1894×1080`（100% 移动分辨率、静止采样 16 spp），使用 `F3` 调试面板零干扰读取内置 `读取/打包/上传` 与 `重绘 ms`（如下方实测截图）。

## 1920×1080 实测成绩（RTX 4060）

| 场景 | RaXhine (加载 / 帧时间 / 得分) | TuffViewer (加载 / 帧时间 / 得分) | Blockscope (加载 / 帧时间 / 得分) |
|---|---|---|---|
| **S1_HeteroCity** | 168.40 ms / **6.95 ms** / 750.76 | **52.00 ms** / 7.66 ms / **764.75** | 276.94 ms / 142.49 ms / 308.24 |
| **S2_ComplexModels** | 102.34 ms / **20.84 ms** / 583.20 | **75.00 ms** / 21.43 ms / **585.31** | 1793.99 ms / 474.65 ms / 131.12 |
| **S3_TranslucentDepth** | 1046.60 ms / **48.10 ms** / 326.72 | **35.00 ms** / 57.20 ms / **447.80** | 215.40 ms / 762.04 ms / 261.81 |
| **S4_EntityLayers** | 185.55 ms / **6.93 ms** / **747.47** | **50.00 ms** / 21.28 ms / 593.16 | 389.96 ms / 42.22 ms / 413.95 |
| **S5_BlockEntityMix** | 224.28 ms / **6.88 ms** / **740.51** | **59.00 ms** / 16.48 ms / 635.26 | 86.55 ms / 35.82 ms / 498.38 |
| **5 场景均分** | **629.73** | **605.26** | **322.70** |

![TuffViewer F3 HUD](assets/tuff_huds_all5.png)

## License

MIT
