# PL1 Process

**一套在本机运行的单光子成像与 TRPL 拟合工作台。** 打开 ISS 时间域数据，先看每个像素收到了多少光子，再从衰减曲线估计寿命。光强、寿命、选点、框选区域和直方图同步显示。界面使用中文，数据处理只需 NumPy 和 Pillow；可选 CuPy/CUDA。

## Windows 启动

用哪种方式取决于你拿到的文件：

- **免安装版**：将整个 ZIP 解压，双击 `PL1_Process.exe`（PyInstaller 版）或 `PL1_Process.cmd`（离线运行时版）。两者都是 CPU 版，不需要另装 Python。
- **GitHub 源码**：安装 64 位 Python 3.12，双击 `start_windows.cmd`。首次联网将依赖安装在本目录的 `.venv`，之后可离线运行。需要 CUDA 时，先看[后端设置](docs/user-guide.md#cuda)。
- **自己构建 EXE**：在干净的 Windows x64 环境运行 `build_windows.cmd`，或者按[构建说明](docs/development.md)操作。Windows Actions 工作流生成 `PL1_Process_Windows_x64.zip`，并不自动发布版本。

打开的是本机窗口，不是在线分析服务。运行时仅监听 `127.0.0.1`；若未自动弹出界面，复制启动窗口中显示的**完整临时地址**到 Edge 或 Chrome，不要把地址发给别人。结束时选齿轮 → **退出程序**。如需复现结果，先导出完整分析包。

## 第一次使用

启动后先出现一组**合成示例**。点击地图查看像素衰减曲线；拖动曲线的起止线，观察拟合值与残差变化。换成自己的数据时：

1. 点 **打开数据**，同时选择一份 `.iss-tdflim` / `.tdflim` 和同名 `.set`，也可直接拖入。主文件可单独分析。
2. 确认通道、采样间隔和全图峰位。左图是所有时间道的原始总光子数；不因拟合参数改变。
3. 选择有代表性的点，在峰后拟合单指数。检查衰减形状与残差，再决定是否需要双指数、三指数或空间求和。
4. 点 **拟合全图**。右图切换平均寿命、各分量、标准误、背景、偏差或状态；单独调两张图的色标，查看直方图。
5. 导出数值 TIFF、CSV、带标尺 PNG、直方图、选点 TRPL，或包含原值、参数和 SHA-256 的完整 ZIP。切换通道或数据前先保存需要保留的结果。

**能直接核对的是光强。** 寿命是模型估计，不是从强度图反算。这里实现未扣背景光子计数的 Poisson 指数尾段拟合，未做 IRF 再卷积。原厂拟合门、背景、空间合并和平均方式不同都会改变结果。可导入同方向、同单位的参考数值 TIFF 比较 MAE、RMSE、Pearson r 和差值图，不会自动翻转、配准或按参考答案调参。

## 批量分析与合成数据

下面的命令从源码目录执行。若使用已激活的虚拟环境以外的 Python，请将 `python` 换成 `.venv\Scripts\python.exe`。离线包可直接用 `.\PL1_Process.cmd` 或 `.\PL1_Process.exe` 替代 `python -m pl1`。

```powershell
python -m pip install -r requirements.txt
python -m pl1 doctor
python -m pl1 examples -o out/examples
python -m pl1 inspect out/examples/Mosaic_dual.iss-tdflim --channel 2
python -m pl1 run out/examples/Helix_mono.iss-tdflim --start 24 --res 256 --components 1 --point 48 36 --backend cpu -o out/helix
python -m pl1 run out/examples/Mosaic_dual.iss-tdflim --channel 2 --start 31 --components 2 --experimental --backend cpu -o out/mosaic-ch2
```

生成器从解析模型与固定种子独立生成两组原生格式测试数据，包含配套 SET 与 `.truth.npz` 真值。仓库不包含真实扫描、参考图或实测派生图。输出目录需为空；重跑请指定新位置。

## 文档

- [使用手册](docs/user-guide.md)：界面、操作案例、归一化、参数选择、结果核对、GPU 与常见问题。
- [开发指南](docs/development.md)：模块边界、Python API、接口、测试、打包与隐私。
- [格式说明](docs/format.md)：文件成员、通道、时间轴、SET 配对、版本限制、样例真值。
- [拟合说明](docs/fitting.md)：模型、统计假设、数值求解、诊断和性能测试。
- [导出说明](docs/exports.md)：标定、图层、精度、直方图、色图和实验性指标。

PL1 Process 是独立实现，不是设备厂商的软件，也不向仪器写入任何配置。请自行保留原始数据与采集条件。
