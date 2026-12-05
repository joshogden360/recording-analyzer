//! Chrome / Chromium over the DevTools protocol: list open tabs, mirror one with
//! `Page.startScreencast`, and record it to an MP4.
//!
//! A tab's id is `"<port>:<targetId>"`. Chrome is reached on `127.0.0.1` only, on the app's own
//! debug port ([`APP_PORT`], started by [`launch`] with a dedicated profile) or on the conventional
//! 9222 if the user already runs Chrome that way.

use base64::Engine as _;
use futures_util::{SinkExt, StreamExt};
use serde::Deserialize;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio::sync::oneshot;
use tokio::task::JoinHandle;
use tokio_tungstenite::tungstenite::Message;
use tokio_tungstenite::{connect_async, MaybeTlsStream, WebSocketStream};

use crate::process::run;
use crate::{Device, Error, Kind, Result};

/// Debug port of the Chrome this app launches. Not 9222, so it never fights a Chrome the user started.
pub const APP_PORT: u16 = 9333;
const PORTS: [u16; 2] = [APP_PORT, 9222];
/// Recordings are encoded at this constant rate; the screencast itself is sparse.
const RECORD_FPS: &str = "10";

type Ws = WebSocketStream<MaybeTlsStream<TcpStream>>;

fn cdp_error(e: impl std::fmt::Display) -> Error {
    Error::Command { tool: "chrome", stderr: e.to_string() }
}

