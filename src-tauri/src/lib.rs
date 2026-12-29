use std::process::{Child, Command};
use std::sync::Mutex;
use tauri::Manager;

struct SidecarState(Mutex<Option<Child>>);

#[tauri::command]
fn get_sidecar_url() -> String {
    "http://127.0.0.1:8765".to_string()
}

fn spawn_python_sidecar() -> Option<Child> {
    // Attempt to launch local FastAPI sidecar via uv or python if not already running externally
    let candidates = [
        ("uv", vec!["run", "--project", "backend", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8765"]),
        ("python", vec!["-m", "backend.main"]),
    ];
    for (bin, args) in candidates {
        if let Ok(child) = Command::new(bin).args(&args).spawn() {
            return Some(child);
        }
    }
    None
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .manage(SidecarState(Mutex::new(None)))
        .setup(|app| {
            if std::env::var("FOLIA_EXTERNAL_BACKEND").is_err() {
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
                let state = window.state::<SidecarState>();
                let lock_result = state.0.lock();
                if let Ok(mut guard) = lock_result {
                    if let Some(mut child) = guard.take() {
                        let _ = child.kill();
                    }
                }
            }
        })
        .invoke_handler(tauri::generate_handler![get_sidecar_url])
        .run(tauri::generate_context!())
        .expect("error while running Folia application");
}
