# PL1 Process 2.3 · 开发与复现

## 开发环境

建议 Python 3.12 x64，支持 Python ≥3.11。运行时只依赖 NumPy、Pillow；CUDA 是可选后端。客户端为原生 HTML/CSS 与 ES modules，Canvas 负责数值视图，无 Node 构建流程、第三方前端库、遥测或远端分析服务。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pl1 doctor
.\.venv\Scripts\python.exe -m pl1
```

这些命令从**源码根目录**执行。Linux/macOS 可将解释器替换为对应的 `python3` 和 `.venv/bin/python`；打包 Windows EXE 仍需 Windows。若要把模块装入另一工程，可在干净源码副本内运行 `python -m pip install .`；命令行名 `pl1-process`。不要把未审查文件放在 `pl1/static/` 下。

## 架构与不变量

| 模块 | 接口和责任 |
| --- | --- |
| `reader.py` | `load_dataset(path, set_path=None, *, series=0)`：按时刻读取，返回 `Dataset`。保留整型 `[C,Y,X,H]` 原始计数、ADC 左边缘时间、通道名与标定；不会凭寿命预览字段推断强度。 |
| `examples.py` | `make_examples(directory)`：从解析光场和噪声模型生成原生 v1、SET 与已知真值；不读取测量。 |
| `gating.py` | 寻找有连续支持的原生峰；按照实际起始道分桶，同起点的像素批量送进 NumPy 或 CuPy。 |
| `fit.py` | 无状态的 `fit_trace` / `fit_map`。每条记录最后一维是时间。NumPy/CuPy 使用同一双精度求解流程；参数与统计量见[拟合原理](fitting.md)。 |
| `analysis.py` | `Analysis` 对应一个数据集、一个通道。`Settings` 冻结参数，`MapRun` 绑定结果与设置。实施窗口、邻域总和、选区和逐分量占比；不更改原始强度。 |
| `exports.py` | 原值或归一化的 TIFF/CSV、基础 PNG、色表、全窗时间矩和 G/S。 |
| `protocol.py` | TRPL 设置 JSON、整组窗口与不改工作台的 CPU 敏感性试算；[接口与定义](protocol.md)。 |
| `projection.py` | ADC 零点外推与完整协方差方向导数。只产生独立对照层。 |
| `textdata.py` | 识别 TXT 表头，保留原列；Measured 进入单点拟合，Histogram 只做只读分布对照。 |
| `tiff.py` | `read_plane(path, kind)` / `open_source`：只接受左上方向单页单通道标量图；无拟合时间轴。 |
| `distribution.py` | `distribution(values, spec)`：独立的值域、频数、概率及密度；报告未计入像素。 |
| `figures.py` | SVG 与 PNG 同一几何坐标、裁切、标尺、图层分组及可编辑文字。 |
| `acquisition.py` | SET 数值来源、明确支持的 XY/XYt、后续逻辑轴接口；不改变读取和时间道。 |
| `phasor.py` / `ffs.py` | 两类各自独立的实验性分析：[FLIM](Phasor.md) / [FFS](ffs.md)。 |
| `reference.py` | 同尺寸单页 TIFF 的逐像素数值比较。不重采样、不尝试方向组合、不优化拟合参数。 |
| `results.py` | GUI/CLI 共用。曲线按原生道输出，地图按 Y×X 输出，完整包生成 `analysis.json` 和逐文件 SHA-256。 |
| `workspace.py` | 管理导入、拟合任务、内存状态与版本。文件/通道/时刻变更提高 epoch；已完成的图层变更提高 rev。计算采用单一后台任务，不向用户发布部分地图。 |
| `server.py` | 仅绑定 `127.0.0.1` 的本机桥接器；静态资源白名单、临时工作副本、文件下载和窗口生命周期。 |
| `static/app.js` / `static/plots.js` | 控件、状态同步、标签与对话框 / 图层渲染、时间窗手势、等比缩放、绘图。数值与显示颜色分开。 |
| `cli.py` | GUI、生成、检查、分析、诊断统一入口，源码、独立运行时与 PyInstaller 共用。 |

通道与时刻在 Python、内部 API 中从 0 开始，CLI 的 `--channel` 和 `--series` 从 1 开始。图像的 X/Y、时间门均从 0 起。空间 ROI 为包含两端的 `[x0,y0,x1,y1]`；时间门为左闭右开 `[start,stop)`。两者端点语义不同。

## 在 Python 中复算

下例在临时目录创建两组样本，选择第二组的第二个探测器，分别算一个点和全图，记录参数与曲线，并对照合成真值。实际使用时将临时输出改成新的持久路径。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np

from pl1.analysis import Analysis, make_settings
from pl1.examples import make_examples
from pl1.reader import load_dataset
from pl1.results import write_results

with TemporaryDirectory() as tmp:
    base = Path(tmp)
    mono, dual = make_examples(base / "samples")
    ds = load_dataset(dual)
    scan = Analysis(ds, channel=1)
    cfg = make_settings(ds, {
        **scan.defaults, "start": 31, "stop": 256,
        "components": 2, "backend": "cpu", "radius": 0, "rebin": 1,
    })
    run = scan.run(cfg)
    point = scan.map_point({"x": 40, "y": 32}, run) # 回放已完成的同一像素
    maps = run.result.maps
    with np.load(dual.with_suffix(".truth.npz")) as truth:
        target = truth["tau_alpha_ns"][1]
        valid = maps["valid"]
        print(valid.sum(), np.median(abs(maps["tau_amp"][valid] / target[valid] - 1)))
    write_results(base / "result", scan, run, trace=point,
                  extra=scan.experimental(), figures=["intensity", "tau_amp", "status"])
```

