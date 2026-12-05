<div align="center">

<img src="assets/icon.png" alt="ID Photo Studio" width="128">

# ID Photo Studio

**离线证件照制作工具。自动抠图换底，按标准规格裁剪排版，直接打印或导出。**

[![CI](https://github.com/adrian-x1/IDPhotoStudio/actions/workflows/ci.yml/badge.svg)](https://github.com/adrian-x1/IDPhotoStudio/actions/workflows/ci.yml)
[![release](https://img.shields.io/github/v/release/adrian-x1/IDPhotoStudio?color=E8B04B)](https://github.com/adrian-x1/IDPhotoStudio/releases/latest)
[![license](https://img.shields.io/github/license/adrian-x1/IDPhotoStudio?color=E8B04B)](LICENSE)
[![platform](https://img.shields.io/badge/platform-macOS%20%7C%20Windows-lightgrey)](https://github.com/adrian-x1/IDPhotoStudio/releases/latest)
[![python](https://img.shields.io/badge/python-3.13-3776AB)](https://www.python.org/downloads/)

[下载安装](#下载安装) · [功能](#功能) · [使用流程](#使用流程) · [打印说明](#打印说明) · [参与开发](docs/DEVELOPMENT.md)

</div>

<img src="docs/images/screenshot-main.png" alt="ID Photo Studio 主界面">

导入照片，自动识别人脸位置裁剪，换成白、蓝或红底，排满一张 6 寸相纸，然后打印或导出。

全部处理都在本机完成，照片不会上传到任何服务器，运行时也不需要联网。

## 功能

- **自动裁剪** — 识别人脸位置，按规格算好头顶留白和脸部占比，不用手动对齐。水平方向不是简单地按双眼居中，而是取眼、眉、鼻翼、嘴角、下颌共 15 组双侧关键点的中点共识来定中线——观感上的「正不正」主要看鼻、嘴、下巴，光对齐眼睛是不够的。没检测到人脸时退回手动裁剪，可以拖拽、滚轮或方向键微调。
- **姿态提示** — 头部倾斜、侧脸或俯仰超过 5° 时提示重拍。只提示不代劳：把整幅照片转正会连肩线和衣领一起转歪，反而更难看。
- **换底色** — 白、蓝、红三种，也可以保持原底不动。
- **十种内置规格** — 一寸、二寸、三寸、大一寸、小一寸、大二寸、小二寸、简历照、普通话水平测试、英语四六级。
- **自定义尺寸** — 宽高各自独立输入，10–152mm。上限取 4R 相纸的长边，因为再大也排不进去。
- **自定义像素** — 报名网站要求「宽 480 高 640 像素」这类电子照时，直接按像素填宽高（118–1795px），裁剪框按这个比例自动定位，导出的单张正好是填入的像素，不用再开 PS 改尺寸。
- **6 寸相纸排版** — 自动求解一张纸能排多少张，间距和边距可调（0–20mm）。裁剪线会按成品底色自动开关：白底照片印在白相纸上看不见边，自动开启；蓝底红底则关闭。手动改过之后就听你的。
- **导出与打印** — 单张与整版相纸都支持 JPEG / PNG / PDF；也能直接调系统打印。
- **高级导出** — 单张证件照可自选格式、图像质量与输出 DPI，导出前实时预估文件大小。网站限制了文件大小时，勾选「限制大小」填上限（KB），自动选不超限的最高质量。
- **色彩准确** — 手机照片常带 Display P3 等广色域配置，导入时会转换成标准 sRGB，导出和打印的颜色与原图一致，不会发灰。
- **撤销与重做** — 裁剪、旋转、换规格和底色、调整排版参数、清除照片都能单步回退，最多保留 50 步；导入新照片会清空历史。
- **键盘快捷键** — 导入、导出、打印、旋转与撤销重做均可用快捷键操作；macOS 还提供文件、编辑、照片菜单。

全部按 300 DPI 输出。

## 下载安装

到 [Releases](https://github.com/adrian-x1/IDPhotoStudio/releases/latest) 页面下载对应平台的安装包。

### macOS（Apple Silicon）

下载 `IDPhotoStudio-x.y.z-macOS-arm64.dmg`，双击打开后把 ID Photo Studio 拖进「应用程序」文件夹。

首次打开会提示「无法验证开发者」，因为安装包没有做 Apple 代码签名。绕过方法：在「应用程序」里**右键点击**它，选「打开」，再在弹窗里确认「打开」。之后就能正常双击启动了。

如果右键仍被拦，去「系统设置 → 隐私与安全性」，在底部找到被阻止的提示，点「仍要打开」。

仅支持 M 系列芯片的 Mac。Intel Mac 暂不支持，因为依赖的 mediapipe 1.0.0 没有发布 macOS x86_64 版本。

按 macOS 的惯例，点窗口红叉只是收起窗口，程序仍在运行——点程序坞图标可以唤回，Cmd+Q 才真正退出。

### Windows（x64）

下载并打开 `IDPhotoStudio-x.y.z-Windows-x64-Setup.exe`。首次安装时，可输入路径或点击「浏览」选择安装位置，也可以勾选创建桌面快捷方式。安装需要管理员权限。

SmartScreen 可能提示「未知发布者」，点「更多信息 → 仍要运行」即可。同样是没做代码签名的缘故。

## 使用流程

1. **导入** — 点顶栏右侧的「导入」，或把照片直接拖进窗口。
2. **设置规格、底色和排版** — 在右侧检查器的预览下方选择内置规格，或输入自定义毫米尺寸、像素尺寸。选择白、蓝、红会在后台抠图，选择「原底」会保留原背景。下方可调整相纸排版的间距、边距和裁剪线。
3. **微调裁剪** — 在左侧画布拖动裁剪框、滚轮缩放，或用方向键逐像素移动。画布右下角显示裁剪像素尺寸，底部居中的浮动调整条可旋转照片、切换裁剪框横竖版或重置。
4. **预览成品** — 在右侧检查器顶部切换「成品单张」和「6 寸相纸」，检查证件照和整版排版。
5. **导出或打印** — 点顶栏右侧的「导出」保存单张或整版相纸，或用「高级导出」设置单张的格式、质量、DPI 和文件大小上限。点「打印」打开系统打印窗口，应用会尝试预设 6 寸相纸。

顶栏右侧也有撤销和重做按钮。需要清空照片时，点左侧画布底部最右边的垃圾桶，已选的规格和底色会保留。

## 快捷键

| 操作 | macOS | Windows |
| --- | --- | --- |
| 导入照片 | ⌘O | Ctrl+O |
| 打开导出菜单 | ⌘E | Ctrl+E |
| 高级导出 | ⇧⌘E | Ctrl+Shift+E |
| 打印 6 寸相纸 | ⌘P | Ctrl+P |
| 向左旋转照片 | ⌘L | Ctrl+L |
| 向右旋转照片 | ⌘R | Ctrl+R |
| 撤销 | ⌘Z | Ctrl+Z |
| 重做 | ⇧⌘Z | Ctrl+Y |

输入框有焦点时，撤销用于编辑框内的文字；拖动裁剪框期间不响应撤销。

## 打印说明

右上「打印」用于 4R／4×6 英寸直打。确认时如果纸型不符，请到所选打印机的「首选项」检查纸张大小。驱动里的「适应纸张」和「无边距缩放」应关闭，才能按原尺寸输出。Windows 的 `%LOCALAPPDATA%\IDPhotoStudio\printing.log` 记录最近一次确认时的 Qt 纸型和驱动物理页尺寸。

用 EPSON L805 这类照片打印机时，驱动里的纸张类型必须选**光泽照片纸**。选普通纸会出现竖条纹和偏色。

## 命令行

`idphoto_cli.py` 提供一条最小的批处理通路，直接产出排好版的 4R 相纸 PNG：

```bash
python idphoto_cli.py 照片.jpg 一寸 白 --output-dir out
```

只支持内置规格，不支持自定义尺寸和直接打印——那些走图形界面。

## 参与开发

从源码运行、跑测试、自己打包、发布新版本，都在 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)。提交约定见 [CONTRIBUTING.md](CONTRIBUTING.md)，版本变更记录见 [CHANGELOG.md](CHANGELOG.md)。

## 技术栈

- **抠图** — Hivision MODNet，ONNX Runtime CPU 离线推理
- **人脸定位** — MediaPipe FaceLandmarker
- **界面** — PySide6

## 开源致谢

感谢 Zeyi Lin、SwanLab Team 和 HivisionIDPhotos 的贡献者。证件照换底使用他们发布的 `hivision_modnet` 权重，并适配了上游推理流程。发行包已内置模型。 [HivisionIDPhotos](https://github.com/Zeyi-Lin/HivisionIDPhotos) · [模型来源](https://github.com/Zeyi-Lin/HivisionIDPhotos/releases/tag/pretrained-model)

## 许可

本项目采用 [MIT](LICENSE)。随附的模型、改编代码和安装器语言文件的许可见 [第三方授权声明](THIRD_PARTY_NOTICES.md)。
