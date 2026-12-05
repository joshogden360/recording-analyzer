use std::collections::HashMap;
use std::path::PathBuf;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::process::Child;
use tokio::sync::Mutex;

use crate::browser;
use crate::mux::{mux_narration, now_ms, Narration};
use crate::process::{self, run};
use crate::{recordings_dir, Error, Kind, Result};

enum Backend {
    /// A recorder process: `adb screenrecord` or `simctl io recordVideo`.
    Process {
        child: Child,
        /// Android records on-device first; this is the path to pull afterwards.
        remote: Option<String>,
    },
    /// Screencast frames collected from a Chrome tab and encoded on stop.
    Browser(browser::Recording),
}

struct Active {
    kind: Kind,
    backend: Backend,
    local: PathBuf,
    /// When the first video frame was captured (ms since the Unix epoch), as well as it can be known.
    video_started_ms: u64,
}

/// Tracks one in-progress screen recording per device.
#[derive(Default)]
pub struct Recorder {
    active: Mutex<HashMap<String, Active>>,
}

impl Recorder {
    pub fn new() -> Self {
        Self::default()
    }

    pub async fn is_recording(&self, id: &str) -> bool {
        self.active.lock().await.contains_key(id)
    }

    /// Starts recording and returns when the first video frame was captured, in milliseconds since the
    /// Unix epoch. A narration recorded alongside is lined up against this.
    pub async fn start(&self, kind: Kind, id: &str) -> Result<u64> {
        let mut active = self.active.lock().await;
        if active.contains_key(id) {
            return Err(Error::AlreadyRecording(id.to_owned()));
        }
        tokio::fs::create_dir_all(recordings_dir()).await?;
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or_default();
        let safe_id: String = id
            .chars()
            .map(|c| if c.is_ascii_alphanumeric() { c } else { '-' })
            .collect();
        let file = format!("{}-{safe_id}-{stamp}.mp4", label(kind));
        let local = recordings_dir().join(&file);

        let entry = match kind {
            Kind::Android => {
                let remote = format!("/sdcard/{file}");
                // screenrecord stops by itself at 180s; long sessions should be split.
                let child = process::spawn(
                    "adb",
                    &["-s", id, "shell", "screenrecord", "--bit-rate", "8000000", &remote],
                )?;
                let started = wait_for_remote_file(id, &remote).await;
                Active { kind, backend: Backend::Process { child, remote: Some(remote) }, local, video_started_ms: started }
            }
            Kind::Ios => {
                let path = local.to_string_lossy().into_owned();
                let mut child = process::spawn(
                    "xcrun",
                    &["simctl", "io", id, "recordVideo", "--codec=h264", "--force", &path],
                )?;
                let started = wait_for_recording_started(&mut child).await;
                Active { kind, backend: Backend::Process { child, remote: None }, local, video_started_ms: started }
            }
            Kind::Browser => {
                let recording = browser::Recording::start(id, local.clone()).await?;
                let started = recording.first_frame_ms();
                Active { kind, backend: Backend::Browser(recording), local, video_started_ms: started }
            }
        };
        let started = entry.video_started_ms;
        active.insert(id.to_owned(), entry);
        Ok(started)
    }

    /// Stops the recording and returns the local MP4 path.
    pub async fn stop(&self, id: &str) -> Result<PathBuf> {
        self.stop_with(id, None).await
    }

    /// Like [`stop`](Self::stop), and puts the narration into the MP4 first when there is one.
    pub async fn stop_with(&self, id: &str, narration: Option<Narration>) -> Result<PathBuf> {
        let entry = self
            .active
            .lock()
            .await
            .remove(id)
            .ok_or_else(|| Error::NotRecording(id.to_owned()))?;

        match (entry.kind, entry.backend) {
            (Kind::Android, Backend::Process { mut child, remote }) => {
                // Signal the on-device recorder, not the local adb client, so the MP4 is finalized.
                run("adb", &["-s", id, "shell", "pkill", "-INT", "screenrecord"]).await.ok();
                wait_or_kill(&mut child, Duration::from_secs(5)).await;
                let remote = remote.as_deref().unwrap_or_default();
                let local = entry.local.to_string_lossy().into_owned();
                run("adb", &["-s", id, "pull", remote, &local]).await?;
                run("adb", &["-s", id, "shell", "rm", "-f", remote]).await.ok();
            }
            (_, Backend::Process { mut child, .. }) => {
                process::interrupt(&child)?;
                wait_or_kill(&mut child, Duration::from_secs(10)).await;
            }
            (_, Backend::Browser(recording)) => {
                recording.finish().await?;
            }
        }

        if tokio::fs::metadata(&entry.local).await.is_err() {
            return Err(Error::Parse("recorder did not produce a file".into()));
        }
        if let Some(narration) = narration {
            mux_narration(&entry.local, &narration, entry.video_started_ms).await?;
        }
        eprintln!("recording finished: {} audio_track={}", entry.local.display(), crate::mux::has_audio(&entry.local).await);
        Ok(entry.local)
    }
}

/// simctl prints "Recording started" once it is capturing frames. Keeps draining its output afterwards:
/// closing the pipe early could kill it before the file is finished.
async fn wait_for_recording_started(child: &mut Child) -> u64 {
    use tokio::io::{AsyncBufReadExt, BufReader};
    let Some(stderr) = child.stderr.take() else { return now_ms() };
    let (tx, rx) = tokio::sync::oneshot::channel();
    tokio::spawn(async move {
        let mut lines = BufReader::new(stderr).lines();
        let mut tx = Some(tx);
        while let Ok(Some(line)) = lines.next_line().await {
            if line.contains("Recording started") {
                if let Some(tx) = tx.take() {
                    tx.send(now_ms()).ok();
                }
            }
        }
    });
    tokio::time::timeout(Duration::from_secs(5), rx).await.ok().and_then(|sent| sent.ok()).unwrap_or_else(now_ms)
}

/// `screenrecord` writes no message, but its output file appears when it starts capturing.
async fn wait_for_remote_file(id: &str, remote: &str) -> u64 {
    for _ in 0..30 {
        if run("adb", &["-s", id, "shell", "ls", remote]).await.is_ok() {
            return now_ms();
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    now_ms()
}

async fn wait_or_kill(child: &mut Child, timeout: Duration) {
    if tokio::time::timeout(timeout, child.wait()).await.is_err() {
        child.kill().await.ok();
    }
}

fn label(kind: Kind) -> &'static str {
    match kind {
        Kind::Android => "android",
        Kind::Ios => "ios",
        Kind::Browser => "browser",
    }
}
