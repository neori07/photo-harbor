//! 光屿 · Tauri 桌面版
//!
//! 职责：启动内置 Python 后台服务（sidecar），读取它输出的本地 URL，
//! 打开原生窗口加载页面；提供原生文件夹选择框与自动更新检查。
//! 所有照片数据仍由 Python 服务处理，数据目录与旧版保持一致。

use std::path::PathBuf;
use std::sync::Mutex;

use tauri::Manager;
use tauri_plugin_shell::process::CommandChild;
use tauri_plugin_shell::ShellExt;

/// 全局持有 sidecar 子进程句柄，窗口退出时一并结束。
static SIDECAR: Mutex<Option<CommandChild>> = Mutex::new(None);

/// 打开原生文件夹选择框（供前端“浏览…”按钮调用）。
#[tauri::command]
fn pick_folder(app: tauri::AppHandle, initial: Option<String>) -> Result<serde_json::Value, String> {
    use std::sync::mpsc;
    use tauri_plugin_dialog::DialogExt;

    let initial_path = initial.unwrap_or_default();
    let (tx, rx) = mpsc::channel();
    app.dialog()
        .file()
        .set_title("选择照片文件夹")
        .set_directory(PathBuf::from(&initial_path))
        .pick_folder(move |selected| {
            let _ = tx.send(selected);
        });
    // 命令在独立线程执行，等待用户选择不会阻塞 UI
    let selected = rx.recv().map_err(|e| e.to_string())?;
    let value = match selected {
        Some(path) => serde_json::json!({ "ok": true, "path": path.to_string() }),
        None => serde_json::json!({ "ok": true, "path": "", "cancelled": true }),
    };
    Ok(value)
}

/// 返回后台服务地址，前端在需要重建连接时使用。
#[tauri::command]
fn backend_url(app: tauri::AppHandle) -> Result<String, String> {
    Ok(app.state::<BackendState>().url.clone())
}

/// 检查是否有新版本，返回版本信息（不下载）。
#[tauri::command]
async fn check_update(app: tauri::AppHandle) -> Result<serde_json::Value, String> {
    use tauri_plugin_updater::UpdaterExt;
    let updater = app.updater().map_err(|e| e.to_string())?;
    match updater.check().await.map_err(|e| e.to_string())? {
        Some(update) => Ok(serde_json::json!({
            "available": true,
            "version": update.version,
            "current": update.current_version,
            "notes": update.body,
        })),
        None => Ok(serde_json::json!({ "available": false })),
    }
}

/// 下载并安装更新；安装完成后会重启应用。
#[tauri::command]
#[allow(unreachable_code)]
async fn install_update(app: tauri::AppHandle) -> Result<serde_json::Value, String> {
    use tauri_plugin_updater::UpdaterExt;
    let updater = app.updater().map_err(|e| e.to_string())?;
    let update = updater
        .check()
        .await
        .map_err(|e| e.to_string())?
        .ok_or_else(|| "当前已是最新版本".to_string())?;
    let _installed = serde_json::json!({ "installed": update.version });
    update
        .download_and_install(|_downloaded, _total| {}, || {})
        .await
        .map_err(|e| e.to_string())?;
    app.restart();
    Ok(_installed)
}

struct BackendState {
    url: String,
}

/// 启动 sidecar 并从 stdout 读取第一行 URL。
fn start_sidecar(app: &tauri::AppHandle) -> Result<(), String> {
    let sidecar = app
        .shell()
        .sidecar("photo-harbor-sidecar")
        .map_err(|e| format!("找不到后台服务：{e}"))?;

    let (mut rx, child) = sidecar.spawn().map_err(|e| format!("启动后台服务失败：{e}"))?;
    if let Ok(mut guard) = SIDECAR.lock() {
        *guard = Some(child);
    }

    // 在同一线程里同步读取第一行输出，拿到 URL 后再让窗口导航。
    // sidecar 的 stdout 只打印一行地址，之后保持静默。
    use tauri_plugin_shell::process::CommandEvent;
    let url = loop {
        match rx.blocking_recv() {
            Some(CommandEvent::Stdout(bytes)) => {
                let line = String::from_utf8_lossy(&bytes);
                if let Some(url) = line.lines().find(|l| l.trim().starts_with("http://")) {
                    break url.trim().to_string();
                }
            }
            Some(CommandEvent::Stderr(bytes)) => {
                eprintln!("[sidecar] {}", String::from_utf8_lossy(&bytes));
            }
            Some(CommandEvent::Error(err)) => return Err(format!("后台服务错误：{err}")),
            Some(CommandEvent::Terminated(status)) => {
                return Err(format!("后台服务提前退出：{status:?}"))
            }
            None => return Err("后台服务未返回地址".into()),
            _ => {}
        }
    };

    app.manage(BackendState { url: url.clone() });
    if let Some(window) = app.get_webview_window("main") {
        window
            .navigate(url.parse().map_err(|e| format!("地址无效：{e}"))?)
            .map_err(|e| format!("窗口导航失败：{e}"))?;
        window.show().map_err(|e| format!("显示窗口失败：{e}"))?;
    }
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            pick_folder,
            backend_url,
            check_update,
            install_update
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            // 后台服务启动很快（仅绑定端口），在 setup 阶段同步完成，
            // 避免窗口先显示空白页再跳转造成闪烁。
            if let Err(err) = start_sidecar(&handle) {
                eprintln!("[光屿] 后台服务启动失败：{err}");
            }
            Ok(())
        })
        .on_window_event(|_window, event| {
            if let tauri::WindowEvent::Destroyed = event {
                if let Ok(mut guard) = SIDECAR.lock() {
                    if let Some(child) = guard.take() {
                        let _ = child.kill();
                    }
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("启动光屿失败");
}