/// Where the app keeps its own files (the dedicated Chrome profile lives here).
pub fn data_dir() -> PathBuf {
    let home = || std::env::var_os("HOME").map(PathBuf::from).unwrap_or_default();
    #[cfg(target_os = "macos")]
    return home().join("Library/Application Support/Recording Analyzer");
    #[cfg(windows)]
    return std::env::var_os("APPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join("Recording Analyzer");
    #[cfg(not(any(target_os = "macos", windows)))]
    return std::env::var_os("XDG_DATA_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| home().join(".local/share"))
        .join("recording-analyzer");
}

fn profile_dir() -> PathBuf {
    data_dir().join("chrome-profile")
}

// ---- HTTP side (/json/*) --------------------------------------------------------------------------

/// A minimal HTTP/1.1 GET. Chrome keeps the connection open, so read by Content-Length, not to EOF.
async fn http_get(port: u16, path: &str) -> Result<String> {
    let fetch = async {
        let mut stream = TcpStream::connect(("127.0.0.1", port)).await?;
        let request = format!("GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n");
        stream.write_all(request.as_bytes()).await?;
        let mut raw = Vec::new();
        let mut chunk = [0u8; 8192];
        loop {
            let n = stream.read(&mut chunk).await?;
            if n == 0 {
                break;
            }
            raw.extend_from_slice(&chunk[..n]);
            if let Some(end) = find(&raw, b"\r\n\r\n") {
                let head = String::from_utf8_lossy(&raw[..end]).to_ascii_lowercase();
                let want = head
                    .lines()
                    .find_map(|l| l.strip_prefix("content-length:"))
                    .and_then(|v| v.trim().parse::<usize>().ok());
                if want.is_some_and(|w| raw.len() >= end + 4 + w) {
                    break;
                }
            }
        }
        Ok::<_, std::io::Error>(raw)
    };
    let raw = tokio::time::timeout(Duration::from_secs(2), fetch)
        .await
        .map_err(|_| cdp_error(format!("127.0.0.1:{port} did not answer")))??;
    let text = String::from_utf8_lossy(&raw).into_owned();
    match text.split_once("\r\n\r\n") {
        Some((head, body)) if head.starts_with("HTTP/1.1 200") || head.starts_with("HTTP/1.0 200") => Ok(body.to_owned()),
        _ => Err(cdp_error(format!("127.0.0.1:{port}{path} gave an unexpected answer"))),
    }
}

fn find(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    haystack.windows(needle.len()).position(|w| w == needle)
}

#[derive(Deserialize)]
struct Target {
    id: String,
    #[serde(default)]
    title: String,
    #[serde(default)]
    url: String,
    #[serde(rename = "type")]
    kind: String,
}

fn is_user_page(t: &Target) -> bool {
    t.kind == "page" && !t.url.starts_with("devtools://") && !t.url.starts_with("chrome-extension://")
}

fn label(t: &Target) -> String {
    let title = if t.title.trim().is_empty() { t.url.as_str() } else { t.title.trim() };
    let text = if title == t.url { t.url.clone() } else { format!("{title} ({})", t.url) };
    if text.chars().count() > 90 {
        format!("{}…", text.chars().take(89).collect::<String>())
    } else {
        text
    }
}

/// Open tabs of every Chrome with a reachable debug port.
pub async fn list() -> Result<Vec<Device>> {
    let mut devices = Vec::new();
    for port in PORTS {
        let Ok(version) = http_get(port, "/json/version").await else { continue };
        let browser = serde_json::from_str::<Value>(&version)
            .ok()
            .and_then(|v| v["Browser"].as_str().map(str::to_owned))
            .map(|b| format!("{b} · :{port}"));
        let Ok(list) = http_get(port, "/json/list").await else { continue };
        let targets: Vec<Target> = serde_json::from_str(&list).map_err(|e| Error::Parse(e.to_string()))?;
        devices.extend(targets.iter().filter(|t| is_user_page(t)).map(|t| Device {
            id: format!("{port}:{}", t.id),
            kind: Kind::Browser,
            name: label(t),
            os: browser.clone(),
            state: "page".into(),
        }));
    }
    Ok(devices)
}

fn parse_id(id: &str) -> Result<(u16, &str)> {
    let (port, target) = id.split_once(':').ok_or_else(|| Error::Parse(format!("bad tab id {id}")))?;
    let port = port.parse().map_err(|_| Error::Parse(format!("bad tab id {id}")))?;
    if target.is_empty() || !target.chars().all(|c| c.is_ascii_alphanumeric() || c == '-') {
        return Err(Error::Parse(format!("bad tab id {id}")));
    }
    Ok((port, target))
}

// ---- Launching ------------------------------------------------------------------------------------

fn chrome_candidates() -> Vec<PathBuf> {
    #[cfg(target_os = "macos")]
    {
        let apps = ["Google Chrome", "Chromium", "Microsoft Edge", "Brave Browser"];
        return apps
            .iter()
            .map(|a| PathBuf::from(format!("/Applications/{a}.app/Contents/MacOS/{a}")))
            .collect();
    }
    #[cfg(windows)]
    {
        let mut out = Vec::new();
        for var in ["PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"] {
            if let Some(base) = std::env::var_os(var).map(PathBuf::from) {
                out.push(base.join(r"Google\Chrome\Application\chrome.exe"));
                out.push(base.join(r"Microsoft\Edge\Application\msedge.exe"));
            }
        }
        return out;
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        let names = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"];
        let path = std::env::var_os("PATH").unwrap_or_default();
        return std::env::split_paths(&path)
            .flat_map(|dir| names.iter().map(move |n| dir.join(n)))
            .collect();
    }
}

pub fn find_chrome() -> Option<PathBuf> {
    chrome_candidates().into_iter().find(|p| p.is_file())
}

/// Starts Chrome with a debug port and the app's own profile (never the user's), then waits for it.
/// Does nothing if the app's Chrome is already up.
pub async fn launch(url: Option<&str>) -> Result<()> {
    if http_get(APP_PORT, "/json/version").await.is_ok() {
        return Ok(());
    }
    let exe = find_chrome().ok_or(Error::ToolMissing { tool: "chrome" })?;
    let profile = profile_dir();
    tokio::fs::create_dir_all(&profile).await?;
    let mut cmd = std::process::Command::new(exe);
    cmd.arg(format!("--remote-debugging-port={APP_PORT}"))
        .arg("--remote-debugging-address=127.0.0.1")
        .arg(format!("--user-data-dir={}", profile.display()))
        .args(["--no-first-run", "--no-default-browser-check"])
        // Keep rendering (and so screencasting) when the window is covered by another app.
        .args(["--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows"])
        .arg(url.unwrap_or("about:blank"))
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null());
    // Keep Chrome alive after this app exits.
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0000_0008 | 0x0000_0200); // DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    }
    cmd.spawn()?;
    for _ in 0..40 {
        tokio::time::sleep(Duration::from_millis(250)).await;
        if http_get(APP_PORT, "/json/version").await.is_ok() {
            return Ok(());
        }
    }
    Err(cdp_error(format!(
        "Chrome started but did not open debug port {APP_PORT}. Quit any Chrome using {}, then try again",
        profile.display()
    )))
}