`Analysis.point(point, settings)` 会拟合新的点/选区；`Analysis.map_point(point, run)` 使用该次整图已提交的 A、τ、背景与设置直接重建曲线，不调用求解器。后者不接受任意 ROI，也不受随后改变的界面参数影响。用于同一曲线的分量、总模型、残差和有效状态均可逐道核对。

低层 `fit_map(data, cfg, progress=None, cancel=None)` 接受任意前导维，进度回调为 `progress(已处理曲线数,总曲线数)`，取消回调返回真时抛出 `FitCancelled`。地图输出恢复原前导维度。低层 `FitConfig.background` 指传入曲线每原始道的总背景；`Analysis` 的固定背景输入则按每像素每原始道定义，自动乘以真实邻域面积。

### 命令行和批量处理

```powershell
python -m pl1 --help
python -m pl1 examples -o out/examples
python -m pl1 inspect out/examples/Mosaic_dual.iss-tdflim --channel 2
python -m pl1 run out/examples/Mosaic_dual.iss-tdflim --channel 2 --series 1 --backend cpu --components 2 --start 31 --stop 256 --res 256 --min-counts 50 --radius 0 --point 40 32 -o out/ch2
python -m pl1 run out/examples/Mosaic_dual.iss-tdflim --channel 2 --start 31 --components 2 --reference out/ch2/tau_amp.tif --reference-key tau_amp -o out/check
python -m pl1 convert out/ch2/tau_int.tif --tiff-kind lifetime --scale-um 5 --color 2 6 -o out/lifetime.svg
python -m pl1 convert out/ch2/intensity.tif --histogram --hist-height probability --normalize -o out/intensity_hist.csv
```

`run` 的 JSON 写 stdout，进度写 stderr。退出码 0 = 完成且存在有效像素，2 = 参数/读取/运行错误，3 = 已写出诊断但无有效拟合像素，130 = 用户中断（界面正常退出为 0）。重复运行必须指定不同的空目录。`--res` 是完整时间窗道数，必须整除原生总道数；`--rebin` 是每组汇总多少原生道，二选一。CLI 和 GUI 默认从每个像素的峰后一个合并宽度起算。手动门会保留原始道边界；自动门在 Res 改变后重新计算。命令行使用 `--gate local-after`、`--gate local-aligned`、`--gate local-peak` 或 `--gate shared`；与 `--start N` 手动起点互斥。`--background-window A B` 与 `--background VALUE` 同样互斥，省略二者则逐条联合估计背景。例如：

