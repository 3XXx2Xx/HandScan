# 第三方项目与素材说明

手写扫描工具是独立的本地工作台。下列资源由使用者另外安装，不随源代码或默认构建分发：

- [Handwriting Web 1.38.0](https://github.com/14790897/handwriting-web/releases/tag/v1.38.0)：通过桌面版回环 HTTP 接口调用。程序许可和字体许可相互独立。
- [MarkdownToHandwrite，634cf07](https://github.com/lyc07/markdowntohandwrite/tree/634cf07987a9c84c59f808e03f879c9d93485374)：独立 Python 进程从用户安装的目录导入；上游原创代码为 MIT，版权声明见 [LICENSE](https://github.com/lyc07/markdowntohandwrite/blob/634cf07987a9c84c59f808e03f879c9d93485374/LICENSE)。手写扫描工具调用私有排版接口，不保证兼容更新版本。
- [上游资源声明](https://github.com/lyc07/markdowntohandwrite/blob/634cf07987a9c84c59f808e03f879c9d93485374/ASSET_LICENSES.md)：SDT 轨迹数据再分发权限待核实，确认前不要打包。字体、背景、测试资产分别受各自许可约束。请只使用有权使用的字体与素材。
- 本机生成图片与再分发字体文件并非同一件事。`docs/images/` 仅收录基于项目专用演示文案制作的界面、效果与对照图，不含字库、轨迹数据或个人文档。`示例/` 下的本地渲染图和个人导出仍默认排除在 Git 与构建包之外。公开自己的成品前，请核实素材输出用途、文案权利与隐私。

Windows 构建包含 CPython、pywebview、Python.NET 以及其他 Python 运行依赖（NumPy、Pillow、OpenCV、psutil、requests 等）。界面依赖 Microsoft Edge WebView2 运行时（由系统提供），pywebview 的 Windows 组件随构建收录。构建脚本收集安装包自带的许可与声明文本到 licenses 目录。PyInstaller 仅用于构建，见 [bootloader 例外条款](https://pyinstaller.org/en/stable/license.html)。正式公开二进制前，仍应审查实际分发的动态库、证书数据与许可义务。

手写扫描工具原创代码采用 [MIT 许可证](LICENSE)。本项目的授权不改变任何第三方作品的许可，也不授予额外的素材再分发权。
