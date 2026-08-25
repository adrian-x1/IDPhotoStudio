# v1.0.0 功能补齐 — 高级导出、裁切线自动判定、macOS 关窗行为

> 状态：已批准，待执行。执行者按 §5 的顺序推进，每步跑一次全量测试再进下一步。
> 本文档自包含。算法层的两轮重构见 [MIDLINE_ANCHOR_PLAN.md](MIDLINE_ANCHOR_PLAN.md)，
> 本轮不碰几何与裁剪算法。

---

## 1. Context

算法层已定稿（水平定位由面部中轴决定、纵向由眼睑质心 + `EYE_LINE`、roll 只告警）。
本轮补三个产品功能，之后打包 v1.0.0（Mac + Windows）。

**当前基线**：`aff1f1a`，**200 tests / OK (skipped=1)**。
那条 skip 是既有的 `test_cocoa_header_action_buttons_share_the_same_top_edge`
（macOS Cocoa 布局回归），与本轮无关。

---

## 2. 已核实的现状（写规划前实测，2026-08-24）

**[E3] JPEG 导出已经完整存在，不需要"添加"。**
`ui/main_window.py:503/509` 导出菜单里单张与相纸各有一个「导出 JPEG」，默认文件名
`.jpg`，过滤器 `JPEG 图像 (*.jpg *.jpeg)`；底层 `core/export.py:15` 的 `export_jpeg`
是 quality 95、`subsampling=0`（4:4:4 无色度抽样）、写入 300 DPI 元数据。
**本轮要做的是让这些参数可调，不是新增格式。**

**[E3] 应用没有 `QMenuBar`，但 Qt 在 macOS 上自动创建了应用菜单，其中有 "Quit"。**
实测枚举菜单栏：`Apple, Python`；应用菜单项含 `Services / Hide / Show All / Quit Python`。
所以把关窗改成隐藏之后，**退出路径本来就在**（Cmd+Q / 应用菜单），不必额外加菜单栏。
注意实测时应用名显示为 `Python`、菜单项为英文，那是从 `.venv` 直接跑的假象，
打包成 .app 后由 bundle 名与 `CFBundleLocalizations` 决定。

**[E2] ★关键★ "左右上角肯定是背景色"这个前提，在 5 张真实样片里有 2 张不成立。**

取样 patch = 短边 1%（最小 8px）的均值：

| 样片 | 左上 RGB | 右上 RGB | 判读 |
|---|---|---|---|
| 微信…6_290 | (157, 196, 240) | (245, 242, 234) | **两角矛盾**：左偏蓝、右近白 |
| 微信…7_290 | (229, 229, 228) | (156, 139, 112) | **两角矛盾**：右为棕色，疑似头发/杂物入镜 |
| 微信…8_290 | (88, 145, 202) | (84, 139, 195) | 一致，蓝底 |
| 微信…11_290 | (65, 143, 217) | (65, 143, 217) | 一致，蓝底（几乎正好等于 `BACKGROUND_COLORS` 的蓝 `(67,142,219)`） |
| Question image.png | (254, 254, 254) | (254, 254, 254) | 一致，纯白 |

**推论**：单角取样不可靠，必须要求**两角同时判为白、且彼此一致**；不一致即视为"拿不准"，
默认关闭裁切线（用户仍可手动开）。宁可少开，不可误开。
Scope: 上述 5 张 / 2026-08-24。

**[E1] `mm↔px` 转换只允许在 `core/units.py`（`AGENTS.md:20`）。**
DPI 目前是该模块的常量 `DPI = 300`，`mm_to_px(mm)` 无参数。高级导出要支持改 DPI，
只能给 `mm_to_px` 增加可选 `dpi` 参数，**不得在别处重新推导换算**。

---

## 3. 三个功能的设计

### 3.1 高级导出对话框

新建 `ui/export_dialog.py`。入口：导出菜单末尾新增「高级导出…」。
现有五个快捷导出项**全部保留不动**（它们是常用路径，不要为了新功能牺牲它们）。

对话框参数：

