---
name: matplotlib-chinese-font
description: '修复或新建 Jupyter Notebook 中 matplotlib 中文显示问题（方块字/乱码）。适用于本台服务器（已安装 Noto Sans CJK SC）。在新建 Notebook 时引用此 SKILL 可确保中文字体从一开始就配置正确。'
license: MIT
allowed-tools: read_file, edit_notebook_file, run_notebook_cell, copilot_getNotebookSummary, configure_notebook
---

# Matplotlib 中文字体配置（本服务器专用）

## 服务器字体环境

本服务器已安装 Noto CJK 字体，路径如下：

| 字体文件 | 包含字体名称 | 字重 |
|---|---|---|
| `/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc` | Noto Sans CJK SC | Regular |
| `/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc` | Noto Sans CJK SC | Bold |
| `/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc` | Noto Serif CJK SC | Regular |

> **重要**：matplotlib 无法通过字体名称自动识别 `.ttc` 文件，必须使用 `FontEntry` 手动注册才能生效。仅设置 `rcParams` 而不注册字体文件会导致中文仍显示为方块。

## 标准初始化代码块

每个需要显示中文的 Notebook，**第一个代码单元格**（或 import 单元格）中必须包含以下代码：

```python
import matplotlib
import matplotlib.pyplot as plt
from matplotlib import font_manager

# 手动注册 Noto Sans CJK SC 字体（TTC 文件需要手动注册才能被 matplotlib 识别）
_noto_ttc = '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'
if not any(f.name == 'Noto Sans CJK SC' for f in font_manager.fontManager.ttflist):
    font_manager.fontManager.ttflist.append(
        font_manager.FontEntry(
            fname=_noto_ttc,
            name='Noto Sans CJK SC',
            style='normal', variant='normal',
            weight='normal', stretch='normal', size='scalable'
        )
    )

# 设置中文字体
matplotlib.rcParams['font.sans-serif'] = ['Noto Sans CJK SC', 'DejaVu Sans']
matplotlib.rcParams['axes.unicode_minus'] = False
```

## 修复已有 Notebook 的工作流

### 1. 定位问题单元格

使用 `copilot_getNotebookSummary` 获取 Notebook 结构，然后 `read_file` 读取第一个代码单元格，查找以下错误模式：

```python
# 错误模式 1：使用 SimHei（服务器上未安装）
matplotlib.rcParams['font.sans-serif'] = ['SimHei', ...]

# 错误模式 2：只设置 rcParams，没有注册字体
matplotlib.rcParams['font.sans-serif'] = ['Noto Sans CJK SC', ...]
# （缺少 FontEntry 注册步骤）

# 错误模式 3：完全没有中文字体配置
```

### 2. 修改单元格

使用 `edit_notebook_file` 将问题单元格替换为包含标准初始化代码块的版本。保留该单元格中原有的其他 import 和初始化逻辑，仅替换字体相关部分。

### 3. 重新运行

- 若 Kernel 已运行过旧的字体配置：**必须重启 Kernel**，再运行所有单元格
- 若是新启动的 Kernel（刚 configure_notebook）：直接按顺序运行所有代码单元格即可

### 4. 验证

运行第一个含图表的单元格，确认中文标题、轴标签、图例均正常显示（非方块字）。

## 新建 Notebook 时的规范

新建含中文图表的 Notebook 时，第一个代码单元格必须完整包含标准初始化代码块，**不得**使用 `SimHei` 或其他未经验证的字体名称。

## 常见错误与原因

| 现象 | 原因 | 解决方案 |
|---|---|---|
| 中文显示为方块 | 字体未注册或字体名称找不到 | 使用 `FontEntry` 手动注册 TTC 文件 |
| 修改代码后仍显示方块 | Kernel 缓存了旧的字体列表 | 重启 Kernel 再运行 |
| `SimHei` 相关 warning | 服务器未安装 SimHei | 改用 Noto Sans CJK SC |
| 负号显示为方块 | `axes.unicode_minus` 未设为 False | 添加该 rcParams 设置 |
