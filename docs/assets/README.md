# 手册配图

五张 PNG 来自 PL1 Process 2.0.0 的合成示例输出或浏览器测试。没有真实样本图、参考 TIFF、输入文件名、实验日志或实测派生数据。

| 文件 | 内容 |
| --- | --- |
| `workspace-fit.png` | 晶粒镶嵌示例的双指数参数窗口 |
| `synthetic-intensity.png` | 合成总光子数 |
| `synthetic-lifetime.png` | 合成样本的平均寿命拟合输出 |
| `synthetic-lifetime-histogram.png` | 合成寿命概率直方图 |
| `synthetic-phasor-gates.png` | 合成样本的 FLIM 相量密度和三个门区 |

这些 PNG 供 GitHub 直接渲染和单图查阅。单文件 `../manual.html` 内已经无损嵌入配图，离线阅读不需要另存本目录。可用 `python -m pl1 examples -o out/examples` 生成原生合成数据，或运行 `python scripts/gui_smoke.py --screenshots out/gui` 在测试浏览器中重建示例界面（需 Playwright）。

- `synthetic-tiff-equivalent-phasor.png`: synthetic 64 × 42 lifetime TIFF (approximately 1 and 4 ns), 80 MHz illustrative excitation, monoexponential-equivalent phasor with A/B/C gates. Not measured.
