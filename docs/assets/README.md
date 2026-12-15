# 手册配图

这里的十三张 PNG 均来自程序化合成样本，不含任何原始测量或派生数据。`python scripts/gui_smoke.py --screenshots out/gui` 会在本机 Chromium 中重建 2.3 工作台截图；`python -m pl1 examples -o out/examples` 可生成 Helix 和 Mosaic 两套合成扫描及真值。

| 文件 | 场景或截图来源 |
| --- | --- |
| `workspace-overview.png` | 双通道合成晶粒样本，`04-dual.png` |
| `workspace-fit.png` | 晶粒样本的双指数参数，`05-components.png` |
| `synthetic-model-selection.png` | 同窗比较 1–3 阶，`model/01-model-comparison.png` |
| `synthetic-missing-component.png` | 没有选用第三项与全模型无效，`model/02-missing-term.png` |
| `synthetic-intensity.png` | 合成总光子数图 |
| `synthetic-lifetime.png` | 合成平均寿命图 |
| `synthetic-lifetime-histogram.png` | 合成寿命概率直方图 |
| `synthetic-phasor-gates.png` | 原始时间道的未校准投影与圈选，`07-phasor.png` |
| `synthetic-tiff-equivalent-phasor.png` | 合成寿命 TIFF 单指数换算，示例频率 80 MHz，`09b-equivalent.png` |
| `synthetic-frames.png` | 采集帧选择，`frames/01-frame-map.png` |
| `synthetic-txt-histogram.png` | 分布与地图叠图，`text/02-map.png` |
| `synthetic-txt-refit.png` | 单条 Measured 复拟，`text/03-refit.png` |
| `synthetic-protocol.png` | 独立选窗和敏感性，`protocol/protocol-synthetic.png` |

`../manual.html` 在源码中使用相对路径，请与本目录一起保留。便携发行包会自动把这些图嵌入 HTML，支持单文件阅读。示例参数用于展示操作，不是建议用于实际仪器的激发频率或时间门。
