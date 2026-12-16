# 从数值图到可复核的结果

想比较两个样品的寿命，请用相同的通道、拟合门、模型、空间半径和显示范围，先对照有效像素与状态图，再比较数值。**不能用两张分别自动拉伸或归一化的 PNG 来判断哪个样品绝对寿命更长。** 拟合量定义见 [拟合说明](fitting.md)，采集与像素结构见 [格式说明](format.md)。

## 选择文件

| 目的 | 格式 | 具体约定 |
|---|---|---|
| 在 Fiji/ImageJ 等工具继续计算 | TIFF | 单页单通道 IEEE float32，原始行列、无调色、无压缩。无法表示的值（溢出或非零下溢为零）会阻止导出。超过 2²⁴ 的整数不保证逐个精确，请保留 CSV。|
| 在 Python、Origin 或表格工具复算 | CSV | 逗号分隔的二维数值矩阵，无表头、无额外索引。未归一化的整数直接输出十进制整数；浮点数保留 17 位有效数字。表格软件本身可能限制有效位数。|
| 用于图版或记录当前显示 | PNG | 带标尺、单位、色条和超量程计数的展示图。最近邻缩放，不跨像素插值；每个颜色仅代表一个显示区间。|
| 对照像素分布 | 直方图 CSV | 列为 `left,right,count`，数值区间左闭右开，最后一区间也包含右端点。计数对象是**像素**，不是光子数。|

工作台单图导出按当前归一化开关生成，文件名带 `_norm` 表示已归一化。**整包导出的 TIFF、CSV 矩阵与配套直方图始终保留未归一化的数值**；PNG 可随视图归一化或裁剪色阶。建议同时保留 `analysis.json`（参数、状态含义等）与 `SHA256SUMS.txt`。数值矩阵 CSV 本身不含单位、掩膜来源或采集元数据。Python 接口直接指定同名输出时，会在成功写完临时文件后才替换目标文件。

- **坐标：** 数组为 `[y, x]`，左上角是 `[0, 0]`，先行后列，向右为 x 正向，向下为 y 正向。PNG 的轴以首像素中心为原点，不是载物台绝对坐标。已知步长 `[dx, dy]`（µm/px）时按物理宽高比显示，坐标为 `x·dx, y·dy`，TIFF 的 X/YResolution 为 `10000/dx, 10000/dy` 像素/厘米。未知时 PNG 标 px，TIFF 不虚构物理单位。
- **空值：** 无法重建的寿命、掩码排除和非有限输入在数值图中均为 NaN，PNG 以浅灰棋盘格标示；零个光子本身仍是有效的强度零值。不能把 NaN 换成寿命 0。区分失败原因应读 `status`，其中 0 表示有效；`valid` 掩码则是 1 表示有效。
- **归一化：** 在单张图全部有效像素上取 `(x−min)/(max−min)`；不是按行或通道间联合计算，也不使用色条上下限。常数图有效位置记 0，空图全部为 NaN。统计量基于有效像素，标准差使用总体定义；空图统计为 null，直方图在 [0,1] 提供空区间。
- **显示：** 一般连续量的自动色阶取 P01–P99，退化时回退到最小–最大值，常数时给出包含该值的非零区间。归一化 PNG 默认取 [0,1]。低于/高于上下限的像素只在 PNG 中显示为端点色，图下给出数量，直方图不随色条截断。类别图采用离散码、标签与像素数，不将状态视为连续物理量。
- **溯源：** Pillow 可用 `json.loads(im.tag_v2[270])` 读取 TIFF 的 ImageDescription，或 `json.loads(im.info["PL1"])` 读取 PNG 的附加信息。后者包括色板、色条范围、超限数与图像区域 `[left, top, width, height]`。这些字段不是原厂元数据。导出内容仍可能含真实测量值，请自行决定是否分享。

## 色板和可复算示例

