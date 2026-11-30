# 脑电分析软件 (eeg-analyzer)

<img src="assets/icon.png" alt="BIAP 蓝紫渐变脑波标志" width="96" height="96">

BIAP 是面向社科实验的脑电分析桌面软件。「数据预处理区」可处理单条记录，也可勾选多条连续记录做批量预处理。「数据分析区」提供 ERP、时频、RSA、逐时间点分类、跨时间泛化和反向编码（IEM）。「人工智能算法区」可用已分段的脑电在本机训练卷积神经网络（CNN），预测实验条件或类别标签。右上角的「AI 助手」用于和所选模型对话。

神经网络可选 Braindecode 的 EEGNet、ShallowFBCSPNet 和 Deep4Net。训练从当前选择的数据开始，报告记录所用架构与测试结果。[Braindecode 模型库](https://braindecode.org/stable/api.html)

2.5.14 打开后先显示欢迎页，可继续上次项目、新建项目或打开已有项目。首次体验可以点「打开示例」，切换 Fz、Cz、Pz 查看随附记录的真实波形，再点「用此记录开始分析」进入独立的示例项目。

Windows x64 安装包内置三个网络的 CPU 训练环境，安装后即可离线使用。两种 macOS 安装包均需另配兼容的 Python 和 Braindecode 环境，通过 `BIAP_BRAIN_PYTHON` 指定解释器路径。本版的 CNN 训练验收在 Windows 上完成。

- **项目**：导入整个数据文件夹（按 被试/条件/文件 自动整理），或单个文件；一个被试可以有多条记录。支持原始数据（EDF/BDF/BrainVision/EEGLAB/CNT/GDF/FIF…）、MNE 分段数据和手册格式的 .mat 数组
- **预处理**：只处理连续数据，不需要事件。自动识别非脑电通道、自动检测坏导、滤波、重参考、ICA（没有眼电通道时用前额电极识别眼电成分）
- **事件与分段**：事件和数据分开保存，可以从任意表格导入、从通道读取、按固定间隔生成、手动输入或在波形上标记，支持通配符改名、平移；按事件或固定长度分段
- **ERP / 时频 / 解码 / RSA**：每种分析都能对全组或单个被试运行，统计检验（t 检验、置换检验、F 检验、重复测量方差分析，Bonferroni / FDR / cluster 校正）内置在分析里
- **报告**：所有结果自动汇总，一键导出 HTML 报告、图片和数据
- **批量分析**　到「数据分析区 → 批量分析」勾选已分段的数据。ERP 和时频可同时运行，每条数据使用同一组设置并单独出报告。批次页可重新打开逐条报告和指标汇总 CSV。

EEG 分析在本机进行。助手可以单独或并排打开，读取记录、检查分析流程和预演参数调整。所选模型服务会收到对话、引用内容和工具返回的结果。在模型设置中勾选「在这台电脑记住 API Key」即可由操作系统保存此连接的密钥。

## 下载使用

Windows 用户可从[最新正式版](../../releases/latest)下载文件名以 `Windows-x64.exe` 结尾的安装包。双击后可以选择安装位置和桌面快捷方式。

从 2.5.8 起，BIAP 打开后会在后台检查新版，也可点左下角版本号手动检查或关闭自动提醒。收到提醒后由你决定何时下载、打开安装包。软件会验证发布者的清单签名和安装包的 SHA-256。下载支持 GitHub 官方地址与备用线路，检查更新只请求公开的版本信息。

**Mac**：Apple 芯片（M1/M2/M3/M4…）下载 `eeg-analyzer-*-macos-arm64.dmg`，Intel 芯片下载 `eeg-analyzer-*-macos-x86_64.dmg`。打开 dmg 后把软件拖进“应用程序”；第一次打开被拦截时，到“系统设置 → 隐私与安全性”点“仍要打开”。Mac 版由 GitHub Actions（`.github/workflows/build-macos.yml`）在 macOS 上自动打包并自检。

历史版本如附有 `eeg-analyzer-*-windows-x64.zip` 免安装包，解压后可双击 `脑电分析软件.exe`。使用时请保留同目录的运行库。

## 从源码运行

需要 Python 3.13：

```
pip install -r requirements.txt
python main.py
```

自检（逐项调用各章用到的库）：`python main.py --selftest 结果.txt`

打包成 exe：`python build_exe.py`（输出目录可用环境变量 `EEG_DIST` 修改）。

## 详细说明

见 [使用说明.md](使用说明.md)：完整流程、与手册各章的对应关系、注意事项。

`sample_data/` 是 EEGLAB 教程自带的示例数据（eeglab_data.set / .fdt 与 eeglab_chan32.locs），用于“手册示例数据”。
