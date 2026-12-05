# ZF AI · Tauri 桌面外壳

新界面（`src/nexus_ai/assets/app`）不是打包出来的前端产物，而是**纯静态 HTML/CSS/ESM**：
不需要 Node 构建，Tauri 只是把它装进一个原生窗口。界面数据来自本机 Python 服务
（`main.py --serve-web`），Tauri 只负责「拉起后端 + 打开窗口」。

发布版会把 Python 后端用 PyInstaller 打成 `zf-backend.exe`，作为 Tauri
`externalBin` 一起装进安装包；装完后**不依赖本机 Python**。

## 目录

```
src-tauri/
  Cargo.toml            # tauri 2
  tauri.conf.json       # 窗口 1440×900，加载 http://127.0.0.1:8777/app
  src/main.rs           # 启动 Python 后端、等端口、退出时收尾
  icons/                # 应用图标（由 tools/make_tauri_icons.py 生成）
src/nexus_ai/assets/app # 新界面（被 Tauri 与浏览器共用）
```

## 前置条件

| 依赖 | 说明 |
| --- | --- |
| Windows 10/11 | 已内置 WebView2 运行时 |
| Python 3.11+ | 本项目的 Python 环境（已具备） |
| Rust（stable） | `rustup` 安装，需 MSVC 目标 |
| Visual Studio Build Tools | 勾选「使用 C++ 的桌面开发」 |
| Node.js 18+ | 只用于运行 Tauri CLI |

一键安装工具链（PowerShell，管理员）：

```powershell
winget install --id Rustlang.Rustup -e
winget install --id Microsoft.VisualStudio.2022.BuildTools -e `
  --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools"
```

装完后新开终端确认：`rustc -V`、`cargo -V`。

## 开发运行

```powershell
cd C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01
npm install          # 只装 @tauri-apps/cli
npm run dev          # = tauri dev
```

`main.rs` 会在 `127.0.0.1:8777` 未监听时自动执行
`python main.py --serve-web --web-port 8777`，等端口就绪后显示窗口。

可用环境变量：

- `NEXUS_PYTHON`：指定 Python 解释器。不设时依次查找 `.venv\Scripts\pythonw.exe`、
  `%LOCALAPPDATA%\Programs\Python\Python3*\pythonw.exe`（取最新版本）、`pyw.exe`，
  最后才退回 PATH 里的 `pythonw.exe`
- `ZF_BACKEND`：指定 sidecar exe，优先级高于同目录自动发现
- `NEXUS_ROOT`：指定项目根目录（默认 `src-tauri` 的上一级）
- `NEXUS_PORT`：换端口（同时要改 `tauri.conf.json` 里的窗口 `url`）

## 打包独立后端 sidecar

安装包里的 `zf-backend.exe` 来自 `packaging/sidecar.spec`（onefile，不含 PySide6）：

```powershell
python -m PyInstaller packaging\sidecar.spec --noconfirm `
  --distpath dist\sidecar --workpath build\sidecar

# Tauri externalBin 要求文件名带目标三元组
New-Item -ItemType Directory -Force src-tauri\binaries | Out-Null
Copy-Item dist\sidecar\zf-backend.exe `
  src-tauri\binaries\zf-backend-x86_64-pc-windows-msvc.exe -Force
```

`main.rs` 的查找顺序：`ZF_BACKEND` → 与 `ZFAI.exe` 同目录的
`zf-backend.exe` → 本机 Python + `main.py`。
退出时用 `taskkill /T` 结束整棵进程树，避免 PyInstaller onefile 留下 8777 端口孤儿进程。

## 打包

```powershell
$env:Path = "$env:USERPROFILE\.cargo\bin;" + $env:Path
npx tauri build --bundles nsis
```

如果打包时报 `failed to bundle project: 拒绝访问 (os error 5)`，是 NSIS 解压目录被占用：
先把已解压的完整 NSIS 目录放到 `%LOCALAPPDATA%\tauri\NSIS`（含 `makensis.exe`），
再指定缓存路径重试：

```powershell
$env:NSIS_PATH = "$env:LOCALAPPDATA\tauri\NSIS"
npx tauri build --bundles nsis
```

产物：

- 可执行文件：`src-tauri/target/release/ZFAI.exe`
- 安装包：`src-tauri/target/release/bundle/nsis/ZF AI_0.5.0_x64-setup.exe`

> 安装包已包含后端，双击安装即可运行，不要求目标机器装 Python。
> 本机 Python 只作为开发模式（`npm run dev`）的兜底。

## 没有 Rust 时怎么看界面

两种方式都不需要 Rust：

```powershell
python main.py --ui-web        # 内嵌浏览器窗口（同 Tauri 同款界面）
python tools/preview_ui.py     # 浏览器打开 http://127.0.0.1:8788/app
```