// ---- CDP side (websocket) -------------------------------------------------------------------------

async fn connect(id: &str) -> Result<Ws> {
    let (port, target) = parse_id(id)?;
    let (mut ws, _) = connect_async(format!("ws://127.0.0.1:{port}/devtools/page/{target}"))
        .await
        .map_err(cdp_error)?;
    // A tab that is not showing renders nothing, so it would send no frames. Bring it forward, but
    // only then: activating also raises Chrome's window over whatever the user is working in.
    if !is_visible(&mut ws).await {
        http_get(port, &format!("/json/activate/{target}")).await.ok();
    }
    Ok(ws)
}

async fn is_visible(ws: &mut Ws) -> bool {
    let ask = send(ws, 90, "Runtime.evaluate", json!({ "expression": "document.visibilityState", "returnByValue": true }));
    if ask.await.is_err() {
        return true;
    }
    let wait = async {
        while let Some(Ok(Message::Text(text))) = ws.next().await {
            if let Ok(v) = serde_json::from_str::<Value>(&text) {
                if v["id"] == 90 {
                    return v["result"]["result"]["value"] != "hidden";
                }
            }
        }
        true
    };
    tokio::time::timeout(Duration::from_secs(2), wait).await.unwrap_or(true)
}

async fn send(ws: &mut Ws, id: u64, method: &str, params: Value) -> Result<()> {
    let msg = json!({ "id": id, "method": method, "params": params }).to_string();
    ws.send(Message::Text(msg.into())).await.map_err(cdp_error)
}

fn decode(data: &str) -> Result<Vec<u8>> {
    base64::engine::general_purpose::STANDARD.decode(data).map_err(|e| Error::Parse(e.to_string()))
}

/// One CDP call, returning its `result`.
async fn call(id: &str, method: &str, params: Value) -> Result<Value> {
    let mut ws = connect(id).await?;
    send(&mut ws, 1, method, params).await?;
    let wait = async {
        while let Some(msg) = ws.next().await {
            let Message::Text(text) = msg.map_err(cdp_error)? else { continue };
            let v: Value = serde_json::from_str(&text).map_err(|e| Error::Parse(e.to_string()))?;
            if v["id"] == 1 {
                if let Some(err) = v.get("error") {
                    return Err(cdp_error(err["message"].as_str().unwrap_or("CDP error")));
                }
                return Ok(v["result"].clone());
            }
        }
        Err(cdp_error("tab closed"))
    };
    tokio::time::timeout(Duration::from_secs(10), wait)
        .await
        .map_err(|_| cdp_error(format!("{method} timed out")))?
}

pub async fn screenshot(id: &str) -> Result<Vec<u8>> {
    let result = call(id, "Page.captureScreenshot", json!({ "format": "png" })).await?;
    decode(result["data"].as_str().unwrap_or_default())
}

pub async fn open_url(id: &str, url: &str) -> Result<()> {
    call(id, "Page.navigate", json!({ "url": url })).await.map(drop)
}

/// A live `Page.startScreencast`. Chrome only sends a frame when the page changes.
pub struct Screencast {
    ws: Ws,
}