优先使用亮度单调的 Viridis、Inferno、Magma、Cividis 或灰阶；比较有符号差值可使用 `balance` 配合关于零对称的上下限。Turbo、光谱与绿黑黄红可用于快速目视，颜色明暗不保证按数值递增。这里的命名色板是少量控制点的近似，非原厂色表或第三方逐点复制。界面与 PNG 共用 `color_lut` 生成的 256 级 RGB 表，归一化后用 `floor(255·clip(f,0,1)+0.5)` 索引。色表设计参考 [BIDS 的连续色表](https://github.com/BIDS/colormap/blob/master/colormaps.py)。

```python
from pathlib import Path
import json
import numpy as np
from PIL import Image
from pl1.exports import export_array, export_histogram, histogram

out = Path("result")
a = np.array([[0.6, 2.8, 3.5], [1.4, np.nan, 5.1]])
params = dict(units="ns", label="Lifetime", pixel_size_um=(0.5, 0.4))
export_array(out / "tau.tif", a, **params)
export_array(out / "tau.csv", a, **params)
export_array(out / "tau.png", a, **params, cmap="inferno", vmin=0, vmax=4)
export_array(out / "tau_norm.csv", a, normalize=True)
export_histogram(out / "tau_histogram.csv", histogram(a, bins=32))
with Image.open(out / "tau.tif") as im:
    assert json.loads(im.tag_v2[270])["valid_count"] == 5
    np.testing.assert_equal(np.asarray(im), a.astype(np.float32))
assert np.loadtxt(out / "tau.csv", delimiter=",")[1, 2] == 5.1  # 未被色条 4 截断
```

## 实验性：不拟合也能提取的时间信息

这一组只使用当前通道的**全时窗原生直方图**，不跟随拟合时间门、时间合并或空间邻域。记每个像素各道计数为 `nᵢ`、道中心为 `tᵢ`（ns），权重 `wᵢ=nᵢ/Σnᵢ`。总计数为零、有负数或非有限数时，该像素的四个输出均为 NaN。

- `mean_arrival = Σ wᵢ tᵢ`，`arrival_std = √Σ wᵢ(tᵢ−mean_arrival)²`，分别度量平均到达时间和时间分布宽度，单位 ns。
- `phasor_g + i·phasor_s = Σ wᵢ exp(+2πi tᵢ/T)`，为无量纲的一阶傅里叶坐标。默认 `T = 道数 × 原生道宽`，不是由宏时钟猜测的激光周期。Python 接口可显式传入周期：`derived_maps(ds.time_ns + ds.bin_ns/2, ds.counts[0], period_ns=T)`。非均匀道中心必须给出周期。
- 用同一采集窗口检查空间异质性时，可用 G/S 对照计数图，查看差异是来自计数多少还是时间分布形状。时间零点移动会旋转相量；背景、IRF、门截断和通道延迟也会影响这些量。没有做响应校正和标准样品标定，**不能把它们当作校正后的绝对寿命、组分比例或材料判别**。方法背景：[Digman 等，Biophysical Journal 94, L14–L16 (2008)](https://doi.org/10.1529/biophysj.107.120154)。


### 2.0：图件与曲线不混同数值表

[图件设置](figures.md)可单独给出 SVG、PNG 与色条；标尺是已知或手工填写的图像空间标定，不从打印 DPI 推算。绘图裁切、轴范围和色条均不影响数字表。直方图 2.0 允许单独归一化 X、按范围内像素计算概率或密度并记录排除量。整图像素的数据包包含独立的参数表、曲线及来源 JSON。地图依旧保存失败像素为 NaN。

## 2.1：从导出反查起点和背景

- 自动门的完整分析包有 `gate_start` 和 `peak_bin` 两个数值图层。索引为原生道，从 0 起算；无法定位时保留 NaN，绝不把漏检当成 0 道起点。分析级 `parameters.start` 在自动模式下只是名义值，实际逐点结果以数值图或所选像素的快照为准。手动模式的 `parameters.start` 为全图共用起点。
- 单点 ZIP 含 `trace.csv`、`parameters.csv` 和 `trace.json`。无论显示为对数、逐道、概览均值还是局部放大，曲线 CSV 始终包括所有原生道。每组首行的 `group_background_counts` 按实际组宽乘以合计背景；`in_background_window` 区分独立参考观测，`reference_expected_native_counts` 是该段估计的每道常数期望。留空为不适用，0 为真实数值。
- `gate_check` 保存局部定位峰、全图峰、T₂ 之前的实测最高道、名义与实际起点、是否早于定位峰；`background_check` 保存空间支持、原生/分组零计数、末段三个子窗口的实测和预期、参考暗窗。状态 0 仅为数值通过，并不表示所有分量均可辨认。
- 逐点起点的改变会改变多指数的首道振幅及报告权重。跨像素比较时，宜同时导出起点图、状态图及用适当共用门重算的对照，不要只比较两幅自动范围不同的色图。

## 2.2：候选阶数、失败原因与末组

- 拟合设置记录 `model_choice`（`strict` 或 `bic`）、最高阶 `components` 及是否试用全零末端 `occupied_stop`。双、三指数的 `used_components` 为实际采用阶数，0 代表无有效解；`max_relative_se` 是采用的各项 τ 标准误与 τ 比值的最大值，缺失或失败留空。
- 同窗择优还给出各阶 `bic_1` 至 `bic_K`、`bic_gap`（次优减最优）和各阶筛查。`requested_status` 是最高阶自身状态，低阶保留 `status_1` 等。`status` 是最终结果状态。可以出现 `status=0` 且 `requested_status≠0`，表示最高阶不可用但低阶可用，不是三阶拟合通过。
- 高阶图空白时先看 `used_components`。有效低阶解未采用的项始终留空。未通过筛查的候选默认也留空，只有明确纳入时才导出其参数值。数据文件不写入界面用于区分两种状态的底色。未采用的分量不进入归一化、平均寿命及分布统计。
- 曲线的 `background_check` 在可用时返回拟合窗中**最后一个原生道**的总期望、扣除常背景后的信号及其占总期望的比例。它不是最后一个合并组的总计数。末组可能较短，不能用完整组宽去换算它的背景。取数以 `trace.csv` 的实际组范围为准。
- 独立[相量工作台](Phasor.md)的原始计数投影、参考校正及寿命 TIFF 换算按其自己的 CSV 或图版导出，记录时间基准与来源。主图快捷 G/S 固定为 t₀=0、记录跨度、全窗、无校正。点击「同步快捷 G/S」可复现它，不应直接与峰对齐或参考校正后的相量逐点相减。

## 2.3：跨采集帧与对照

- 原生多帧数据的完整导出记录当前帧。GUI、命令行帧号从 1 开始，Python 和结果索引从 0 开始；时刻与帧是不同的轴。导出前核对文件信息和光强。详见 [多帧](frames.md)。
- 原始衰减拟合包包含 `fit_recipe.json`。另存原始文件和 SET；配方只保存道数、道宽和求解设置，不存帧号、选点、通道或计算后端。浏览器「选窗与对照」可以直接读取。单点与整图设置、参数、有效性仍以各自 JSON 为准。
- 实测加权模式增加 `wls_reduced`。固定整组窗口下可另算 `tau_export_int`、`tau_export_se` 和 `origin_decades`。这些 [对照量](protocol.md) 不取代普通图层，导出后仍需查看状态和外推敏感性。
- [TXT 独立窗口](TXT.md) 的 SVG、PNG 是当前视图，CSV 与 JSON 保留整张表的数字。原始表格不会作为逐像素拟合输入，地图对照不会反向调整参数。

## 2.9 引擎与着色

“标出拟合不良点”只叠加统一颜色，独立于统计筛选。导出时数值 CSV、TIFF 保持所选纳入口径。ISS 返回的原始参数、分组模型和残差请参阅[引擎说明](engines.md)。

## 异常候选

- `valid`、`status`、`converged`、`used_components` 保留原判据和含义。只看寿命是否有限不足以判断有效性。
- `candidate_mask` 表示状态 4 或 5 中可安全重建的原阶数候选，`candidate_included` 表示本次参数图是否已纳入该候选。`last_iteration_mask` 单独标出未收敛末次迭代，属于可回放候选的子集。无解为 valid 和 candidate_mask 均为 0。全固定评估无迭代过程。
- 2.9 桌面新地图默认包含可回放候选。命令行纯数值处理为兼容旧流程默认排除，使用 --include-candidates 明确纳入。纳入后显示 Tau、Amplitude、两种平均寿命、Alpha、Fraction、窗内贡献、常背景与拟合偏差；标准误、选阶与有效性不扩展。点回放和点导出始终可以检查异常候选。地图导出请同时保存有效掩膜、原状态和上述三张标记图，或直接保存完整分析包。
- 完整包的 analysis.json 中 fit.candidate_policy 记录统计口径。有候选记录时另附 candidate_diagnostics.csv，保留分量异常及近重合对。单独导出的含候选参数图文件名带 with_candidates，数值矩阵保持原网格。使用 run 或 batch 时可显式指定 `--include-candidates`。若没有有效解，原命令失败状态仍保留。
- 两个背景显示选项分别控制工作台和科研绘图。隐藏线条不会扣除背景。CSV 保留每道原观测与拟合背景，异常候选的标准误留空。
