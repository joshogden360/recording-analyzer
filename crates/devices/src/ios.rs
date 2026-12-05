use serde::Deserialize;
use std::collections::HashMap;

use crate::process::{run, run_text};
use crate::{Device, Error, Kind, Result};

const XCRUN: &str = "xcrun";

#[derive(Deserialize)]
struct SimctlList {
    devices: HashMap<String, Vec<SimDevice>>,
}

#[derive(Deserialize)]
struct SimDevice {
    udid: String,
    name: String,
    state: String,
}

pub async fn list() -> Result<Vec<Device>> {
    if !cfg!(target_os = "macos") {
        return Ok(Vec::new());
    }
    let json = run_text(XCRUN, &["simctl", "list", "devices", "booted", "--json"]).await?;
    parse_list(&json)
}

fn parse_list(json: &str) -> Result<Vec<Device>> {
    let list: SimctlList = serde_json::from_str(json).map_err(|e| Error::Parse(e.to_string()))?;
    let mut devices: Vec<Device> = list
        .devices
        .into_iter()
        .flat_map(|(runtime, sims)| {
            let os = runtime_label(&runtime);
            sims.into_iter().map(move |sim| Device {
                id: sim.udid,
                kind: Kind::Ios,
                name: sim.name,
                os: os.clone(),
                state: sim.state.to_lowercase(),
            })
        })
        .collect();
    devices.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(devices)
}

/// `com.apple.CoreSimulator.SimRuntime.iOS-18-2` → `iOS 18.2`
fn runtime_label(runtime: &str) -> Option<String> {
    let tail = runtime.rsplit('.').next()?;
    let (platform, version) = tail.split_once('-')?;
    Some(format!("{platform} {}", version.replace('-', ".")))
}

pub async fn screenshot(udid: &str) -> Result<Vec<u8>> {
    run(XCRUN, &["simctl", "io", udid, "screenshot", "--type=png", "-"]).await
}

pub async fn open_url(udid: &str, url: &str) -> Result<()> {
    run(XCRUN, &["simctl", "openurl", udid, url]).await.map(drop)
}

/// simctl has no keyboard injection; put the text on the simulator pasteboard instead.
pub async fn paste_text(udid: &str, text: &str) -> Result<()> {
    use std::process::Stdio;
    use tokio::io::AsyncWriteExt;

    let mut child = tokio::process::Command::new(XCRUN)
        .args(["simctl", "pbcopy", udid])
        .stdin(Stdio::piped())
        .kill_on_drop(true)
        .spawn()?;
    if let Some(mut stdin) = child.stdin.take() {
        stdin.write_all(text.as_bytes()).await?;
    }
    let status = child.wait().await?;
    if status.success() {
        Ok(())
    } else {
        Err(Error::Command {
            tool: XCRUN,
            stderr: "simctl pbcopy failed".into(),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_booted_list() {
        let json = r#"{"devices":{
            "com.apple.CoreSimulator.SimRuntime.iOS-18-2":[{"udid":"ABC","name":"iPhone 16 Pro","state":"Booted","isAvailable":true}],
            "com.apple.CoreSimulator.SimRuntime.iOS-17-5":[]
        }}"#;
        let devices = parse_list(json).unwrap();
        assert_eq!(devices.len(), 1);
        assert_eq!(devices[0].os.as_deref(), Some("iOS 18.2"));
        assert_eq!(devices[0].state, "booted");
    }
}
