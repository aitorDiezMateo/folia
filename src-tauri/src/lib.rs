use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::Duration;
use tauri::Manager;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

struct SidecarState(Mutex<Option<Child>>);

#[tauri::command]
fn get_sidecar_url() -> String {
    "http://127.0.0.1:8765".to_string()
}

fn backend_already_listening() -> bool {
    let addr: SocketAddr = "127.0.0.1:8765".parse().expect("valid loopback address");
    TcpStream::connect_timeout(&addr, Duration::from_millis(250)).is_ok()
}

fn sidecar_binary_path() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?;
    let name = if cfg!(target_os = "windows") {
        "folia-sidecar.exe"
    } else {
        "folia-sidecar"
    };
    let candidate = dir.join("sidecar").join(name);
    if candidate.is_file() {
        Some(candidate)
    } else {
        None
    }
}

fn configure_no_window(cmd: &mut Command) -> &mut Command {
    #[cfg(target_os = "windows")]
    {
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd
}

fn spawn_python_sidecar() -> Option<Child> {
    // 1. Prefer the bundled service, in its folder next to the Tauri executable.
    if let Some(bin_path) = sidecar_binary_path() {
        let mut cmd = Command::new(bin_path);
        configure_no_window(&mut cmd);
        if let Ok(child) = cmd.spawn() {
            return Some(child);
        }
    }

    // 2. Fallback for local source development.
    let candidates = [
        (
            "uv",
            vec![
                "run",
                "--project",
                "backend",
                "uvicorn",
                "backend.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8765",
            ],
        ),
        ("python", vec!["-m", "backend.main"]),
    ];
    for (bin, args) in candidates {
        let mut cmd = Command::new(bin);
        cmd.args(&args);
        configure_no_window(&mut cmd);
        if let Ok(child) = cmd.spawn() {
            return Some(child);
        }
    }
    None
}

fn kill_sidecar(child: &mut Child) {
    #[cfg(target_os = "windows")]
    {
        let pid = child.id().to_string();
        let mut tk = Command::new("taskkill");
        tk.args(["/F", "/T", "/PID", &pid]);
        configure_no_window(&mut tk);
        let _ = tk.status();
    }
    let _ = child.kill();
    let _ = child.wait();
}

fn stop_managed_sidecar(app_handle: &tauri::AppHandle) {
    let state = app_handle.state::<SidecarState>();
    let lock_result = state.0.lock();
    if let Ok(mut guard) = lock_result {
        if let Some(mut child) = guard.take() {
            kill_sidecar(&mut child);
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .manage(SidecarState(Mutex::new(None)))
        .setup(|app| {
            if std::env::var("FOLIA_EXTERNAL_BACKEND").is_err() && !backend_already_listening() {
                if let Some(child) = spawn_python_sidecar() {
                    let state = app.state::<SidecarState>();
                    let lock_result = state.0.lock();
                    if let Ok(mut guard) = lock_result {
                        *guard = Some(child);
                    }
                }
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::Destroyed = event {
                let handle = window.app_handle();
                stop_managed_sidecar(handle);
            }
        })
        .invoke_handler(tauri::generate_handler![get_sidecar_url])
        .build(tauri::generate_context!())
        .expect("error while building Folia application");

    app.run(|app_handle, event| {
        if let tauri::RunEvent::Exit = event {
            stop_managed_sidecar(app_handle);
        }
    });
}
