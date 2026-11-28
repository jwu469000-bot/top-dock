# TopDock — Windows 桌面顶部悬浮工具栏

TopDock 是一个 Windows 桌面快捷启动栏。

- 在桌面上将鼠标移到主屏幕顶部即可呼出工具栏，移开后自动收起。
- 点击 `+` 或将文件拖到工具栏上，可以添加程序、快捷方式和网址。
- 右键点击图标可重命名、编辑路径和启动参数、调整位置或移除。
- 从系统托盘可以显示工具栏、添加快捷方式、固定在顶部或退出。

## 安装和启动

需要 Windows 和 Python。已在 Windows 11 和 Python 3.13 上验证。在项目目录中运行以下命令。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

安装依赖后，双击 `start_dock.vbs` 或 `start_dock.bat` 也可以启动。退出时可在系统托盘中右键点击 TopDock 图标。

## 运行测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## 本地配置

首次启动会在项目目录中创建 `config.json`，用于保存快捷方式和设置。诊断日志也存放在该目录，可能包含本机窗口标题。

## 许可证

本项目采用 MIT 许可证。详见 [LICENSE](LICENSE)。
