# 采集信息：怎么看 SET、驻留时间和图像轴

**先看字段来源。** `.iss-tdflim` / `.tdflim` 是当前读取的衰减直方图容器。
`.set` 是配套的实验设置，不能代替光子计数。打开同名 SET 时，软件查找同目录的原始容器。
[ISS VistaVision 的文件格式说明](https://iss.com/software/vistavision)将 B&H SET 列为
SPC 的实验信息头，将 SPC 列为 FIFO/TTTR 原始事件文件；这并不意味着有 SET 就有事件时间戳。
此处不解码 `.spc`，也不从直方图反推逐光子时间流。

## 文件信息中的读数

| 来源 | 字段 | 用途及边界 |
|---|---|---|
| Core.xml · Dimensions | FrameWidth、FrameHeight、TimeSeriesCount、FrameCount | 数据宽、高、时刻数和独立存储帧数，以该容器和计数区校验为准 |
| SET | SP_IMG_X/Y、SP_SCAN_X/Y | 图像、扫描设置，前者可与容器尺寸交叉核对。若冲突提示警告，不按 SET 改形状 |
| Core.xml | PixelDwellTime、PixelIntervalTime、LineIntervalTime、FrameIntervalTime、TimeSeries/TimeSeriesIntervalTime | 分开显示驻留和各级间隔。仅在该元素用 `Unit` 或 `unit` 明示 s、ms、µs（含 μs/us）、ns、ps 时计算秒值，否则保留原值并标记单位未确认 |
| Core.xml | IntegratedFrameCount | 积分帧数。不是可独立访问的帧数，也不用于再乘一次强度 |
| SET | SP_MODE、SP_FIF_TYP、SP_PIX_CLK、SP_EPX_DIV、SP_MTCLK、SP_PIX_T | 模式、FIFO、时钟相关设置码和像素时间设置原值。硬件工作模式会改变寄存器含义，非实测驻留时间 |
| SET | SP_FLB_X/Y、SP_BORD_U/L | X/Y 回扫、上/左边界的配置线索。不能相加当成实际填充，也不能用来自动裁边或补零 |

[Becker & Hickl 的 SPC DLL 手册，页 28、35–36](https://www.becker-hickl.com/wp-content/uploads/2025/01/SPC-DLL-2023.pdf#page=28)
说明了 Scan In 的 `pixel_time`、`scan_borders`，Scan Out 的 `scan_flyback`，以及不同模式的
`pixel_clock` 语义。手册的 DLL 字段并非每个 `#SP` 文本缩写的完整规范。
因此上表将 SET 设置原值和 XML 声明分开保留，既不假定具体硬件模式已启用，也不套用默认值。
实际填充未知时为 `null`。若未标明驻留时间单位，请核对采集软件中的扫描设置，不能凭数值量级猜测。
时间分辨率（每个微时间 bin 的宽度）、宏时钟、驻留时间和帧间隔是四个不同概念。

## 开发接口

- `pl1.reader.read_set(path)` 可独立读取受支持的 SET 设置块或纯文本记录。只收取白名单中的数值型 `#SP` 字段，不摘录路径、备注、操作员和其他自由文字。
- `load_dataset(..., series=0, frame=0).metadata["acquisition"]` 含 `rows`（标签、值、来源）、`warnings`（可选字段诊断）、`axes`、`timing`、`integrated_frames`、`set_settings` 和 `padding`。时间条目按字段名索引，保留 `value`、`unit`、`seconds`。无该字段时无对应条目；零值不是缺失值。主文件/SET 一致性警告仍看 `metadata["warnings"]`。
- 一次只解码一个 XY 平面。XYt 按 `series` 读取一个时刻。普通记录顺序 `TCYXH`，选取后为 `CYXH`。其中 T 为时刻（对应逻辑轴 t），C 为通道，H 为微时间直方图；v2 像素尾字不算 H。单帧若未声明平面则 `plane_declared=false`，明确标注按 XY 读取。
- `XYF` 仅指 v1 明确标注 XY、单通道和单时刻的多帧容器。`record_order=FYXH`，加载后为 `CYXH`（C = 1）。F 是零基存储帧序号 `frame`，不代表采集深度或时间；`frame_count` 是可选帧数。图形界面与 CLI `--frame` 从 1 开始，详见[多帧采集](frames.md)。
- `pl1.acquisition.axis_contract("XZY", {"X": 256, "Z": 30, "Y": 4})` 是给未来导入器的**逻辑轴校验**。接受 XY、XYF、XYZ、XZY、t、Xt、XYt、XZt；区分 XYZ 与 XZY 的顺序，不推断二进制排列。除 XY、XYt、XYF 外均返回 `reader_supported=false`，不是当前已能读取的格式。不得将 XYt 当成 Z 堆栈，也不要把 H 当作 t。
