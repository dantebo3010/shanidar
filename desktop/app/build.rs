/// Naming the commands here makes Tauri refuse each one unless a capability allows it. Only the control window's does.
fn main() {
    let commands = &[
        "state", "use_this_pc", "join", "open_shanidar", "change", "download", "stop_download", "remove_model", "model_page",
        "use_pc", "pause_sharing", "quit", "look_up", "open_file", "share_model",
    ];
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(tauri_build::AppManifest::new().commands(commands)))
        .expect("build script failed");
}
