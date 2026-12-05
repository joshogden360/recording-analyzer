//! Device access shared by the desktop app and the MCP server.
//!
//! Everything shells out to the platform tools developers already have:
//! `adb` (Android SDK platform-tools) and `xcrun simctl` (Xcode, macOS only).

mod android;
mod ios;
mod process;
mod recorder;

use serde::{Deserialize, Serialize};
use std::path::PathBuf;

pub use recorder::Recorder;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Android,
    Ios,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Device {
    pub id: String,
    pub kind: Kind,
    pub name: String,
    pub os: Option<String>,
    pub state: String,
}

/// Which host tools were found. Missing tools hide that device kind instead of failing.
#[derive(Debug, Clone, Copy, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Toolchain {
    pub adb: bool,
    pub simctl: bool,
}

#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error("`{tool}` was not found on PATH")]
    ToolMissing { tool: &'static str },
    #[error("`{tool}` failed: {stderr}")]
    Command { tool: &'static str, stderr: String },
    #[error("{0}")]
    Unsupported(String),
    #[error("could not parse tool output: {0}")]
    Parse(String),
    #[error("no recording in progress for {0}")]
    NotRecording(String),
    #[error("already recording {0}")]
    AlreadyRecording(String),
    #[error(transparent)]
    Io(#[from] std::io::Error),
}

pub type Result<T> = std::result::Result<T, Error>;

pub async fn toolchain() -> Toolchain {
    let (adb, simctl) = tokio::join!(
        process::available("adb", &["version"]),
        process::available("xcrun", &["simctl", "help"]),
    );
    Toolchain { adb, simctl }
}

/// Connected Android devices/emulators plus booted iOS Simulators.
pub async fn list_devices() -> Vec<Device> {
    let (android, ios) = tokio::join!(android::list(), ios::list());
    android
        .unwrap_or_default()
        .into_iter()
        .chain(ios.unwrap_or_default())
        .collect()
}

/// PNG bytes of the current screen, in device pixels.
pub async fn screenshot(kind: Kind, id: &str) -> Result<Vec<u8>> {
    match kind {
        Kind::Android => android::screenshot(id).await,
        Kind::Ios => ios::screenshot(id).await,
    }
}

/// Taps at device-pixel coordinates (the same space as `screenshot`).
pub async fn tap(kind: Kind, id: &str, x: u32, y: u32) -> Result<()> {
    match kind {
        Kind::Android => android::tap(id, x, y).await,
        Kind::Ios => Err(Error::Unsupported(
            "tapping the iOS Simulator is not supported by simctl yet".into(),
        )),
    }
}

pub async fn swipe(kind: Kind, id: &str, from: (u32, u32), to: (u32, u32), ms: u32) -> Result<()> {
    match kind {
        Kind::Android => android::swipe(id, from, to, ms).await,
        Kind::Ios => Err(Error::Unsupported(
            "swiping on the iOS Simulator is not supported by simctl yet".into(),
        )),
    }
}

pub async fn type_text(kind: Kind, id: &str, text: &str) -> Result<()> {
    match kind {
        Kind::Android => android::type_text(id, text).await,
        Kind::Ios => ios::paste_text(id, text).await,
    }
}

pub async fn open_url(kind: Kind, id: &str, url: &str) -> Result<()> {
    match kind {
        Kind::Android => android::open_url(id, url).await,
        Kind::Ios => ios::open_url(id, url).await,
    }
}

/// Where finished recordings are written before the UI imports them.
pub fn recordings_dir() -> PathBuf {
    std::env::temp_dir().join("recording-analyzer")
}
