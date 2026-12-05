use std::io::ErrorKind;
use std::process::Stdio;
use tokio::process::{Child, Command};

use crate::{Error, Result};

fn command(tool: &'static str, args: &[&str]) -> Command {
    let mut cmd = Command::new(tool);
    cmd.args(args).kill_on_drop(true);
    #[cfg(windows)]
    {
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd
}

fn spawn_error(tool: &'static str, err: std::io::Error) -> Error {
    if err.kind() == ErrorKind::NotFound {
        Error::ToolMissing { tool }
    } else {
        Error::Io(err)
    }
}

/// Runs a tool to completion and returns stdout, mapping non-zero exits to `Error::Command`.
pub async fn run(tool: &'static str, args: &[&str]) -> Result<Vec<u8>> {
    let out = command(tool, args)
        .stdin(Stdio::null())
        .output()
        .await
        .map_err(|e| spawn_error(tool, e))?;
    if !out.status.success() {
        return Err(Error::Command {
            tool,
            stderr: String::from_utf8_lossy(&out.stderr).trim().to_owned(),
        });
    }
    Ok(out.stdout)
}

pub async fn run_text(tool: &'static str, args: &[&str]) -> Result<String> {
    run(tool, args)
        .await
        .map(|out| String::from_utf8_lossy(&out).into_owned())
}

/// Starts a long-running tool (e.g. a screen recorder) without waiting for it.
pub fn spawn(tool: &'static str, args: &[&str]) -> Result<Child> {
    command(tool, args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| spawn_error(tool, e))
}

pub async fn available(tool: &'static str, args: &[&str]) -> bool {
    command(tool, args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .await
        .map(|s| s.success())
        .unwrap_or(false)
}

/// Asks a child to finish cleanly (SIGINT) so recorders can write the file trailer.
#[cfg(unix)]
pub fn interrupt(child: &Child) -> Result<()> {
    let pid = child
        .id()
        .ok_or_else(|| Error::Unsupported("recorder already exited".into()))?;
    // SAFETY: plain signal delivery to a pid we spawned and still own.
    let rc = unsafe { libc::kill(pid as libc::pid_t, libc::SIGINT) };
    if rc == 0 {
        Ok(())
    } else {
        Err(Error::Io(std::io::Error::last_os_error()))
    }
}

#[cfg(not(unix))]
pub fn interrupt(_child: &Child) -> Result<()> {
    Err(Error::Unsupported("SIGINT is only available on Unix".into()))
}
