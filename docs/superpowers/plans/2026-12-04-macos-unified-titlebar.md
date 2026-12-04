# macOS 融合顶栏实施计划

**目标** 将红黄绿窗口控制和现有操作按钮放进同一条黑色顶栏。移除 macOS 窗口中可见的英文标题和徽标，让空白处的拖移从按下开始由 AppKit 跟踪。

**实现** 保留 AppKit 的原生窗口控制。使用 Qt 的扩展客户区让现有工具栏延伸到标题栏。Qt 在 Cocoa 的原生事件回调里收到最初的按下事件，命中顶栏空白时将原事件交给 `NSWindow.performWindowDragWithEvent:`。Windows 和 Qt offscreen 沿用基线上的布局。

**范围** `ui/main_window.py` 负责布局和转发。新增 `ui/macos_titlebar.py` 封装 AppKit 调用。布局及事件回归放在 `tests/test_main_window.py`。使用项目现有的 PySide6 和 Python 环境。

## 实施与验收

- [x] 从 `850d046` 开始，补 Cocoa 布局检查，断言黑色顶栏从窗口顶部开始，红黄绿保留，Qt 操作按钮居中，标题和徽标隐藏。保留其他平台现有的徽标断言。通过 `QT_QPA_PLATFORM=cocoa .venv/bin/python -m unittest discover -s tests -p test_main_window.py -k test_cocoa_ -v` 运行。
- [x] 复用 `48f55a1` 中已验证的 AppKit 桥接。在 Cocoa 上设置 `ExpandedClientAreaHint` 和 `NoTitleBarBackgroundHint`，使用原生统一工具栏承载红黄绿。给窗口控制预留左侧空间，沿用右侧的撤销、重做、导入、导出和打印按钮。
- [x] 复用 `48f55a1` 中从 `MainWindow.nativeEvent` 转交原始按下事件的做法。通过 Qt 的 `childAt` 确认命中顶栏本身，过滤原生按钮区域、普通按钮、全屏和弹出窗口。转交后由 AppKit 独立跟踪。保留顶栏双击处理。
- [x] 用实际的 Cocoa 窗口事件验证只在空白处把同一个按下事件交给 AppKit，并检查靠近顶栏底边的空白、导入按钮、原生控制区和顶栏以下区域。用系统注入鼠标事件验证快拖、长按后拖移及窗口轨迹。实体触控板的三指手势单独记录验证状态。
- [x] 在 Mac 打开正常入口 `.venv/bin/python main.py` 检查融合效果和原生窗口控制。运行 `QT_QPA_PLATFORM=offscreen .venv/bin/python -u scripts/run_tests.py` 和 Cocoa 回归。检查 `git diff --check`，通过后把本节点提交到 `ui-redesign`。

原始按下事件的使用方式见 [Apple AppKit 文档](https://developer.apple.com/documentation/appkit/nswindow/performdrag%28with%3A%29) 和 [Qt 6.9.3 Cocoa 事件实现](https://github.com/qt/qtbase/blob/v6.9.3/src/plugins/platforms/cocoa/qnswindow.mm)。