impl Screencast {
    pub async fn open(id: &str) -> Result<Self> {
        let mut ws = connect(id).await?;
        let params = json!({ "format": "jpeg", "quality": 80, "maxWidth": 1600, "maxHeight": 1600, "everyNthFrame": 1 });
        send(&mut ws, 1, "Page.startScreencast", params).await?;
        Ok(Self { ws })
    }

    /// The next JPEG frame and when it arrived. `None` once the tab or Chrome is gone.
    pub async fn next(&mut self) -> Option<(Vec<u8>, Instant)> {
        while let Some(Ok(msg)) = self.ws.next().await {
            let Message::Text(text) = msg else { continue };
            let Ok(v) = serde_json::from_str::<Value>(&text) else { continue };
            if v["method"] != "Page.screencastFrame" {
                continue;
            }
            let params = &v["params"];
            let at = captured_at(params["metadata"]["timestamp"].as_f64());
            if let Some(session) = params["sessionId"].as_i64() {
                // Chrome stops sending until each frame is acknowledged.
                send(&mut self.ws, 2, "Page.screencastFrameAck", json!({ "sessionId": session })).await.ok();
            }
            if let Ok(jpeg) = decode(params["data"].as_str().unwrap_or_default()) {
                return Some((jpeg, at));
            }
        }
        None
    }
}

/// When Chrome made the frame, as an `Instant`. It arrives some 100 to 200 ms later (encoding and the socket),
/// and a recording must show each frame when it happened, not when it was delivered. Chrome and this process
/// share a clock, so the frame's own timestamp (seconds since the Unix epoch) is used; a missing or odd one
/// falls back to the arrival time.
fn captured_at(frame_timestamp_s: Option<f64>) -> Instant {
    let now = Instant::now();
    let Some(ts) = frame_timestamp_s else { return now };
    let age = crate::mux::now_ms() as f64 / 1000.0 - ts;
    if (0.0..2.0).contains(&age) {
        now - Duration::from_secs_f64(age)
    } else {
        now
    }
}

// ---- Recording ------------------------------------------------------------------------------------

struct Captured {
    dir: PathBuf,
    /// File name and arrival time of each frame.
    frames: Vec<(String, Instant)>,
}

/// An in-progress recording of one tab.
pub struct Recording {
    stop: oneshot::Sender<()>,
    task: JoinHandle<Result<Captured>>,
    out: PathBuf,
    first_frame_ms: u64,
}

impl Recording {
    /// When the first frame arrived (ms since the Unix epoch): the moment the video's clock starts.
    pub fn first_frame_ms(&self) -> u64 {
        self.first_frame_ms
    }

    pub async fn start(id: &str, out: PathBuf) -> Result<Self> {
        let mut cast = Screencast::open(id).await?;
        // The video's clock starts at the first frame, so wait for it. Chrome sends one right away.
        let first = tokio::time::timeout(Duration::from_secs(5), cast.next())
            .await
            .map_err(|_| cdp_error("the tab sent no frames; keep it visible while recording"))?
            .ok_or_else(|| cdp_error("the tab closed"))?;
        // The first frame's own time, as the moment the video's clock starts.
        let first_frame_ms = crate::mux::now_ms() - first.1.elapsed().as_millis() as u64;
        let dir = out.with_extension("frames");
        tokio::fs::create_dir_all(&dir).await?;
        let (stop, mut stopped) = oneshot::channel::<()>();
        let task = tokio::spawn(async move {
            let mut frames = Vec::new();
            let (jpeg, at) = first;
            tokio::fs::write(dir.join("f000000.jpg"), jpeg).await?;
            frames.push(("f000000.jpg".to_owned(), at));
            loop {
                tokio::select! {
                    _ = &mut stopped => break,
                    frame = cast.next() => match frame {
                        Some((jpeg, at)) => {
                            let name = format!("f{:06}.jpg", frames.len());
                            tokio::fs::write(dir.join(&name), jpeg).await?;
                            frames.push((name, at));
                        }
                        None => break,
                    },
                }
            }
            Ok(Captured { dir, frames })
        });
        Ok(Self { stop, task, out, first_frame_ms })
    }

