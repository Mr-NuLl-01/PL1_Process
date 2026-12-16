# PL1 Process 2.9.1

[中文快速上手](docs/quickstart.md) · [选择和配置拟合引擎](docs/engines.md) · [离线手册](docs/manual.html)

个人电脑上的离线时间分辨发光工作台。打开 TDFlim，选点、选指数，输入 ns 时间窗或拖动曲线两侧竖线，计算整图后调色与导出。未计算时先查看原始光强。

- **Native** 默认启用。支持单点、整图、独立初值与 Fix。源码版保留可选 CUDA 整图计算。
- **ISS VistaVision Tail** 为可选的本机数值适配器。使用自己已获授权的 Windows x64 兼容安装，通过「配置 ISS」选目录并确认启用。也可按许可放入程序旁的 `engines/ISS/`。本项目不提供原厂 DLL。
- **保留原值**：观测和拟合返回值分别保留；触界、未收敛、分量难分只作诊断。不把显示归一化沿用到默认数值导出。见[数据保留说明](DATA_RETENTION_zh.md)。
- **Bin 2 光纤校准**是[独立实验选项](docs/bin2-calibration.md)，另行加载私有配置、单独输出，不改变默认寿命图。
- **双引擎对照** 在实验性功能中。ISS 库安装各异；此功能不代表对任意原厂安装完成认证。

![PL1 Process 2.3 · 合成双通道样本](docs/assets/workspace-overview.png)

## 2.3：把拟合结果对回原始计数

- **这列 TXT 能拟合吗？** [导入设备 TXT](docs/TXT.md)，区分实测衰减与直方图。仅重拟合 Measured，保留设备原列。直方图可与数值图按原箱对照，列出越界和无效像素。
- **同一份原始数据有好几帧。** 受支持的 ISS v1 XY 单通道文件能[逐帧查看、拟合与导出](docs/frames.md)。帧与通道、时刻分开选，不默认相加。
- **从哪里开始，什么时候停？** [选窗与对照](docs/protocol.md)可以按原生道或整组输入。试算起点、末段、背景的影响，看留出的光子数能不能被前段预测。保存配方，下次在兼容的数据上复用。
- **两种目的，分开算。** 默认实测加权最小二乘，低计数建议与 Poisson 对照。额外的导出轴寿命会外推到 ADC 第 0 道，另列风险和局部标准误，不替换通常的寿命。
- **弱信号与三指数。** 在原目标和验收条件不变时，遇到多指数迭代停滞，使用受保护的曲率重启。联合背景可以准确落在 0，不把小正值强行判零。触界、分量不可辨或仍不收敛时保留状态，不插值填图。

![在合成样本上对照选点、尾段和背景](docs/assets/synthetic-protocol.png)

## 看懂一条衰减

- **第三个寿命为什么没出来？** Poisson 双、三指数可选「同窗择优」或「固定阶数」；实测加权只拟合指定阶数，不做 BIC 选阶。同窗择优逐点比较同一段计数，点曲线下方的数值，就能看各阶状态、BIC 和最终选择。右图可查看「实际指数阶数」；没有选用的分量与整个像素拟合失败会分开标记。
- **想试另一条背景线？** 在即时曲线上下拖动绿色 B 线，松开后按该背景重拟合。蓝色竖线调整时间窗，Δ 手柄调整残差区。恒定背景是一条水平线；如果信号还没衰减完，橙色总模型仍会高于它。
- **末尾成片为零？** 没有已核实采集边界时，软件可提示明显的跨通道全零尾边。用户可试用另一终点，再恢复比较。不会静默裁掉真实零计数。
- **相量图不必每次填周期。** 初始 100 ns（10 MHz）仅为可改预览；核实后可按设备保存。原始时间道、寿命 TIFF 的理想单指数换算和已用参考校正的相量会分别标明；[为什么会贴着半圆？](docs/Phasor.md)
- **单张图的 GPU 路径**：帮助里直接下载源码，在有兼容 NVIDIA 驱动的电脑上另装 CUDA 依赖。底栏显示这次实际使用的后端。CPU 便携包不含 CUDA。

## 工作台的其他功能

- **数值 TIFF 工作台**：直接打开单页灰度 TIFF（光强、寿命或任意标量），浏览和统计原值，另存 CSV/TIFF 或制作图件；不会将静态图当作可拟合的原始时间数据。
- **整图像素回放**：在拟合图中点选像素，恢复该像素当时实际使用的窗口、邻域、曲线与单/双/三指数参数，不重新优化。曲线和参数可一起打包。
- **图件与分布**：分别定义地图色标、显示视窗和直方图范围；支持像素频数、概率、密度及横轴 min–max。PNG/SVG 可选轴、标题和色条，支持单独色条、输入步长/完整扫描尺寸、有无标尺双份导出。
- **实验性功能**：FLIM 相量密度图、三个门区在空间图回投；另有供独立长时间采样使用的 FFS 工具，不用 FLIM 静态结果推断扩散或波动。

## Windows 启动

用哪种方式取决于你拿到的文件：

