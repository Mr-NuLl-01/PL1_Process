# 独立 Bin 2 光纤校准（实验性）

这是独立选项，不进入默认的 Native 或 ISS 拟合，不覆盖原图。支持将同一光路组合的标定参数保存为 JSON，再对新的兼容原文件单独应用。它按 VistaVision Bin 2 的 5×5 支持累加，边缘只加图内原始光子，不改变中心坐标。沿用先前验证过的 Ch1、ADC 和半开时间窗协议，不是任意设备通用校准，也未通过整图同像素 0.5 ns 验收。对超出适用域的数据，保留输入和未修正拟合值，单独标出该校准量未定义，不填补或覆盖。配对支路锁定了空间留出与缓冲；误差降低不能替代空间保真验证。

- 正式 Windows 包：双击 `PL1_Bin2_Calibration.cmd`，或运行 `PL1_Process.exe bin2-calibration --help`。主程序仍由 `PL1_Process.exe` 启动。
- 源码版：安装 `python -m pip install ".[calibration]"`，运行 `python -m pl1_bin2 --help`。核心功能仍仅依赖 NumPy、Pillow。
- 从已有私有校准包取出 `src/fiber_pair.json` 和已经训练的配置 JSON。两个文件需要与本次光路匹配；公开程序包不附带真实采集参数或标定结果。刚训练的 JSON 还会绑定当地采集配置的文件哈希。旧私有 JSON 可以在相同光路下显式加载。所有文件始终在本机读取，不上传。

```powershell
PL1_Process.exe bin2-calibration --acquisition fiber_pair.json apply NEW.iss-tdflim PAIRED.json out_new
PL1_Process.exe bin2-calibration --acquisition fiber_pair.json train-curve OLD.iss-tdflim NEW.iss-tdflim CURVE.json
PL1_Process.exe bin2-calibration mask-labels old-life.tif training_labels.npz --kind historical_3m_TIFF_label
PL1_Process.exe bin2-calibration --acquisition fiber_pair.json train-paired NEW.iss-tdflim training_labels.npz PAIRED.json
```

每个原始文件旁保留同名 SET。应用只读待测原文件、SET、采集配置和校准配置，不读旧寿命图。输出包含未校准图、各分支校准图、状态、差值、逐中心 CSV、NPZ 和回执。出域、参数不适用、限幅均显式记载。配对方案中的常数与仿射是对照，并非推荐作为空间图替代品。
