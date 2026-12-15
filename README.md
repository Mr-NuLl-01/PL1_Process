# PL1 Process 2.1

**一套在本机运行的单光子成像与 TRPL 拟合工作台。** 打开 ISS 时间域数据，先看每个像素收到了多少光子，再从衰减曲线估计寿命。光强、寿命、选点、框选区域和直方图同步显示。界面使用中文，数据处理只需 NumPy 和 Pillow；可选 CuPy/CUDA。

[图文快速上手](docs/quickstart.md) · [离线 HTML 手册](docs/manual.html)（点 **Download raw file**，下载后双击打开）

## 这次变了什么

- **按本点的峰选窗**：默认在所选像素或选区的实测脉冲后开始。想从峰顶那一道开始，选「逐点峰道」。要比较不同位置，还可用共用门。整图保留「自动峰位」与「实际拟合起点」两张图。
- **背景跟着数据走**：拟合时保留每个零计数道。背景 B 可自动估计，用独立暗窗辅助，或输入已标定值。零道和尾段的实测、预测均值可从曲线下方的数值栏查看。
- **看清密集的衰减曲线**：高密度时用相同区间概览观测、预测和残差；点击「放大」逐道读取，无需重新拟合。框选边界更清晰，相量图可独立导出 PNG / SVG。
- **寿命 TIFF 等效相量**：输入真实激发周期或重复频率，把未归一化的 ns 寿命投到单指数半圆，圈选回投，导出 CSV、PNG、SVG。此投影不是从时间道测得的相量。
- **单张图的 GPU 路径**：点「帮助」看 Windows 源码版如何配置 CUDA。底栏显示实际求解后端；便携版是 CPU 版。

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
2. 确认通道、采样间隔和全图峰位。左图是所有时间道的原始总光子数；不因拟合参数改变。
3. 选择有代表性的点，在峰后拟合单指数。检查衰减形状与残差，再决定是否需要双指数、三指数或空间求和。
4. 点 **拟合全图**。右图切换平均寿命、各分量、标准误、背景、偏差或状态；单独调两张图的色标，查看直方图。
5. 点击右图像素获取整图原曲线和参数；导出数值 TIFF、CSV、PNG/可编辑 SVG、直方图，或包含原值、参数和 SHA-256 的完整 ZIP。切换通道或数据前先保存需要保留的结果。

**能直接核对的是光强。** 寿命是模型估计，不是从强度图反算。这里从含背景的原始光子计数拟合 Poisson 指数尾段，用数据估计常数背景，也可加入参考暗窗或已知背景。不是厂商的 Marquardt–Levenberg 复算，未做 IRF 再卷积。原厂拟合门、背景、空间合并和平均方式不同都会改变结果。可导入同方向、同单位的参考数值 TIFF 比较 MAE、RMSE、Pearson r 和差值图，不会自动翻转、配准或按参考答案调参。

## 批量分析与合成数据

下面的命令从源码目录执行。若使用已激活的虚拟环境以外的 Python，请将 `python` 换成 `.venv\Scripts\python.exe`。离线包可直接用 `.\PL1_Process.cmd` 或 `.\PL1_Process.exe` 替代 `python -m pl1`。

```powershell
python -m pip install -r requirements.txt
python -m pl1 doctor
python -m pl1 examples -o out/examples
python -m pl1 inspect out/examples/Mosaic_dual.iss-tdflim --channel 2
python -m pl1 run out/examples/Helix_mono.iss-tdflim --start 24 --res 256 --components 1 --point 48 36 --backend cpu -o out/helix
python -m pl1 run out/examples/Mosaic_dual.iss-tdflim --channel 2 --start 31 --components 2 --experimental --backend cpu -o out/mosaic-ch2
python -m pl1 convert out/helix/tau_int.tif --tiff-kind lifetime --scale-um 5 --no-axes -o out/lifetime.svg
python -m pl1 convert out/helix/intensity.tif --tiff-kind intensity --histogram --hist-height density --normalize -o out/intensity_hist.csv
```

生成器从解析模型与固定种子独立生成两组原生格式测试数据，包含配套 SET 与 `.truth.npz` 真值。仓库不包含真实扫描、参考图或实测派生图。输出目录需为空；重跑请指定新位置。

## 文档

- [图文快速上手](docs/quickstart.md)：GitHub 内可直接阅读，附五张合成样本图。
- [离线 HTML 手册](docs/manual.html)：下载单文件，支持查找、图示放大和打印。
- [详细使用说明](docs/user-guide.md)：界面、操作案例、归一化、参数选择、结果核对、GPU 与常见问题。
- [开发指南](docs/development.md)：模块边界、Python API、接口、测试、打包与隐私。
- [格式说明](docs/format.md)：文件成员、通道、时间轴、SET 配对、版本限制、样例真值。
- [拟合说明](docs/fitting.md)：模型、统计假设、数值求解、诊断和性能测试。
- [导出说明](docs/exports.md)：数值精度、图层、色图和基础统计。
- [图件设置](docs/figures.md)：独立色标、裁切、坐标、PNG/SVG 和几何标尺。
- [FLIM 相量](docs/Phasor.md) · [荧光波动 FFS](docs/ffs.md)：实验性入口、输入要求和物理解释边界。
- [采集、SET 与扩展轴](docs/acquisition.md)：定时读数、来源、经验证的 XY / XYt 与保留接口。

PL1 Process 是独立实现，不是设备厂商的软件，也不向仪器写入任何配置。请自行保留原始数据与采集条件。
