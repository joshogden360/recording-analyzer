use std::collections::HashMap;
use std::path::PathBuf;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::process::Child;
use tokio::sync::Mutex;

use crate::browser;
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

    pub async fn start(&self, kind: Kind, id: &str) -> Result<()> {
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
                Active { kind, backend: Backend::Process { child, remote: Some(remote) }, local }
            }
            Kind::Ios => {
                let path = local.to_string_lossy().into_owned();
                let child = process::spawn(
                    "xcrun",
                    &["simctl", "io", id, "recordVideo", "--codec=h264", "--force", &path],
                )?;
                Active { kind, backend: Backend::Process { child, remote: None }, local }
            }
            Kind::Browser => {
                let recording = browser::Recording::start(id, local.clone()).await?;
                Active { kind, backend: Backend::Browser(recording), local }
            }
        };
        active.insert(id.to_owned(), entry);
        Ok(())
    }

    /// Stops the recording and returns the local MP4 path.
    pub async fn stop(&self, id: &str) -> Result<PathBuf> {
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
        Ok(entry.local)
    }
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
