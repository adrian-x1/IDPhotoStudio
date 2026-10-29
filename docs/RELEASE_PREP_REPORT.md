# v1.1.0 发布前检查记录

本轮从 `ui-polish`（`b47f8ca`）建立 `release-prep`，完成代码、文档与本机打包检查。
`1.1.0` 仅用于本轮构建参数；CHANGELOG 保持「未发布」，发布和最终版本由维护者决定。
未 push、打 tag、合并 main 或改动已有 tag。

以下基线和打包数据来自首轮整理；后续审查修正只跑 offscreen 全量及 cocoa 打印测试，
不使用 Computer Use，也不重新打包。最新结果见第 8 节。

## 1. 基线与最终测试

环境为 Python **3.13.15**。`scripts/fetch_models.py` 的三个模型 SHA-256 全部通过；
仅安装 CPU `onnxruntime`，`pip check` 通过。

全量入口均为 `QT_QPA_PLATFORM=<平台> .venv/bin/python -u scripts/run_tests.py`：

| 轮次 | 平台 | 总数 | 通过 | 跳过 | 失败 |
| --- | --- | ---: | ---: | ---: | --- |
| 原始基线 | offscreen | 319 | 318 | 1 | 0 |
| 原始基线 | cocoa | 319 | 301 | 0 | 18 个用例，20 条失败记录 |
| 修正基线 | offscreen | 319 | 318 | 1 | 0 |
| 修正基线 | cocoa | 319 | 319 | 0 | 0 |
| 打印修复与整理后 | offscreen | 319 | 318 | 1 | 0 |
| 最终复查 | cocoa | 319 | 319 | 0 | 0 |

offscreen 唯一跳过项是专门针对 Cocoa 的标题栏顶边对齐测试；cocoa 实际执行并通过。
本机私有样片相关测试未跳过。检测、裁剪算法及标定测试未失败，相关代码和常量未改。
`grep -rn PySide6 core/` 无输出；`core/` 与本轮起点完全一致。

### cocoa 原始失败逐项说明

- A：测试仅 `show()` 后立即发事件，未等待窗口置前激活。补上 `raise_()`、
  `activateWindow()` 与 `QTest.qWaitForWindowActive()`；保留原有输入、焦点与快捷键断言。
- B：测试把 `grab()` 返回的 Retina 设备像素当逻辑像素。采样按设备像素比换算；
  文字居中容差仍为一个逻辑像素，未放宽到更多逻辑像素。
- C：测试用原生 QRadioButton，QMacStyle 的隐形布局边距挤压了固定尺寸夹具。
  在加入布局前设置 `WA_LayoutUsesWidgetRect`，让 60×30 的测试控件按自身矩形布局。
- D：真实尺寸缺陷。重置按钮固定 44px，小于 macOS 的 45px 尺寸提示。
  保留最小宽度并使用尺寸提示；原尺寸断言在两平台均通过。

| 失败用例 | 原因与处理 |
| --- | --- |
| `test_crop_overlay_uses_dark_mask_and_white_corner_marks` | B；只改显示采样测试，不改裁剪代码 |
| `test_thumb_rests_under_the_checked_segment` | C |
| `test_export_shortcuts_open_the_menu_and_advanced_export` | A |
| `test_history_buttons_follow_the_stack_and_name_the_step` | A |
| `test_importing_a_photo_starts_a_fresh_history` | A |
| `test_open_shortcut_imports_a_photo` | A |
| `test_orientation_segments_are_equal_width_with_centred_labels` | B |
| `test_out_of_range_custom_pixel_size_is_reported_in_pixels` | A |
| `test_print_shortcut_waits_for_a_sheet` | A |
| `test_rejected_custom_sizes_are_not_recorded` | A |
| `test_rotation_controls_are_accessible_segmented_pairs` | D |
| `test_rotation_shortcuts_follow_preview` | A |
| `test_spin_box_steps_undo_as_one_step` | A |
| `test_startup_leaves_the_spacing_fields_unfocused` | A |
| `test_typed_out_of_range_custom_size_is_reported_not_truncated` | A；160、200、1000 三个子测试分别计失败记录 |
| `test_undoing_a_background_change_reuses_the_matting` | A |
| `test_undoing_a_rotation_reuses_the_recorded_detection` | A |
| `test_undoing_a_spec_change_brings_back_the_manual_crop` | A |

## 2. 无打印机提示

保留 `print_sheet` 的提前返回，不创建 QPrinter 或打开系统打印对话框。
MainWindow 保持「没有可用打印机」状态栏，并创建 Information 图标的 QMessageBox，
以 `setText("没有找到打印机")` 设置主标题，`setInformativeText()` 设置操作说明，
另设置同名窗口标题并调用 `exec()`。macOS 忽略窗口标题，因此必须用主文本显示标题。
`ui/printing.py` 的 `no_printer_message()` 按 `sys.platform` 生成指定文案：
macOS 提示从系统设置添加打印机与导出 PDF；Windows 提示在设置里搜索「打印机和扫描仪」
并添加打印机，兼容 Windows 10 和 11，另提示检查 Print Spooler。两平台均给出完整的
「导出 › 6 寸相纸 › 导出 PDF」路径，句子以句号结尾。