- **免安装版**：将整个 ZIP 解压，双击 `PL1_Process.exe`（PyInstaller 版）或 `PL1_Process.cmd`（离线运行时版）。两者都是 CPU 版，不需要另装 Python。
- **GitHub 源码**：安装 64 位 Python 3.12，双击 `start_windows.cmd`。首次联网将依赖安装在本目录的 `.venv`，之后可离线运行。需要 CUDA 时，先看[后端设置](docs/user-guide.md#cuda)。
- **自己构建 EXE**：在干净的 Windows x64 环境运行 `build_windows.cmd`，或者按[构建说明](docs/development.md)操作。Windows Actions 工作流生成 `PL1_Process_Windows_x64.zip`，并不自动发布版本。

打开的是本机窗口，不是在线分析服务。运行时仅监听 `127.0.0.1`；若未自动弹出界面，复制启动窗口中显示的**完整临时地址**到 Edge 或 Chrome，不要把地址发给别人。结束时选 **文件 → 退出 PL1 Process**。如需复现结果，先导出完整分析包。

## 第一次使用

启动后先出现一组**合成示例**。点击地图查看像素衰减曲线；拖动曲线的起止线，观察拟合值与残差变化。换成自己的数据时：

1. 点 **打开数据**，同时选择一份 `.iss-tdflim` / `.tdflim` 和同名 `.set`，也可直接拖入。主文件可单独分析。
2. 确认通道、帧号、采样间隔和全图峰位。左图是所有时间道的原始总光子数；不因拟合参数改变。
3. 选择有代表性的点，在峰后拟合单指数。检查衰减形状与残差，再决定是否需要双指数、三指数或空间求和。
4. 点 **拟合全图**。右图切换平均寿命、各分量、标准误、背景、偏差或状态；单独调两张图的色标，查看直方图。
5. 点击右图像素获取整图原曲线和参数；导出数值 TIFF、CSV、PNG/可编辑 SVG、直方图，或包含原值、参数和 SHA-256 的完整 ZIP。切换通道或数据前先保存需要保留的结果。

**能直接核对的是光强。** 寿命是模型估计，不是从强度图反算。这里从含背景的原始光子计数拟合指数尾段，用数据估计常数背景，也可加入参考暗窗或已知背景。两种权重均为独立实现，不是对设备专用流程的复刻，主界面使用尾拟合。再卷积需在动力学面板提供独立校准。原厂拟合门、背景、空间合并和平均方式不同都会改变结果。可导入同方向、同单位的参考数值 TIFF 比较 MAE、RMSE、Pearson r 和差值图，不会自动翻转、配准或按参考答案调参。

## 批量分析与合成数据

下面的命令从源码目录执行。若使用已激活的虚拟环境以外的 Python，请将 `python` 换成 `.venv\Scripts\python.exe`。离线包可直接用 `.\PL1_Process.cmd` 或 `.\PL1_Process.exe` 替代 `python -m pl1`。

```powershell
python -m pip install -r requirements.txt
python -m pl1 doctor
python -m pl1 examples -o out/examples
python -m pl1 inspect out/examples/Mosaic_dual.iss-tdflim --channel 2
python -m pl1 run out/examples/Helix_mono.iss-tdflim --start 24 --res 256 --components 1 --point 48 36 --backend cpu -o out/helix
python -m pl1 run out/examples/Mosaic_dual.iss-tdflim --channel 2 --start 31 --components 2 --experimental --backend cpu -o out/mosaic-ch2
python -m pl1 run out/examples/Mosaic_dual.iss-tdflim --channel 2 --start 31 --components 3 --model-choice bic --backend cpu -o out/order-check
python -m pl1 convert out/helix/tau_int.tif --tiff-kind lifetime --scale-um 5 --no-axes -o out/lifetime.svg
python -m pl1 convert out/helix/intensity.tif --tiff-kind intensity --histogram --hist-height density --normalize -o out/intensity_hist.csv
```

生成器从解析模型与固定种子独立生成两组原生格式测试数据，包含配套 SET 与 `.truth.npz` 真值。仓库不包含真实扫描、参考图或实测派生图。输出目录需为空；重跑请指定新位置。

## 文档

- [图文快速上手](docs/quickstart.md)：GitHub 内可直接阅读，附合成样本图。
- [离线 HTML 手册](docs/manual.html)：支持查找、图示放大和打印。便携发行包已内嵌插图，单独复制 HTML 也能读。
- [详细使用说明](docs/user-guide.md)：界面、操作案例、归一化、参数选择、结果核对、GPU 与常见问题。
- [开发指南](docs/development.md)：模块边界、Python API、接口、测试、打包与隐私。
- [格式说明](docs/format.md)：文件成员、通道、时间轴、SET 配对、版本限制、样例真值。
- [拟合说明](docs/fitting.md)：模型、统计假设、数值求解、诊断和性能测试。
- [导出说明](docs/exports.md)：数值精度、图层、色图和基础统计。
- [图件设置](docs/figures.md)：独立色标、裁切、坐标、PNG/SVG 和几何标尺。
- [FLIM 相量](docs/Phasor.md) · [荧光波动 FFS](docs/ffs.md)：实验性入口、输入要求和物理解释边界。
- [采集、SET 与扩展轴](docs/acquisition.md)：定时读数、来源、经验证的 XY / XYt 与保留接口。

PL1 Process 是独立实现，不是设备厂商的软件，也不向仪器写入任何配置。请自行保留原始数据与采集条件。