    /// Stops capturing and encodes the MP4. The file lasts as long as the recording did, because
    /// each frame is shown until the next one arrived and the last one until now.
    pub async fn finish(self) -> Result<PathBuf> {
        let stopped_at = Instant::now();
        self.stop.send(()).ok();
        let captured = self.task.await.map_err(|e| cdp_error(e))??;
        let result = encode(&captured, stopped_at, &self.out).await;
        tokio::fs::remove_dir_all(&captured.dir).await.ok();
        result.map(|()| self.out)
    }
}

async fn encode(captured: &Captured, stopped_at: Instant, out: &Path) -> Result<()> {
    let Some((first, _)) = captured.frames.first() else {
        return Err(cdp_error("the tab sent no frames; keep it visible while recording"));
    };
    let jpeg = tokio::fs::read(captured.dir.join(first)).await?;
    let (w, h) = jpeg_size(&jpeg).ok_or_else(|| Error::Parse("unreadable screencast frame".into()))?;
    let (w, h) = (w & !1, h & !1); // yuv420p needs even sizes

    let mut list = String::from("ffconcat version 1.0\n");
    for (i, (name, at)) in captured.frames.iter().enumerate() {
        let until = captured.frames.get(i + 1).map_or(stopped_at, |(_, next)| *next);
        let secs = until.saturating_duration_since(*at).as_secs_f64().max(0.001);
        list.push_str(&format!("file '{name}'\nduration {secs:.3}\n"));
    }
    // The concat demuxer ignores the last duration unless the file is listed once more.
    list.push_str(&format!("file '{}'\n", captured.frames[captured.frames.len() - 1].0));
    let list_path = captured.dir.join("frames.txt");
    tokio::fs::write(&list_path, list).await?;

    let filter = format!(
        "scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=white,format=yuv420p"
    );
    let list_arg = list_path.to_string_lossy().into_owned();
    let out_arg = out.to_string_lossy().into_owned();
    run(
        "ffmpeg",
        &[
            "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", &list_arg, "-vf",
            &filter, "-r", RECORD_FPS, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-movflags",
            "+faststart", &out_arg,
        ],
    )
    .await
    .map(drop)
}

/// Width and height from a JPEG's start-of-frame marker.
fn jpeg_size(jpeg: &[u8]) -> Option<(u32, u32)> {
    let mut i = 2;
    while i + 9 < jpeg.len() {
        if jpeg[i] != 0xFF {
            i += 1;
            continue;
        }
        let marker = jpeg[i + 1];
        let len = u16::from_be_bytes([jpeg[i + 2], jpeg[i + 3]]) as usize;
        if (0xC0..=0xCF).contains(&marker) && !matches!(marker, 0xC4 | 0xC8 | 0xCC) {
            let h = u16::from_be_bytes([jpeg[i + 5], jpeg[i + 6]]) as u32;
            let w = u16::from_be_bytes([jpeg[i + 7], jpeg[i + 8]]) as u32;
            return Some((w, h));
        }
        i += 2 + len;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_jpeg_size() {
        // SOI, then an SOF0 segment for 640 wide by 480 high.
        let mut jpeg = vec![0xFF, 0xD8, 0xFF, 0xC0, 0x00, 0x11, 0x08, 0x01, 0xE0, 0x02, 0x80];
        jpeg.extend([0u8; 16]);
        assert_eq!(jpeg_size(&jpeg), Some((640, 480)));
    }

    #[test]
    fn tab_ids_are_checked() {
        assert_eq!(parse_id("9333:ABC-123").unwrap(), (9333, "ABC-123"));
        assert!(parse_id("9333:../x").is_err());
        assert!(parse_id("nope").is_err());
    }

    #[test]
    fn labels_use_title_then_url() {
        let t = Target { id: "1".into(), title: "Home".into(), url: "https://a.test/".into(), kind: "page".into() };
        assert_eq!(label(&t), "Home (https://a.test/)");
        let t = Target { title: String::new(), ..t };
        assert_eq!(label(&t), "https://a.test/");
    }
}
