# DevNest

Windows 本地开发工作台，集中管理多个 JDK、Python 和 Node.js 环境，发现代码项目，在同一个窗口启动服务、检查端口和使用交互式 CMD。

**[下载 Windows x64 免安装版](https://github.com/ALT-s25/devnest/releases/latest)** · [版本记录](https://github.com/ALT-s25/devnest/releases)

## 第一次使用

下载 DevNest.exe，双击启动。需要 Microsoft Edge WebView2 Runtime。程序未签名，可对照发布页的 SHA-256 校验文件。

1. 想快速体验？点击首页「启动示例」，打开内置 GitGalaxy，返回查看请求日志，再停止示例。
2. 不导入项目也可以点击顶部「终端」，输入 `where java` 和 `java -version` 查看默认版本。
3. 在「开发环境」选择目标版本，点击「环境终端」临时切换。点「用于项目」保存优先目录，对新启动的任务和会话生效，不修改系统 PATH。
4. 在「我的项目」选择父目录扫描，检查候选项目和启动命令，保存后点击「启动」。详情页展示 Git 分支、README 预览和项目体检结果。

## 使用边界

- 本地单用户工具。仅运行可信项目，启动命令和终端具有当前用户权限。默认环境检查会执行 PATH 中的工具版本命令。深度扫描读取文件信息，不启动扫描发现的程序。
- 项目、环境缓存及会话信息在 `%LOCALAPPDATA%\DevNest`，不要把密钥写进项目命令。版本和依赖检查是静态提示，可能遗漏非标准布局。
- 关闭窗口会收起到托盘。退出前保存工作，从左下角退出以关闭终端并停止工作台管理的项目。服务启停可能需要 Windows 权限。

## 源码导读

| 文件 | 功能 |
| --- | --- |
| app.py | 本地 HTTP 服务、SQLite、进程与日志管理 |
| inventory.py | 多版本发现、IDE 配置识别、项目关联 |
| workspace.py | 目录扫描、依赖检查、伪终端会话 |
| Desktop.cs | WebView2 桌面窗口和托盘 |
| index.html | 交互界面、性能曲线和 xterm.js 终端 |

## 构建与测试

使用 Windows x64、Python 3.14（含 Tk）、.NET Framework 及 WebView2 Runtime。将 [Microsoft.Web.WebView2 1.0.2903.40](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.2903.40) 解压到 sdk 文件夹，再从项目目录执行以下 PowerShell 命令。

```powershell
python -m pip install -r requirements.txt
python -m unittest
& "$env:windir\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /codepage:65001 /target:winexe /platform:x64 /win32icon:studio.ico /out:Desktop.exe /reference:sdk\lib\net462\Microsoft.Web.WebView2.Core.dll /reference:sdk\lib\net462\Microsoft.Web.WebView2.WinForms.dll Desktop.cs
python -m PyInstaller --name DevNest --windowed --onefile --icon studio.ico --collect-all winpty --add-data "Desktop.exe;." --add-data "index.html;." --add-data "galaxy.html;." --add-data "xterm.js;." --add-data "xterm.css;." --add-data "fit.js;." --add-data "sdk/lib/net462/*.dll;." --add-data "sdk/runtimes/win-x64/native/WebView2Loader.dll;." --add-data "*.txt;." app.py
```

终端使用 xterm.js、addon-fit 与 pywinpty。第三方许可见同目录的 LICENSE 和 NOTICE 文本。内置示例来自 [GitGalaxy](https://github.com/ALT-s25/git-galaxy)。
