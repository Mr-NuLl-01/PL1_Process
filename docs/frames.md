# 多帧采集：选中正确的那一幅

同一份原始文件里可能有几幅不同的 XY 图。PL1 打开第一帧，**不会把不同帧的光子混在一起**。想复核仪器导出的某幅结果，先找到对应的采集帧，再比较像素和寿命。

## 在工作台里操作

1. 同时选中原始 `.iss-tdflim`（或 `.tdflim`）和同名 `.set`。如果没有 SET，也可以只开原始文件，留意采集边界提示。
2. 左侧「采集帧」显示通道和当前帧号，例如「Ch 1 · 第 2 / 4 帧」。点左右箭头，或键入从 **1** 开始的帧号，按 Enter。文件信息也会注明所选帧和存储帧数。
3. 先查光强。加载同一帧、未经归一化的原设备数值 TIFF 做「参考图对照」。光强是每个像素完整微时间直方图的总和；若不一致，先核对帧号、坐标、通道、裁切和原设备的积分范围。**光强吻合不能证明寿命算法相同**。
4. 核对选点、时间合并、邻域、拟合区间和背景，再拟合当前帧。曲线、整图、直方图、相量与导出均只用当前帧。下一帧需要重新拟合，不会沿用上一帧的寿命。
5. 换帧前，先导出需保留的结果。换帧会清除上次的整图拟合、参考图和附加图层；已有这些结果时会询问确认。选点或区域会保留。采集边界一致且参数有效时沿用设置，自动峰位会重新计算；试用的未核实边界不沿用。固定暗计数或手动时间窗是否适合新帧，需自己核对。

大文件切换时，软件会流式校验整个计数区的 ZIP CRC，只读入所选平面供分析。没有拆分原件，也没有把多帧数据复制成多份文件。校验完毕前以界面正式显示的帧号为准。通过路径加载时，不要在另一个程序里替换源文件或 SET。

## 同一帧在界面、脚本和导出里的编号

以下假设示例文件至少有两帧。命令行 `inspect` 和 `run` 都接受 `--frame`，从 **1** 开始，省略时选首帧。不同帧请输出到不同目录。

```powershell
python -m pl1 inspect ".\stack.iss-tdflim" --frame 2
python -m pl1 run ".\stack.iss-tdflim" --frame 2 --backend cpu -o ".\result_frame2"
```

Python 与工作台 API 从 **0** 开始。以下代码读取的同样是第二帧：

```python
from pl1.reader import load_dataset
ds = load_dataset("stack.iss-tdflim", frame=1)
print(ds.metadata["frame"] + 1, "/", ds.metadata["frame_count"])
print(ds.counts.shape)        # C, Y, X, H；没有拼接进其他帧
intensity = ds.intensity(0)  # 第一个通道的二维光强
```

- 工作台下载文件名里的 `frame2` 指第二帧。矩阵 CSV 不加说明行，便于原样读回；请保留文件名或完整包中的 `analysis.json`。
- 多帧来源的 `analysis.json`、单点包 `trace.json`、数值 TIFF 描述字段、曲线及参数 CSV 中，`frame_index_0based=1` 指第二帧。`frame_count` 是存储帧总数。
- 相量数据 CSV、SVG 元数据沿用通道和时刻的界面编号惯例，使用 `frame_1based=2`、`frame_count`。单页 TIFF 重新打开时仍是静态图，不会恢复原始帧序列。

## 支持范围

只接受明确标注 XY、单时刻、单通道的 v1 多帧原始数据。F 是 `Dimensions/FrameCount` 声明的存储顺序；不根据 `StackTop` 和 `StackBottom` 猜 F 是哪个 Z 高度，也不把它解释成等间隔时间。`IntegratedFrameCount` 描述采集时的积分，与可选帧数是两回事。时间序列仍按 `--series` 选取，`--frame` 不替代它。v2 多帧、帧与多通道或多时刻叠加、非 XY 或未确认的附加维度均拒绝导入。

见 [原始数据布局与上限](format.md) 与 [采集参数和轴定义](acquisition.md)。开发自检：`python -m pytest -q tests/test_frames.py`、`python scripts/gui_frames_v23.py`（需 Playwright 和 Chromium），两者均只构造合成数据。