```console
python -m pl1 run examples/Helix_mono.iss-tdflim -o check_auto --res 256 --gate local-after --point 48 36
python -m pl1 run examples/Helix_mono.iss-tdflim -o check_dark --res 256 --gate shared --background-window 0 16 --point 48 36
```

`Analysis.describe()["defaults"]` 是后端默认值，新载入的 GUI 在其基础上把 `model_choice` 设为 `bic`；旧 Python 调用直接向 `make_settings` 提供起止而未指定 `gate_mode` 时仍为 manual。参考暗窗、填充区、时间锚点、状态 8–10 见[拟合说明](fitting.md)。`tests/test_background_gate.py` 只用合成数据，包含稀疏计数局部极值、强背景短脉冲、不同像素峰位、末尾不完整组以及真实 CLI 入口回归。

## 本机桥接与状态一致性

首次从随机本机端口的临时地址打开。静态 GET 只允许八个内置资源。客户端将地址片段中的会话标识保存到当前标签页的 `sessionStorage` 后移除地址片段；POST 必须附相应的 `X-PL-Session`。工作台不提供目录枚举、任意本地路径读取、网络转发或远程共享功能。

- `startup` 返回版本、后端自检、色表、状态码和工作区；`info` 仅返回工作区。
- `upload` 以主文件在前、可选 SET 在后的本机二进制流发送，`X-PL-Set-Length` 声明尾部 SET 长度，`X-PL-Name` 仅提供编码后的显示名称；写临时目录时用固定名称。`demo` 按 0/1 选择示例，`select` 切换通道或时刻。失败不替换成功载入的数据。
- `tiff` 接受 ≤128 MiB TIFF，`X-PL-Name` 仅显示而不用于构造路径，`X-PL-Kind` 声明 `intensity`、`lifetime` 或 `generic`。原始路径、任意服务器文件地址都不是输入。
- `point` 接受选点、可选 ROI 与参数。`trace_source=map` 必须匹配 epoch、rev 并使用已提交地图，`trace_source=live` 才使用传入的拟合设置。`run` 返回任务号，`progress` 查询，`cancel` 发出协作取消信号。仅完全成功的结果可替换此前图层。旧版本请求返回 409，需刷新。
- `image` 返回小端 float64 的 base64 数值、形状、直方图和单位。单独的 NaN 保留在浮点缓冲；JSON 中无效统计量以 null 表示。`experimental` 增删实验图层。
- `reference` 以二进制发送不超过 128 MiB 的 TIFF，`X-PL-Spec` 指定版本与比较对象；`clear-reference` 释放它。比较指标可在 `analysis.json` 内复核。
- `histogram` 接受列数、X 数据域模式、范围与 Y 表达方式；色标本身不改变计数。
- `phasor` 根据服务端数据类型分流。原始曲线接受积分窗等实测参数；按寿命（ns）导入的未归一化数值 TIFF 只接受 `period_ns` 与 `repetition_mhz` 二选一和 `harmonic`，输出明确标记的单指数等效坐标，不生成光子场；`ffs` 接收独立、明确格式的 ≤64 MiB 数据，仅使用原始时序。两接口不修改当前拟合。
- `export` 接受现有字段、显示设置、分析参数和导出类型；目标文件名和目录由程序生成。选择整图像素时可单独导出 `trace`、`parameters` 或 `trace_bundle`；图件另有独立的色标、标定和裁切参数。`ping` 供空闲判断，`quit` 主动退出。

所有动作路径均以 `/api/` 开头。本接口是本地 UI 的内部实现，不作为远程服务暴露。第三方批处理应优先使用 CLI 或 Python 接口。

## 测试与验收

