use std::collections::HashMap;
use std::sync::atomic::{AtomicU32, Ordering};
use std::time::Duration;

use recan_devices::{now_ms, Device, Kind, Narration, Recorder, Screencast, Toolchain};
use tauri::ipc::{Channel, InvokeResponseBody, Response};
use tauri::State;
use tokio::sync::Mutex;
use tokio::task::JoinHandle;

type CmdResult<T> = Result<T, String>;

fn err(e: recan_devices::Error) -> String {
    e.to_string()
}

#[derive(Default)]
struct AppState {
    recorder: Recorder,
    streams: Mutex<HashMap<u32, JoinHandle<()>>>,
    next_stream: AtomicU32,
}

#[tauri::command]
async fn toolchain() -> Toolchain {
    recan_devices::toolchain().await
}

#[tauri::command]
async fn list_devices() -> Vec<Device> {
    recan_devices::list_devices().await
}

/// Polls screenshots and pushes raw PNG bytes to the webview.
/// adb screencap / simctl screenshot top out around 3–8 fps; enough to see state, not for smooth video.
#[tauri::command]
async fn stream_start(
    state: State<'_, AppState>,
    kind: Kind,
    device_id: String,
    fps: Option<u32>,
    on_frame: Channel,
) -> CmdResult<u32> {
    let id = state.next_stream.fetch_add(1, Ordering::Relaxed);
    let period = Duration::from_millis(1000 / u64::from(fps.unwrap_or(6).clamp(1, 15)));
    let task = tokio::spawn(async move {
        if kind == Kind::Browser {
            // Chrome pushes frames when the page changes, so there is nothing to poll.
            stream_screencast(&device_id, &on_frame).await;
            return;
        }
        let mut tick = tokio::time::interval(period);
        tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        loop {
            tick.tick().await;
            match recan_devices::screenshot(kind, &device_id).await {
                Ok(png) => {
                    if on_frame.send(InvokeResponseBody::Raw(png)).is_err() {
                        break;
                    }
                }
                Err(_) => tokio::time::sleep(Duration::from_millis(500)).await,
            }
        }
    });
    state.streams.lock().await.insert(id, task);
    Ok(id)
}

/// Forwards a tab's screencast, reconnecting if the connection drops while the pane is still open.
async fn stream_screencast(device_id: &str, on_frame: &Channel) {
    loop {
        if let Ok(mut cast) = Screencast::open(device_id).await {
            while let Some((jpeg, _)) = cast.next().await {
                if on_frame.send(InvokeResponseBody::Raw(jpeg)).is_err() {
                    return;
                }
            }
        }
        tokio::time::sleep(Duration::from_secs(1)).await;
    }
}

#[tauri::command]
async fn stream_stop(state: State<'_, AppState>, stream_id: u32) -> CmdResult<()> {
    if let Some(task) = state.streams.lock().await.remove(&stream_id) {
        task.abort();
    }
    Ok(())
}

#[tauri::command]
async fn screenshot(kind: Kind, device_id: String) -> CmdResult<Response> {
    recan_devices::screenshot(kind, &device_id)
        .await
        .map(Response::new)
        .map_err(err)
}

/// Starts the app's own Chrome (dedicated profile, debug port on localhost) if it is not running.
#[tauri::command]
async fn launch_browser(url: Option<String>) -> CmdResult<()> {
    recan_devices::launch_browser(url.as_deref()).await.map_err(err)
}

#[tauri::command]
async fn tap(kind: Kind, device_id: String, x: u32, y: u32) -> CmdResult<()> {
    recan_devices::tap(kind, &device_id, x, y).await.map_err(err)
}

/// Starts recording. Returns when the first video frame was captured (ms since the Unix epoch), which
/// the UI never needs to read but a narration is lined up against.
#[tauri::command]
async fn record_start(state: State<'_, AppState>, kind: Kind, device_id: String) -> CmdResult<u64> {
    state.recorder.start(kind, &device_id).await.map_err(err)
}

/// Keeps a narration the page recorded (raw bytes in the request body) and returns where it is.
/// The `x-audio-ext` header names the container, e.g. `webm` or `mp4`.
#[tauri::command]
async fn save_audio(request: tauri::ipc::Request<'_>) -> CmdResult<String> {
    let tauri::ipc::InvokeBody::Raw(bytes) = request.body() else {
        return Err("expected the audio as raw bytes".into());
    };
    let ext: String = request
        .headers()
        .get("x-audio-ext")
        .and_then(|v| v.to_str().ok())
        .map(|v| v.chars().filter(char::is_ascii_alphanumeric).take(5).collect())
        .filter(|v: &String| !v.is_empty())
        .unwrap_or_else(|| "webm".into());
    let dir = recan_devices::recordings_dir();
    tokio::fs::create_dir_all(&dir).await.map_err(|e| e.to_string())?;
    let path = dir.join(format!("narration-{}.{ext}", now_ms()));
    tokio::fs::write(&path, bytes).await.map_err(|e| e.to_string())?;
    Ok(path.to_string_lossy().into_owned())
}

/// Stops recording and returns the MP4 bytes so the UI can queue it like a dropped file. With a
/// narration (a path from `save_audio` and when its microphone started), it is muxed in first.
#[tauri::command]
async fn record_stop(
    state: State<'_, AppState>,
    device_id: String,
    audio_path: Option<String>,
    audio_started_ms: Option<u64>,
) -> CmdResult<Response> {
    let narration = match (audio_path, audio_started_ms) {
        (Some(path), Some(started_ms)) => {
            let path = std::path::PathBuf::from(path);
            if !path.starts_with(recan_devices::recordings_dir()) {
                return Err("the narration must come from save_audio".into());
            }
            Some(Narration { path, started_ms })
        }
        _ => None,
    };
    let narration_file = narration.as_ref().map(|n| n.path.clone());
    let result = state.recorder.stop_with(&device_id, narration).await;
    if let Some(file) = narration_file {
        tokio::fs::remove_file(file).await.ok();
    }
    let path = result.map_err(err)?;
    let bytes = tokio::fs::read(&path).await.map_err(|e| e.to_string())?;
    tokio::fs::remove_file(&path).await.ok();
    Ok(Response::new(bytes))
}

/// Test hook: the name of the audio file named by `RA_NARRATION_FILE`, if any. The narration setting then
/// offers it in place of the microphone, so the whole path can be tried without speaking or a privacy prompt.
#[tauri::command]
fn narration_test_file() -> Option<String> {
    let path = std::env::var_os("RA_NARRATION_FILE")?;
    std::path::Path::new(&path).file_name().map(|n| n.to_string_lossy().into_owned())
}

#[tauri::command]
async fn read_narration_test() -> CmdResult<Response> {
    let path = std::env::var_os("RA_NARRATION_FILE").ok_or("RA_NARRATION_FILE is not set")?;
    tokio::fs::read(path).await.map(Response::new).map_err(|e| e.to_string())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .manage(AppState::default())
        .invoke_handler(tauri::generate_handler![
            toolchain,
            list_devices,
            stream_start,
            stream_stop,
            screenshot,
            launch_browser,
            tap,
            record_start,
            record_stop,
            save_audio,
            narration_test_file,
            read_narration_test,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Recording Analyzer");
}
