use crate::process::{run, run_text};
use crate::{Device, Error, Kind, Result};

const ADB: &str = "adb";

pub async fn list() -> Result<Vec<Device>> {
    let out = run_text(ADB, &["devices", "-l"]).await?;
    let mut devices: Vec<Device> = out.lines().skip(1).filter_map(parse_device_line).collect();
    for device in devices.iter_mut().filter(|d| d.state == "device") {
        device.os = run_text(ADB, &["-s", &device.id, "shell", "getprop", "ro.build.version.release"])
            .await
            .ok()
            .map(|v| format!("Android {}", v.trim()))
            .filter(|v| v != "Android ");
    }
    Ok(devices)
}

/// `emulator-5554  device product:sdk_gphone64 model:sdk_gphone64_x86_64 device:emu64x transport_id:1`
fn parse_device_line(line: &str) -> Option<Device> {
    let mut parts = line.split_whitespace();
    let id = parts.next()?.to_owned();
    let state = parts.next()?.to_owned();
    let model = parts
        .find_map(|p| p.strip_prefix("model:"))
        .map(|m| m.replace('_', " "))
        .unwrap_or_else(|| id.clone());
    Some(Device {
        name: if id.starts_with("emulator-") {
            format!("{model} (emulator)")
        } else {
            model
        },
        id,
        kind: Kind::Android,
        os: None,
        state,
    })
}

pub async fn screenshot(id: &str) -> Result<Vec<u8>> {
    let png = run(ADB, &["-s", id, "exec-out", "screencap", "-p"]).await?;
    if png.starts_with(b"\x89PNG") {
        Ok(png)
    } else {
        Err(Error::Parse("screencap did not return a PNG".into()))
    }
}

pub async fn tap(id: &str, x: u32, y: u32) -> Result<()> {
    let (x, y) = (x.to_string(), y.to_string());
    run(ADB, &["-s", id, "shell", "input", "tap", &x, &y]).await.map(drop)
}

pub async fn swipe(id: &str, from: (u32, u32), to: (u32, u32), ms: u32) -> Result<()> {
    let args = [from.0, from.1, to.0, to.1, ms].map(|n| n.to_string());
    let mut cmd = vec!["-s", id, "shell", "input", "swipe"];
    cmd.extend(args.iter().map(String::as_str));
    run(ADB, &cmd).await.map(drop)
}

/// `input text` runs through the device shell, so quote it and encode spaces as `%s`.
pub async fn type_text(id: &str, text: &str) -> Result<()> {
    let escaped = text.replace('\'', r"'\''").replace(' ', "%s");
    let arg = format!("'{escaped}'");
    run(ADB, &["-s", id, "shell", "input", "text", &arg]).await.map(drop)
}

pub async fn open_url(id: &str, url: &str) -> Result<()> {
    let arg = format!("'{}'", url.replace('\'', r"'\''"));
    run(
        ADB,
        &["-s", id, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", &arg],
    )
    .await
    .map(drop)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_emulator_line() {
        let d = parse_device_line(
            "emulator-5554          device product:sdk_gphone64 model:sdk_gphone64_x86_64 device:emu64x transport_id:1",
        )
        .unwrap();
        assert_eq!(d.id, "emulator-5554");
        assert_eq!(d.state, "device");
        assert_eq!(d.name, "sdk gphone64 x86 64 (emulator)");
    }

    #[test]
    fn parses_unauthorized_device_without_model() {
        let d = parse_device_line("R5CT1234ABC unauthorized usb:1-1 transport_id:3").unwrap();
        assert_eq!(d.state, "unauthorized");
        assert_eq!(d.name, "R5CT1234ABC");
    }
}
