use std::collections::HashMap;
use std::sync::atomic::{AtomicU32, Ordering};
use std::time::Duration;

use recan_devices::{Device, Kind, Recorder, Screencast, Toolchain};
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

#[tauri::command]
async fn record_start(state: State<'_, AppState>, kind: Kind, device_id: String) -> CmdResult<()> {
    state.recorder.start(kind, &device_id).await.map_err(err)
}

/// Stops recording and returns the MP4 bytes so the UI can queue it like a dropped file.
#[tauri::command]
async fn record_stop(state: State<'_, AppState>, device_id: String) -> CmdResult<Response> {
    let path = state.recorder.stop(&device_id).await.map_err(err)?;
    let bytes = tokio::fs::read(&path).await.map_err(|e| e.to_string())?;
    tokio::fs::remove_file(&path).await.ok();
    Ok(Response::new(bytes))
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
        ])
        .run(tauri::generate_context!())
        .expect("error while running Recording Analyzer");
}