首轮打印相关 **6 项测试在 offscreen 和 cocoa 各通过一次**。审查修正后的测试继续使用
QTest 点击打印按钮，patch `exec()` 防止阻塞，检查实际消息框的主标题、说明和图标，
验证窗口标题设置请求及 `exec()` 每次只调用一次。Qt 在 macOS 上忽略窗口标题，
所以不把 `windowTitle()` 必须非空作为跨平台断言。文案测试 patch `ui.printing.sys.platform`，
检查关键短语，不复制整段说明；成功与取消均不创建或执行消息框。
无打印机时仍验证不会构造 QPrinter 或执行打印对话框。

## 3. 整理检查

- 在项目外的临时 venv 安装 pyflakes；扫描全部 **54 个已跟踪 Python 文件，0 告警**。
  未向项目 venv 或 requirements 文件添加依赖。
- 结合标识符引用检查，未找到确定可删的 import、函数、常量、调试 print 或注释代码块，
  因此没有删除代码，也没有创建空的清理提交。
- 保留 `core/geometry.py` 中用于标定或测试的仿射工具、标定候选常量，以及 Qt 虚函数和
  数据类回调；它们有用途，不能仅因主流程没有显式调用就删除。
- CLI 与脚本中的 print 是正常输出，保留。
- `out/`、`dist/`、`build/`、`__pycache__/`、`samples/` 均已忽略，未跟踪构建产物或私有样片。
  `.gitignore` 无需修改。整理后的 offscreen 全量为 **318 通过、1 跳过**。

## 4. 文档

按 `git log main..ui-polish` 的九个提交和正文补齐 CHANGELOG 的界面层次、液态玻璃、
撤销重做、快捷键、macOS 菜单栏、禁用清除和旋转图标的反馈，并记录本轮打印提示及按钮宽度修复。
对照 `git show v1.0.0:ui/main_window.py` 及 `8343fdf` 确认，标题栏错位在本轮未发布提交中
引入并修复，已从用户变更记录删除；撤销和重做是本版新增按钮，不计入图标修复条目。
README 新增撤销说明及双平台快捷键表，没有新增未实测的性能或质量数据。

`docs/images/screenshot-main.png` 仍是旧界面，未替换。
**需要维护者提供可公开的新截图，或确认可用的非私有素材与截图方案。**
没有用 samples 截图。

## 5. macOS 打包冒烟

以下命令均成功：

```sh
APP_VERSION=1.1.0 .venv/bin/python -m PyInstaller --clean --noconfirm build.spec
bash scripts/make_dmg.sh v1.1.0
```

- `.app` 内三个模型（含 ISNet）、`specs.json`、`ui/icons/undo.svg`、`redo.svg` 齐全。
  冻结 PYZ 中包含 `ui.edit_history`，中文 Qt 翻译文件齐全。
- Info.plist 两个版本字段均为 `1.1.0`，本地化声明仍为仅 `zh_CN`。
- `tests.test_build_spec` **7 项通过**，`tests.test_windows_one_click` **5 项通过**。
  另用 `APP_VERSION=v1.1.0` 执行构建配置，确认得到 `1.1.0`。
- 直接运行 `dist/IDPhotoStudio.app/Contents/MacOS/idphoto`，20 秒时仍正常运行，随后用
  原生 ⌘Q 退出，退出码 **0**。stdout 为空，stderr 仅有 Matplotlib 字体缓存提示，
  无 Traceback 或 ImportError。首次尝试 AppleEvent 退出返回 -128；改用标准 ⌘Q 完成，
  没有强杀进程。`codesign --verify --deep --strict` 通过。

体积按文件内容合计，排除软链重复；MB 按 1,000,000 字节：

| 产物 | 字节 | MB |
| --- | ---: | ---: |
| `dist/IDPhotoStudio.app` | 624,379,177 | 624.38 |
| `dist/IDPhotoStudio-1.1.0-macOS-arm64.dmg` | 345,893,779 | 345.89 |
| 同一依赖环境构建的 main 快照 `.app` | 624,348,816 | 624.35 |

main 快照从本地 `git archive main` 提取到临时目录构建，没有切换或修改 main。
本轮 `.app` 增加 **30,361 字节（0.0049%）**。两包都只有一份实际 cv2 扩展，
大小均为 60,553,920 字节；未出现 cv2 重复打包导致的体积增长。

## 6. Windows 静态检查与保留风险