| 参数 | 取值 | 默认 |
|---|---|---|
| 导出对象 | 单张证件照 / 6 寸相纸 | 相纸 |
| 格式 | JPG / PNG / PDF | JPG |
| JPEG 质量 | 60–100 滑块 | **95**（现有硬编码值，不许改默认） |
| DPI | 150 / 200 / 300 / 600 | **300**（管线原生值） |
| 裁切线 | 勾选框（仅相纸对象可用） | 跟随主界面当前状态 |
| 预估文件大小 | 只读，随参数变化 | — |

**DPI 的语义必须写清**：管线原生就是 300 DPI，选低于 300 是真实降采样（文件更小），
选 600 是放大、**不增加任何细节**，UI 上要有一行说明，不许让用户误以为能提高画质。

`core/units.py` 增加可选参数：`def mm_to_px(mm: float, dpi: int = DPI) -> int`。
现有全部调用点行为不变。

`core/export.py`：
- 三个 `export_*` 增加 `dpi: int = OUTPUT_DPI`，写入对应的 DPI 元数据
- 新增 `resample_to_dpi(image, width_mm, height_mm, dpi)`：按 `mm_to_px(mm, dpi)` 重采样，
  物理尺寸不变、像素尺寸随 DPI 变。**必须走 `mm_to_px`**，不许自己算
- 新增 `estimate_export_bytes(image, fmt, **options) -> int`：编码到 `BytesIO` 取长度。
  放在 core/ 是为了能脱离 UI 单测

预估大小在参数变化后**去抖**再算（`ui/main_window.py` 的 `_layout_refine_timer` 是现成
的去抖先例）；相纸 JPEG 编码一次约几十毫秒，不要每次滑动都算。

### 3.2 裁切线自动判定

**判据（用户已决策）：跟随成片底色，而不是原图底色。**
裁切线要解决的是「成片边缘在白相纸上看不见」，而成片底色是界面上选的。

```
成片底色 = 白        → 开
成片底色 = 蓝 / 红   → 关
成片底色 = 原底      → 看首次导入时原图左右上角的取样结果
```

新建 `core/background.py`（纯图像分析，无 UI、无 PySide6）：

```python
def is_white_backdrop(image) -> bool
```

- patch 边长 = `max(8, round(min(width, height) * 0.01))`
- 取左上、右上两个 patch 的 RGB 均值
- 单角判为白的条件：`min(r,g,b) >= 230` 且 `max(r,g,b) - min(r,g,b) <= 15`
- **两角都判为白才返回 True**，否则 False（§2 实测：2/5 样片两角矛盾）
- 阈值来源与 n=5 写进注释，标明待更大样本复算

UI 接线（`ui/main_window.py`）：

- 首次导入图片时对 `self._original_source_image` 采样一次，结果存 
  `self._original_backdrop_is_white`。**只在导入时采样** —— 旋转、换规格、换底色都不重采样，
  这正是「旋转图片不改变裁切线状态」的实现方式
- 底色选择变化时重算一次自动判定
- **用户手动动过复选框后锁定**：置 `self._cut_lines_user_overridden = True`，
  自动判定不再插手，直到导入新图片时重置为 `False`
- **未导入照片时默认关闭**（现在是 `setChecked(True)` 硬开，:653）

**实现陷阱**：程序调用 `setChecked()` 会触发 `toggled` 信号，若不加防护会被误判成
"用户手动操作"而立刻锁定。必须用 `blockSignals` 或一个 `_applying_auto_cut_lines` 标志隔开。

CLI (`idphoto_cli.py`) 的 `--no-cut-lines` 保持现状不变，命令行不引入自动判定。

### 3.3 macOS 关窗只隐藏窗口

`main.py`：macOS 上 `app.setQuitOnLastWindowClosed(False)`。

`MainWindow`：
- 新增实例属性 `hide_on_close`，构造时默认 `sys.platform == "darwin"`，**可由参数覆盖**
- `closeEvent`：`hide_on_close` 为真时 `event.ignore()` + `self.hide()`；否则维持现状
- Dock 图标点击唤回：监听 `QApplication.applicationStateChanged`，
  状态变为 `ApplicationActive` 且窗口隐藏时 `show()` + `raise_()` + `activateWindow()`

