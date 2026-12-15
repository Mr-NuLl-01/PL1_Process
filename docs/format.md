# ISS 时间域寿命数据：文件、坐标和合成样例

## 先分清三个对象

- **原始直方图**：本软件读的是 VistaVision 的 `.iss-tdflim` 或同结构的 `.tdflim`。每个像素、每个探测通道都有一条微时间光子计数曲线，可重新选择时间窗并拟合。它不是逐个光子的宏时间事件列表。
- **采集参数**：`.set` 是独立的 Becker & Hickl 设置记录，不含这些逐点曲线。程序可通过同目录、同名文件配对；选择 SET 打开时也会反查原始文件。若两个原始扩展名同时存在，直接选定原始文件，不靠猜测配对。
- **结果图层**：数值 TIFF、CSV 表格与带坐标和色标的 PNG 是三种不同的输出。只有数值图适合逐像素定量比对。不能从一张强度图或寿命图恢复原始 TRPL。带颜色的 PNG 更不能替代原始数据。

## 读数协议

[ISS 对 VistaVision 的说明](https://iss.com/software/vistavision)区分了时间域、频域和实验设置。本项目只支持上面列出的时间域容器，不把 `.spc`、`.sdt`、`.ifli`、泛用 ZIP 或其他厂商格式猜作同类文件。

`pl1/reader.py` 使用标准库 `zipfile`、XML 和 NumPy，直接读取指定成员，不向磁盘展开文件。下面描述的是独立实现支持的**子集**，不是厂商完整或认证的协议。版本布局与 [lfdfiles · VistaTdflim](https://www.cgohlke.com/docs/lfdfiles/#lfdfiles.VistaTdflim) 的说明相符。

| 成员与字段 | 解释 |
| --- | --- |
| `dataProps/Core.xml` → `DataType` | 必须是 `TDFlimData`。 |
| `FileVersion/iVersionNumber` | 缺少整个 `FileVersion` 节点按版本 1 解释；明确的 1、2 可读。 |
| `Dimensions` | `TimeSeriesCount` = T、`ChannelCount` = C、`FrameCount` = F（未提供时为 1）、`FrameHeight` = Y、`FrameWidth` = X。 |
| `PhotonCountingSettings` | `AdcResolution` = H（时间道总数），`TacTimeRange` = R（ns）。`MacroTimeClockFrequency` 只作元数据，不代替 ADC 时间标尺，不直接当成激光重复频率。 |
| `ChannelIds/ChannelId` | 依次对应存储顺序，缺省为 0 至 C−1。界面按编号加 1 显示；CLI 的 `--channel` 则是**存储次序**，从 1 开始。 |
| `data/PrimaryDecayData.bin` | 小端，时间道变化最快，其次 X、Y；普通记录外层依次为 C、T，多帧子集外层仅 F（C = T = 1）。无转置、无上下翻转、无跨通道求和。 |

**v1**：每个像素含 H 个无符号 16 位数。数据块应恰好是 `2 × T × C × F × Y × X × H` 字节。此版本没有可直接提取的寿命尾字。F > 1 只接受明确声明 XY、T = C = 1 的子集；字节偏移为 `2 × (((f × Y + y) × X + x) × H + h)`，下标从 0 开始。

**v2**：仅 F = 1。每个像素含 H 个无符号 32 位数，之后是一个保留零字与一个 32 位浮点预览寿命字。块长为 `4 × T × C × Y × X × (H+2)`；后两字不参加积分或拟合。若保留字非零，当前实现拒绝推测其含义。预览值只是文件附带的显示层，不是本软件再拟合的结果，也不能代替拟合设置。v2 目前按公开格式构造测试样本，尚需更多独立仪器采集验收。

原始时间轴取左边缘 `t[i] = i × R/H` ns，`0 ≤ i < H`；最后一个点是 `R − R/H`，不是 R。横纵坐标是列 X、行 Y，数组索引 `counts[channel, y, x, i]`，不混淆显示顺序。每像素强度为全部 H 道光子数的 64 位无符号求和，不受拟合窗口、时间合并、空间邻域或显示归一化影响。

若 XML 同时提供物理单位和完整的 `Boundary/FrameLeft, FrameTop, FrameRight, FrameBottom`，按边界跨度除以像素数估计像素步距，纳米、微米、毫米统一换成 µm。保留有向边界 `bounds_um = [left, top, right, bottom]` 和正步距 `pixel_size_um = [dx, dy]`；未提供标定时不猜测倍率。

## SET 配对和防误读

- 支持 42 字节 B&H 风格二进制头和纯文本的 `#SP [参数,类型,值]`。解析二进制头时，验证有效标记、21 个小端 16 位字求和的低 16 位为 `0x55AA`、设置区间和起止标记。头部结构可对照 [sdtfile 的 FILE_HEADER 定义](https://github.com/cgohlke/sdtfile/blob/master/sdtfile/sdtfile.py)。
- 只读取 ADC、TAC、扫描及图像尺寸等白名单数值。不会执行设置、打开 SET 指向的设备文件，或把操作者、路径、自由文本注释放入解析元数据。标题、打印参数、自由文本中的位数不是计数区的字长。
- 同名 SET 缺失或不可解析时会告警；显式指定无法解析的 SET 则报错。若 `SP_ADC_RE`、`SP_IMG_X/Y` 或 `SP_TAC_R` 与主文件不符，告警而不改变解码。TAC 对照兼顾直接值和除以正 `SP_TAC_G` 的值，允许 0.01% 的文本舍入误差。该检查不是校准，也不据此对时间轴二次缩放。
- 一次只分析一个 XY 平面。XYt 时刻用 `--series N`，XYF 存储帧用 `--frame N`，CLI 从 1 开始，默认首个；Python 分别用 `series=N-1`、`frame=N-1`。整个计数流都读取以检查 ZIP CRC，但只保留所选时刻或帧，不累加。见[多帧选择与导出](frames.md)。
- 支持 ZIP Store / Deflate、UTF-8 XML；检查唯一成员、字段、维度、记录长度和通道编号。XML 不接受 DTD 或实体声明。单个 XML ≤ 2 MiB、SET ≤ 8 MiB、单平面像素总数 ≤ 4096²、单平面原始数组 ≤ 2 GiB、完整计数区 ≤ 32 GiB；C ≤ 256，2 ≤ H ≤ 1,048,576。这是读取限制，不是大幅图一定能在任意机器完成拟合的承诺。

**时间窗提示**：某些采集设置会让时间轴边缘的若干道完全不接收光子。把这些道当成真实的零计数参与背景估计会改变拟合。参考 [B&H 关于 TAC Limit High / Low 的说明](https://www.becker-hickl.com/wp-content/uploads/2018/12/sted-bh-abberior-02.pdf)，对可能反向计数的配置，程序提出候选区间 `[round(H×(1−SP_TAC_LH/100)), round(H×(1−SP_TAC_LL/100)))`。**这是经验判据，不是所有仪器的通式**。只有当 ADC 分辨率相同、设置核对无冲突、所有通道区间之外全零且两端内侧均有光子、区间至少 16 道且非全窗时，才记录 `active_bins=[起始道, 不含的结束道]`；否则为 `None`。原始曲线和强度不截断。拟合范围仍可手动设置。

如果强度可逐点还原而寿命结果不同，先核对原软件的通道、门起止道、Res、空间合并半径、IRF、背景、模型分量、拟合目标、阈值和寿命定义。**原始采集参数不一定包含拟合记录**。对比时应报告有效掩码交集、误差和空间相关性，不能只比中位数。

## 两组原生布局合成数据

```powershell
python -m pl1 examples -o ".\examples"
python -m pl1 inspect ".\examples\Mosaic_dual.iss-tdflim" --channel 2
python -m pl1 run ".\examples\Helix_mono.iss-tdflim" --channel 1 --components 1 --start 24 --stop 256 --res 256 --background 0.065 --backend cpu -o ".\mono_check"
python -m pl1 run ".\examples\Mosaic_dual.iss-tdflim" --channel 2 --components 2 --start 31 --stop 256 --res 256 --background 0.065 --backend cpu -o ".\dual_check"
```

上述命令只需常规运行依赖。输出请用新目录；生成器不会覆盖不同内容的同名文件。合成文件使用相同的 v1 计数布局，没有复制任何实测记录、图像或文件头。配套 SET 是最小测试数据，**请勿用它设置真实设备**。这些样本用于验证本软件及二次开发，不宣称厂商软件可导入或控制采集。

| 样例 | 形状 C × Y × X × H | 信号模型与首道（从 0 开始） |
| --- | --- | --- |
| `Helix_mono` | 1 × 72 × 96 × 256 | 非对称螺旋、环与亮斑；单指数，首道 24。 |
| `Mosaic_dual` | 2 × 64 × 80 × 256 | 互补的晶粒与晶界信号；双指数，首道 18 / 31。 |

两组都采用 0.125 ns/道、32 ns 时间窗、0.5 µm/像素，固定随机种子的独立泊松抽样。每道均有 0.065 个期望背景计数。若 `i ≥ start_bin`，额外的期望信号为 `Σ A_k exp[−(i−start_bin) × bin_ns / τ_k]`，首道以前只有背景。未模拟 IRF、饱和、后脉冲、跨周期重叠或复杂电子学效应。

每组包括 `.iss-tdflim`、`.set`、`.truth.npz`。后者用 `np.load(path, allow_pickle=False)` 读取：

- `bin_ns` 是标量；`start_bin` 和 `background` 形状为 (C,)。
- `tau_ns` 和 `amplitude` 的形状为 (C,Y,X,K)，分别是寿命和各分量在首道的期望净计数。
- `tau_alpha_ns = Σ(A τ)/ΣA`、`tau_f_ns = Σ(A τ²)/Σ(A τ)` 是形状 (C,Y,X) 的两种加权寿命，使用首道振幅。改变拟合起点会改变多指数的相对振幅，应先平移真值再比较。
- `intensity` 是已经泊松抽样后、包括背景的实际直方图求和，应逐点相等。寿命是真值参数，不是每个有噪声像素必须精确达到的值。

## 最小读数自检

```python
from pathlib import Path
import numpy as np
from pl1.reader import load_dataset

raw = Path("examples/Mosaic_dual.iss-tdflim")
ds = load_dataset(raw)
with np.load(raw.with_suffix(".truth.npz"), allow_pickle=False) as truth:
    np.testing.assert_array_equal(ds.intensity(1), truth["intensity"][1])
    print("ns/bin", ds.bin_ns, "通道", ds.channel_names)
    print("第二通道 (x=8, y=20) TRPL:", ds.counts[1, 20, 8, :])
```

`python -m unittest discover -s tests -p test_reader.py -v` 只执行读取相关测试。测试独立构造小型非方形计数块，覆盖 v1/v2、通道顺序、跨块多时刻、CRC、截断、损坏 SET、时间轴和两个样例的真值回读。


## 导入与扩展边界

数值 TIFF 是单独的静态输入，不含逐像素计数随延迟的原始序列，不能还原寿命拟合。原始 TDFlim 按已验证的 XY 平面、逐时刻 XYt 或逐帧 XYF 读取。SET 白名单增加可核对的尺寸、回扫和边界设置、像素/宏时钟设置；单位不显式的 Core.xml 定时字段只展示标签和原值。其他逻辑轴、TTTR/SPC 兼容入口与未确认的记录布局见[采集与扩展](acquisition.md)，不根据轴名字猜测二进制顺序或隐式裁切。

## 2.2：未知边界或全零尾部

`active_bins` 与 `occupied_span` 不是同一件事。前者需要匹配 SET 与计数的核对；后者只是缺少已核实边界时的提示。按每个探测通道完整平面求时间直方图，取所有通道有光子时间道的并集。若一侧连续至少 8 道全零，且相接的 8 道在每通道各道至少有 10 个光子，才提示该侧骤变。空通道、稀疏的真实衰减尾部或更迟到达的光子会阻止向前误缩该边界。最末任一通道的非零计数始终保留在建议区间内。

提示不是数据掩膜，不改变光强、默认时间门或相量。用户在拟合面板点「试用 T₂」或命令行明确给出 `--use-occupied-stop`，才采用该终点；不能与命令行 `--stop` 同时使用。导出参数 `occupied_stop=true` 表明这是一次未证实的试用。请用采集设置核实，尤其不要拿可能的填充区作参考暗窗。