- `ui.edit_history` 经普通 import 被 PyInstaller 收集；`build.spec` 收集整个 `ui/icons`，
  安装器递归复制整个 onedir，新增模块和图标不需要额外配置。WINDOWS.md 的递归源码打包
  命令也没有排除这些新增文件。
- Release 的 Windows job 使用 Python 3.13 x64，`APP_VERSION` 接收 tag；Inno Setup 命令
  去掉 tag 的 `v` 前缀并传入 `/DAppVersion`，安装器元数据和文件名使用同一版本。
  `v1.1.0` 的传递路径成立。
- Windows 跳过 Cocoa 专属导出按钮垂直补偿和 macOS 菜单栏；关闭窗口正常退出，
  不启用 macOS 的隐藏窗口行为；翻译路径包含 Windows 的 `PySide6/translations`。
  撤销重做采用 Qt 标准键位，打印提示走 Windows 文案。未作无法在本机验证的 Windows 修复。
- **未验证 Windows 构建、安装、真实驱动、打印机离线及 Spooler 停止时的实际返回行为。**
  弹窗仅在 Qt 返回没有可用打印机时触发，不能据静态检查保证服务停止或离线必然走此分支。
- ONE-CLICK-WINDOWS.cmd 是本地 onedir 构建启动流程，不生成安装器，也不负责从 tag 注入
  安装器版本；仍直接用 unittest discover，缺少 CI 入口的看门狗。未更改该流程或版本策略。
- WINDOWS.md 保留了旧本机路径及 rembg/pymatting 排错描述；本轮仅静态检查，没有修改内部手册。
- 当前 macOS 的 hdiutil 提示所用 create 命令将被弃用，但本轮 DMG 成功生成；未改打包脚本。

## 7. 提交与真人验证

实现及用户文档提交（本记录另行提交）：

| hash | 标题 |
| --- | --- |
| `b63e497` | 让重置按钮容纳平台所需的完整宽度 |
| `02023e1` | 校正原生平台上的界面测试前提 |
| `9eec38a` | 在没有打印机时弹出添加与导出提示 |
| `00f08cb` | 补齐未发布版本的界面与打印变更 |
| `fb13931` | 说明撤销功能并列出双平台快捷键 |

以下均留给真人验收，不能由上述测试代替：

macOS：

- [ ] 用真实打印机打印 6 寸相纸，用尺确认物理尺寸。
- [ ] 没有添加打印机时，点击打印能看到指定提示弹窗。
- [ ] 文件、编辑、照片菜单及全部快捷键可用。
- [ ] 关窗后从 Dock 唤回，窗口和编辑状态正确。
- [ ] 打包后的文件对话框为中文。

Windows：

- [ ] 安装包安装和启动成功。
- [ ] EPSON L805 真实打印，驱动纸张类型必须选「光泽照片纸」，检查尺寸和颜色。
- [ ] Ctrl+Z / Ctrl+Y 正常，输入框文字撤销与照片撤销行为正确。
- [ ] 管理员执行 `net stop spooler`，确认打印提示；验收后执行 `net start spooler` 恢复。
- [ ] 检查打印机离线时的表现，确认没有卡住或误报成功。

原始日志和检查证据保存在忽略目录 `out/release-prep/`；构建产物保存在 `dist/`，均不提交。
`CLAUDE.md` 仍未跟踪且内容不变；`PLAN.md`、`docs/CODEX_PROGRESS.md` 的 SHA-256 与开工时一致。
main、origin/main、ui-polish 及所有既有 tag 均未移动。

## 8. 审查修正与本轮验证

三项问题各自提交：无打印机弹窗改用可见主标题、Windows 说明改为设置搜索路径、
用户变更记录移除未发布期间引入又修复的错位条目，并只将清除和旋转图标列为修复。
本轮没有使用 Computer Use，没有运行 cocoa 全量测试，也没有重新打包。
第 5 节的产物和打包数据仍来自首轮，不包含本次审查修改。

| 验证 | 总数 | 通过 | 跳过 | 失败 |
| --- | ---: | ---: | ---: | ---: |
| 弹窗修正后 offscreen 打印测试 | 8 | 8 | 0 | 0 |
| 文案修正后 offscreen 打印测试 | 8 | 8 | 0 | 0 |
| 最终 offscreen 全量 | 319 | 318 | 1 | 0 |
| 最终 cocoa 打印测试 | 8 | 8 | 0 | 0 |

最终验证命令：

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/python -u scripts/run_tests.py
QT_QPA_PLATFORM=cocoa .venv/bin/python -m unittest tests.test_printing tests.test_main_window -k print
```

日志保存在 `out/release-prep/review-final-offscreen.log` 和
`out/release-prep/review-print-cocoa.log`。offscreen 唯一跳过项仍为 Cocoa 专属标题栏对齐测试。