**★必须处理的连带问题★**：`closeEvent` 现在承担线程池清理
（`self._thread_pool.clear()`，:1841-1844）。改成隐藏后这段不再执行，真正退出时
就会漏清理。本仓有前科：`08789ae`「修复 macOS CI 挂死：测试泄漏的真实抠图 worker
饿死了后续测试」。**清理必须迁到 `QApplication.aboutToQuit`**。

**★测试上的地雷★**：`tests/test_main_window.py` 的 `tearDown` 调 `self.window.close()`，
而测试就跑在 macOS 上。若 `hide_on_close` 默认为真，`close()` 只会隐藏，窗口不析构、
线程池不清理，重演 `08789ae` 那次挂死。
**`setUp` 里必须显式构造 `MainWindow(hide_on_close=False)`**，并另外补专门的测试用例
覆盖 `hide_on_close=True` 的分支。

---

## 4. Constraints

沿用既有硬约束：`core/` 禁止 `PySide6` import；mm↔px 只在 `core/units.py`；
排版数量必须求解；`PLAN.md` 只读；提交中文祈使句无前缀、**不加 Co-Authored-By**；
既有 tag 不许移动；UI 与 CLI 保持同构（本轮 CLI 只受 3.1 的 DPI 影响，裁切线自动判定
不进 CLI）。

---

## 5. Implementation Order

每步一个可独立 revert 的提交，每步跑一次全量测试。

1. **macOS 关窗隐藏** —— 含线程池清理迁到 `aboutToQuit`、`hide_on_close` 可测试开关、
   `tearDown` 适配。放第一是因为它动的是所有 UI 测试运行其上的基础设施。
2. **裁切线自动判定** —— `core/background.py` + 单测，再接 UI。
3. **高级导出** —— `core/units.py` 的 dpi 参数、`core/export.py` 扩展、
   `ui/export_dialog.py`。最大的一步，放最后。

---

## 6. 验收标准

| 项 | 门槛 |
|---|---|
| 全量测试 | 全绿，基线 200 |
| `grep -rn PySide6 core/` | 无输出 |
| 生产路径旋转次数 | 仍为 0（本轮不碰几何） |
| 5 张样片的裁剪几何 | 与 `aff1f1a` 逐张完全一致（本轮不许改变成片构图） |
| `is_white_backdrop` 在 5 张样片上 | 仅 `Question image.png` 为 True |
| JPEG 默认质量 | 仍为 95，默认 DPI 仍为 300 |
| macOS `hide_on_close=True` 分支 | 有专门测试覆盖，且 `tearDown` 不泄漏 worker |

**必须真人确认（AI 不得代为断言）**：
1. macOS 点红叉后窗口消失、进程仍在；点 Dock 图标窗口回来且内容与状态保持
2. Cmd+Q 能真正退出，退出后无残留进程
3. Windows 上点关闭仍然是退出（不受本轮影响）
4. 导入白底照片自动勾上裁切线；导入蓝底照片不勾；手动改过之后不再被自动改写
5. 高级导出各参数组合导出的文件能被看图软件与打印店正常打开，DPI 元数据正确

---

## 7. 已知风险与未决

- `is_white_backdrop` 的阈值基于 n=5，且 5 张里只有 1 张是白底样本。真实白底照片的
  角落可能有渐变布光、阴影、褶皱，阈值需要更多样本复算。
- 600 DPI 导出是放大，不增加细节。若用户误解会产生"高 DPI = 更清晰"的错觉，
  UI 文案是唯一防线。
- `applicationStateChanged` 唤回窗口的行为 **Not verified** —— 需在真机上确认
  Dock 点击确实能把隐藏的窗口叫回来。若不生效，退路是加一个显式的 Dock 菜单项或
  `QSystemTrayIcon`，那是新机制，要单独提出来定。
- 打包 v1.0.0 时 macOS 应用菜单的显示名与本地化由 `build.spec` 的 bundle 配置决定，
  与本轮代码改动无关，但发版前要在 .app 里确认一次。
