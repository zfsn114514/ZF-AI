//! ZF AI 的 Tauri 外壳。
//!
//! 前端是本地 Python 服务托管的网页（`/app`），这里只负责：
//! 1. 启动时拉起 Python 后端（若端口还没监听）；
//! 2. 等端口就绪后打开窗口；
//! 3. 退出时关掉自己拉起的后端进程。

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::TcpStream;
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::Manager;

const DEFAULT_PORT: u16 = 8777;

struct BackendProcess(Mutex<Option<Child>>);

fn port() -> u16 {
    std::env::var("NEXUS_PORT")
        .ok()
        .and_then(|value| value.parse().ok())
        .unwrap_or(DEFAULT_PORT)
}

fn project_root() -> PathBuf {
    if let Ok(value) = std::env::var("NEXUS_ROOT") {
        return PathBuf::from(value);
    }
    // src-tauri/ 的上一级就是项目根目录
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
}

fn python_executable(root: &PathBuf) -> PathBuf {
    if let Ok(value) = std::env::var("NEXUS_PYTHON") {
        if !value.trim().is_empty() {
            return PathBuf::from(value);
        }
    }
    let venv = root.join(".venv").join("Scripts").join("pythonw.exe");
    if venv.exists() {
        return venv;
    }
    // 常见安装位置：%LOCALAPPDATA%\Programs\Python\Python3xx\pythonw.exe
    if let Ok(local) = std::env::var("LOCALAPPDATA") {
        let base = PathBuf::from(local).join("Programs").join("Python");
        if let Ok(entries) = std::fs::read_dir(&base) {
            let mut candidates: Vec<PathBuf> = entries
                .filter_map(|entry| entry.ok())
                .map(|entry| entry.path().join("pythonw.exe"))
                .filter(|path| path.exists())
                .collect();
            candidates.sort();
            if let Some(path) = candidates.pop() {
                return path;
            }
        }
    }
    // 最后退回 Windows 的 py 启动器（避免误用 PATH 里不带依赖的解释器）
    let launcher = PathBuf::from("pyw.exe");
    let has_launcher = Command::new(&launcher)
        .arg("-c")
        .arg("import sys")
        .status()
        .map(|status| status.success())
        .unwrap_or(false);
    if has_launcher {
        return launcher;
    }
    PathBuf::from("pythonw.exe")
}

fn already_running(port: u16) -> bool {
    TcpStream::connect(("127.0.0.1", port)).is_ok()
}

/// 安装包里的独立后端（PyInstaller sidecar），没有才退回本机 Python。
fn backend_sidecar() -> Option<PathBuf> {
    if let Ok(value) = std::env::var("ZF_BACKEND").or_else(|_| std::env::var("NEXUS_BACKEND")) {
        let path = PathBuf::from(value);
        if path.is_file() {
            return Some(path);
        }
    }
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?;
    for name in [
        "zf-backend.exe",
        "zf-backend-x86_64-pc-windows-msvc.exe",
        // 兼容旧安装包里的后端文件名
        "nexus-backend.exe",
        "nexus-backend-x86_64-pc-windows-msvc.exe",
    ] {
        let candidate = dir.join(name);
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    None
}

fn spawn_sidecar(port: u16, sidecar: &PathBuf) -> Option<Child> {
    let mut command = Command::new(sidecar);
    command
        .current_dir(sidecar.parent().unwrap_or_else(|| std::path::Path::new(".")))
        .arg("--serve-web")
        .arg("--web-port")
        .arg(port.to_string());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }

    match command.spawn() {
        Ok(child) => Some(child),
        Err(error) => {
            eprintln!("启动内置后端失败：{error}");
            None
        }
    }
}

fn wait_for_port(port: u16, timeout: Duration) -> bool {
    let started = Instant::now();
    while started.elapsed() < timeout {
        if already_running(port) {
            return true;
        }
        std::thread::sleep(Duration::from_millis(220));
    }
    false
}

fn spawn_backend(port: u16) -> Option<Child> {
    if already_running(port) {
        return None;
    }
    if let Some(sidecar) = backend_sidecar() {
        if let Some(child) = spawn_sidecar(port, &sidecar) {
            return Some(child);
        }
    }

    let root = project_root();
    let mut command = Command::new(python_executable(&root));
    command
        .current_dir(&root)
        .arg("main.py")
        .arg("--serve-web")
        .arg("--web-port")
        .arg(port.to_string());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }

    match command.spawn() {
        Ok(child) => Some(child),
        Err(error) => {
            eprintln!("启动 Python 后端失败：{error}");
            None
        }
    }
}

fn kill_backend(child: &mut Child) {
    // PyInstaller onefile 会再起一个子进程；只 kill 直接子进程会留下孤儿后端，
    // 端口 8777 被占着，下次启动就会连到旧代码。Windows 上整棵树一起结束。
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let _ = Command::new("taskkill")
            .arg("/PID")
            .arg(child.id().to_string())
            .arg("/T")
            .arg("/F")
            .creation_flags(CREATE_NO_WINDOW)
            .status();
    }
    let _ = child.kill();
    let _ = child.wait();
}

fn main() {
    let port = port();
    let child = spawn_backend(port);
    if !wait_for_port(port, Duration::from_secs(40)) {
        eprintln!("后端在 40 秒内没有就绪，窗口可能显示空白。");
    }

    tauri::Builder::default()
        .manage(BackendProcess(Mutex::new(child)))
        .setup(move |app| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::Destroyed = event {
                if let Some(state) = window.try_state::<BackendProcess>() {
                    if let Ok(mut guard) = state.0.lock() {
                        if let Some(mut child) = guard.take() {
                            kill_backend(&mut child);
                        }
                    }
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("ZF AI 启动失败");
}
