//! Puts a separately captured narration track into a screen recording.

use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::process::run;
use crate::Result;

/// A narration recorded on the host while the screen was being recorded.
#[derive(Debug, Clone)]
pub struct Narration {
    pub path: PathBuf,
    /// When the microphone started capturing, as milliseconds since the Unix epoch.
    pub started_ms: u64,
}

pub fn now_ms() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as u64).unwrap_or_default()
}

/// Whether the file has an audio track.
pub async fn has_audio(path: &Path) -> bool {
    let arg = path.to_string_lossy().into_owned();
    run("ffprobe", &["-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name", "-of", "csv=p=0", &arg])
        .await
        .map(|out| !out.iter().all(u8::is_ascii_whitespace))
        .unwrap_or(false)
}

/// The audio filter that lines the narration up with the video's first frame.
/// `delay_ms` is how long after the microphone started the first video frame was captured:
/// positive trims that much off the start of the audio, negative pads silence in front of it.
pub fn align_filter(delay_ms: i64) -> String {
    let lead = if delay_ms > 0 {
        format!("atrim=start={:.3},asetpts=PTS-STARTPTS", delay_ms as f64 / 1000.0)
    } else if delay_ms < 0 {
        format!("adelay={}:all=1", -delay_ms)
    } else {
        "anull".to_owned()
    };
    format!("{lead},aresample=async=1:first_pts=0,apad")
}

/// Replaces `video` with a copy that has the narration as AAC. The video stream is not re-encoded,
/// and the result lasts as long as the video: a shorter narration is padded with silence and a
/// longer one is cut.
pub async fn mux_narration(video: &Path, narration: &Narration, video_started_ms: u64) -> Result<()> {
    let delay_ms = video_started_ms as i64 - narration.started_ms as i64;
    eprintln!(
        "narration mux: video_started_ms={video_started_ms} audio_started_ms={} delay_ms={delay_ms}",
        narration.started_ms
    );
    let filter = format!("[1:a]{}[a]", align_filter(delay_ms));
    let out = video.with_extension("narrated.mp4");
    let (video_arg, audio_arg, out_arg) = (
        video.to_string_lossy().into_owned(),
        narration.path.to_string_lossy().into_owned(),
        out.to_string_lossy().into_owned(),
    );
    let result = run(
        "ffmpeg",
        &[
            "-hide_banner", "-loglevel", "error", "-y", "-i", &video_arg, "-i", &audio_arg, "-filter_complex",
            &filter, "-map", "0:v:0", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
            "-ac", "1", "-shortest", "-movflags", "+faststart", &out_arg,
        ],
    )
    .await;
    match result {
        Ok(_) => {
            tokio::fs::rename(&out, video).await?;
            Ok(())
        }
        Err(e) => {
            tokio::fs::remove_file(&out).await.ok();
            Err(e)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn audio_that_started_first_is_trimmed() {
        assert!(align_filter(250).starts_with("atrim=start=0.250"));
    }

    #[test]
    fn audio_that_started_late_is_padded() {
        assert!(align_filter(-400).starts_with("adelay=400:all=1"));
    }

    #[test]
    fn aligned_audio_is_untouched() {
        assert!(align_filter(0).starts_with("anull"));
    }
}
