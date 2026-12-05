//! Device access shared by the desktop app and the MCP server.
//!
//! Everything shells out to the platform tools developers already have:
//! `adb` (Android SDK platform-tools) and `xcrun simctl` (Xcode, macOS only). Chrome tabs are the
//! exception: they are reached over the DevTools protocol (see [`browser`]).

mod android;
mod browser;
mod ios;
mod mux;
mod process;
mod recorder;

use serde::{Deserialize, Serialize};
use std::path::PathBuf;

pub use browser::{launch as launch_browser, Screencast};
pub use mux::{now_ms, Narration};
pub use recorder::Recorder;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Android,
    Ios,
    Browser,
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
    /// A Chrome-family browser is installed, or one already has a debug port open.
    pub chrome: bool,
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
    let (adb, simctl, listening) = tokio::join!(
        process::available("adb", &["version"]),
        process::available("xcrun", &["simctl", "help"]),
        async { browser::list().await.map(|tabs| !tabs.is_empty()).unwrap_or(false) },
    );
    Toolchain { adb, simctl, chrome: listening || browser::find_chrome().is_some() }
}

/// Connected Android devices/emulators plus booted iOS Simulators.
pub async fn list_devices() -> Vec<Device> {
    let (android, ios, browser) = tokio::join!(android::list(), ios::list(), browser::list());
    android
        .unwrap_or_default()
        .into_iter()
        .chain(ios.unwrap_or_default())
        .chain(browser.unwrap_or_default())
        .collect()
}

/// PNG bytes of the current screen, in device pixels.
pub async fn screenshot(kind: Kind, id: &str) -> Result<Vec<u8>> {
    match kind {
        Kind::Android => android::screenshot(id).await,
        Kind::Ios => ios::screenshot(id).await,
        Kind::Browser => browser::screenshot(id).await,
    }
}

/// Taps at device-pixel coordinates (the same space as `screenshot`).
pub async fn tap(kind: Kind, id: &str, x: u32, y: u32) -> Result<()> {
    match kind {
        Kind::Android => android::tap(id, x, y).await,
        Kind::Ios => Err(Error::Unsupported(
            "tapping the iOS Simulator is not supported by simctl yet".into(),
        )),
        Kind::Browser => Err(Error::Unsupported("tapping a browser tab is not supported yet".into())),
    }
}

pub async fn swipe(kind: Kind, id: &str, from: (u32, u32), to: (u32, u32), ms: u32) -> Result<()> {
    match kind {
        Kind::Android => android::swipe(id, from, to, ms).await,
        Kind::Ios => Err(Error::Unsupported(
            "swiping on the iOS Simulator is not supported by simctl yet".into(),
        )),
        Kind::Browser => Err(Error::Unsupported("swiping a browser tab is not supported yet".into())),
    }
}

pub async fn type_text(kind: Kind, id: &str, text: &str) -> Result<()> {
    match kind {
        Kind::Android => android::type_text(id, text).await,
        Kind::Ios => ios::paste_text(id, text).await,
        Kind::Browser => Err(Error::Unsupported("typing into a browser tab is not supported yet".into())),
    }
}

pub async fn open_url(kind: Kind, id: &str, url: &str) -> Result<()> {
    match kind {
        Kind::Android => android::open_url(id, url).await,
        Kind::Ios => ios::open_url(id, url).await,
        Kind::Browser => browser::open_url(id, url).await,
    }
}

/// Where finished recordings are written before the UI imports them.
pub fn recordings_dir() -> PathBuf {
    std::env::temp_dir().join("recording-analyzer")
}