```powershell
python -m pytest -q
python scripts/benchmark_fit.py --backend cpu --repeat 3
# CUDA 能自检通过后才运行：
python scripts/benchmark_fit.py --backend both --repeat 3
# 仅开发 QA 需要 Playwright，正常运行无需：
python -m pip install playwright
python -m playwright install chromium
python scripts/gui_smoke.py --screenshots out/gui
```

`gui_smoke.py` 也可用 `--browser` 指向已安装的 Chrome/Edge，或用 `--executable` 指向冻结的 PL1 程序。它通过本机工作台真实导入合成原生文件，切换第二通道、手动拖动窗、框选、取消重算、校验归一化与数值 TIFF、导出结果、逐项核对 SHA-256，并以 2.0 面板测试 TIFF 静态工作区、严格原像素回放、密度直方图、校准双份图件、相量和 FFS；用 1024 道稀疏样例依次测试 Res=256/512/1024、只读曲线放大、手动与自动门、参考暗窗、独立 g–s 图版、寿命 TIFF 等效模式与 CUDA 帮助；检查网页未请求外部资源。截图优先使用全新目录。测试不会读取项目目录以外的实验数据。

合成数据的 CPU 验收以已知起点和同模型比较。原生分辨率下，`benchmark_fit.py` 要求每组有效率至少 99%，两种平均寿命的绝对相对误差中位数 ≤5%、P95 ≤20%。双后端比较另要求状态一致率 ≥99%，共同有效像素的两种平均寿命相对差 P99 ≤0.1%。这只衡量已有模型的数值实现，不代表仪器校准、真实材料准确度或 GPU 必然更快。没有 CUDA 的机器会跳过硬件一致性测试，其他测试照常执行。

## 构建两种 Windows 交付物

### A. Windows 原生 PyInstaller

推荐 Windows 64 位 Python 3.12 的干净虚拟环境，不含 CuPy。双击 `build_windows.cmd` 或运行：

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
python scripts/build_windows.py
```

生成 `dist/PL1_Process/PL1_Process.exe`、`dist/PL1_Process_Windows_x64.zip` 及 SHA-256 文本。整个文件夹共同构成应用。构建先用独立程序运行 help、doctor、生成、inspect、含选点的全图 CPU 分析和 TIFF→SVG，再加入两组合成数据、文档/许可，最后核对归档 CRC。GitHub Windows 流程另用 Edge（缺失时用 Playwright Chromium）实测封装版工作台；浏览器测试工具不随应用分发。已有构建不会被覆盖，再次运行用 `--output dist-next`。非 Windows 环境可额外运行 `--smoke-native` 验证本平台冻结逻辑，它不生成 Windows EXE。

### B. 独立运行时离线包

`scripts/build_windows.py --embedded-dir DIR --output dist-offline` 从以下三个官方发行档案组成用户态运行时。DIR 只需存放这三份**未改名、未解压的档案**。脚本不自动下载，解包前按内置 SHA-256 核对每个文件。可查 [Python 嵌入式发行说明](https://docs.python.org/3.12/using/windows.html#the-embeddable-package)、[Python 3.12.10 下载与签名清单](https://www.python.org/downloads/release/python-31210/)、[NumPy 官方发行页](https://pypi.org/project/numpy/2.3.5/#files) 和 [Pillow 官方发行页](https://pypi.org/project/pillow/12.2.0/#files)。

| 文件 | SHA-256 |
| --- | --- |
| python-3.12.10-embed-amd64.zip | `4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3` |
| numpy-2.3.5-cp312-cp312-win_amd64.whl | `86945f2ee6d10cdfd67bcb4069c1662dd711f7e2a4343db5cecec06b87cf31aa` |
| pillow-12.2.0-cp312-cp312-win_amd64.whl | `7f84204dee22a783350679a0333981df803dac21a0190d706a50475e361c93f5` |

```powershell
mkdir runtime-inputs
curl.exe -fL https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip -o runtime-inputs/python-3.12.10-embed-amd64.zip
python -m pip download --platform win_amd64 --python-version 312 --implementation cp --abi cp312 --only-binary=:all: --no-deps -d runtime-inputs numpy==2.3.5 pillow==12.2.0
python scripts/build_windows.py --embedded-dir runtime-inputs --output dist-offline
```

生成 `PL1_Process_Windows_x64_Offline.zip`。解压后的 `runtime/python312._pth` 仅指向此发行包的标准库、依赖与程序目录。第三方原始许可证保留在 `runtime/LICENSE.txt` 及 `runtime/packages/*.dist-info` 下。更新依赖时需重新核对上游发布摘要、Windows ABI、依赖及其许可，不能只改文件名。非 Windows 平台装配与校验压缩包不等于在实体 Windows 上运行。

### 发布与隐私

只提交源代码、测试、文档和工作流。`.gitignore` 是额外保护，不替代发布前的逐文件复核。不要把测量文件、原厂图片、日志、测试截图、样本文件名和真实数据衍生结果提交仓库或自动上传到 CI。发布测试数据只运行 `make_examples`，不要将其他目录递归加入交付包。用户自己的导出文件同样属于实验数据。


## 2.3 的入口与回归

- 同一文件内的采集帧使用 `--frame N`（1 起），Python 使用 `load_dataset(path, frame=N-1)`。与 `series` 和 `channel` 分开。只支持已知的 v1 XY 单时刻单通道多帧布局，按 F,Y,X,H 解码；参见 [frames.md](frames.md)。
- 原始数据的 `run --recipe` 接受版本化 JSON。也可 `--gate local-aligned`，或指定 `--start`、`--stop`、`--loss measured_wls`、`--export-axis`。参见 [protocol.md](protocol.md)。`/api/protocol` 仅接受当前会话的设置、检查或试算请求，不运行整图。
- 文本入口见 [TXT.md](TXT.md)。`/api/text` 要求明确时间标度，比较地图时绑定当前版本。原始 Fitted、Residual、IRF 不作为标定或目标。普通两列时序与设备直方图不得混用。
- 测试覆盖近零截距与自由背景边界、微分与重放、数值失败、非整组末端、分组相位、错位导出列、空窗、多帧流式校验和切帧失效。开发依赖不进入应用运行时。


`python scripts/gui_smoke.py` 启动独立本机程序和 Chromium，依次检查原工作流、`gui_model_v22.py` 的选阶和导入、`gui_trace_v22.py` 的曲线编辑。传 `--executable path/to/PL1_Process.exe` 改测冻结程序，`--screenshots out/gui` 保存合成截图。另有 `gui_protocol_v23.py`、`gui_text_v23.py`、`gui_frames_v23.py` 的选窗、TXT 和多帧验证。默认六套都跑；只为排查旧场景时用 `--core-only`。另可 `python scripts/gui_trace_v22.py --scale 1.25` 复查高 DPI 坐标。每个场景使用隔离的周期设置目录，不写入真实设备默认值。

`tests/test_model_choice.py` 构造单、双、三分量和边界突变样本，检查同窗比较、失败分离、逐像素回放、区域求和与 CLI 报告。`tests/test_phasor_v22.py` 检查周期来源、标准样复数比值、缺口和不匹配保护。没有 GPU 时 CUDA 专项会跳过，不能把 CPU 通过写成 CUDA 实机验收。

合成图请用 `scripts/gui_smoke.py` 的输出重建。仓库的 `docs/assets/README.md` 列出文件名。不要把工作目录、下载目录、用户原件、实测派生图、日志、设备周期配置或临时分析结果递归放入发行包。

源码的 `docs/manual.html` 用相对路径引用 `docs/assets`，不发网络请求。构建时自动把列入清单的 PNG 无损嵌入便携版 HTML。需要单独生成时，在源码根目录执行：

```powershell
python -c "from pathlib import Path; from scripts.build_windows import standalone_manual; Path('PL1_manual.html').write_text(standalone_manual(), encoding='utf-8')"
```
