//! `recan-mcp`: stdio MCP server so an agent can see and drive the same
//! emulators/simulators the Recording Analyzer captures.

use std::sync::Arc;

use base64::Engine;
use recan_devices::{Kind, Recorder};
use rmcp::handler::server::wrapper::Parameters;
use rmcp::model::{CallToolResult, ContentBlock as Content, ServerCapabilities, ServerConfig};
use rmcp::{tool, tool_handler, tool_router, ErrorData as McpError, ServerHandler, ServiceExt};
use schemars::JsonSchema;
use serde::Deserialize;

#[derive(Debug, Deserialize, JsonSchema)]
#[serde(rename_all = "lowercase")]
enum Platform {
    Android,
    Ios,
    Browser,
}

impl From<Platform> for Kind {
    fn from(p: Platform) -> Self {
        match p {
            Platform::Android => Kind::Android,
            Platform::Ios => Kind::Ios,
            Platform::Browser => Kind::Browser,
        }
    }
}

#[derive(Debug, Deserialize, JsonSchema)]
struct Target {
    /// Device kind, from `list_devices`.
    platform: Platform,
    /// Device id (adb serial, simulator UDID or Chrome tab id), from `list_devices`.
    id: String,
}

#[derive(Debug, Deserialize, JsonSchema)]
struct TapArgs {
    #[serde(flatten)]
    target: Target,
    /// X in device pixels, same space as `screenshot`.
    x: u32,
    /// Y in device pixels, same space as `screenshot`.
    y: u32,
}

#[derive(Debug, Deserialize, JsonSchema)]
struct SwipeArgs {
    #[serde(flatten)]
    target: Target,
    from_x: u32,
    from_y: u32,
    to_x: u32,
    to_y: u32,
    /// Gesture duration in milliseconds.
    #[serde(default = "default_swipe_ms")]
    duration_ms: u32,
}

fn default_swipe_ms() -> u32 {
    300
}

#[derive(Debug, Deserialize, JsonSchema)]
struct TextArgs {
    #[serde(flatten)]
    target: Target,
    /// Text to type (Android) or paste (iOS).
    text: String,
}

#[derive(Debug, Deserialize, JsonSchema)]
struct UrlArgs {
    #[serde(flatten)]
    target: Target,
    /// URL or deep link to open.
    url: String,
}

fn tool_error(err: recan_devices::Error) -> McpError {
    McpError::internal_error(err.to_string(), None)
}

fn ok(text: impl Into<String>) -> Result<CallToolResult, McpError> {
    Ok(CallToolResult::success(vec![Content::text(text.into())]))
}

#[derive(Clone)]
struct DeviceServer {
    recorder: Arc<Recorder>,
}

#[tool_router]
impl DeviceServer {
    fn new() -> Self {
        Self {
            recorder: Arc::new(Recorder::new()),
        }
    }

    #[tool(description = "List running Android devices/emulators and booted iOS Simulators, plus which host tools are installed.")]
    async fn list_devices(&self) -> Result<CallToolResult, McpError> {
        let (devices, tools) = tokio::join!(recan_devices::list_devices(), recan_devices::toolchain());
        let body = serde_json::json!({ "devices": devices, "toolchain": tools });
        ok(serde_json::to_string_pretty(&body).unwrap_or_default())
    }

    #[tool(description = "Capture the current screen as a PNG. Coordinates for tap/swipe use this image's pixel space.")]
    async fn screenshot(&self, Parameters(t): Parameters<Target>) -> Result<CallToolResult, McpError> {
        let png = recan_devices::screenshot(t.platform.into(), &t.id)
            .await
            .map_err(tool_error)?;
        let data = base64::engine::general_purpose::STANDARD.encode(png);
        Ok(CallToolResult::success(vec![Content::image(data, "image/png")]))
    }

    #[tool(description = "Tap at device-pixel coordinates. Android only.")]
    async fn tap(&self, Parameters(a): Parameters<TapArgs>) -> Result<CallToolResult, McpError> {
        recan_devices::tap(a.target.platform.into(), &a.target.id, a.x, a.y)
            .await
            .map_err(tool_error)?;
        ok(format!("tapped {},{}", a.x, a.y))
    }

    #[tool(description = "Swipe between two device-pixel points. Android only.")]
    async fn swipe(&self, Parameters(a): Parameters<SwipeArgs>) -> Result<CallToolResult, McpError> {
        recan_devices::swipe(
            a.target.platform.into(),
            &a.target.id,
            (a.from_x, a.from_y),
            (a.to_x, a.to_y),
            a.duration_ms,
        )
        .await
        .map_err(tool_error)?;
        ok("swiped")
    }

    #[tool(description = "Type text into the focused field (Android) or place it on the simulator pasteboard (iOS).")]
    async fn type_text(&self, Parameters(a): Parameters<TextArgs>) -> Result<CallToolResult, McpError> {
        recan_devices::type_text(a.target.platform.into(), &a.target.id, &a.text)
            .await
            .map_err(tool_error)?;
        ok("ok")
    }

    #[tool(description = "Open a URL or deep link on the device.")]
    async fn open_url(&self, Parameters(a): Parameters<UrlArgs>) -> Result<CallToolResult, McpError> {
        recan_devices::open_url(a.target.platform.into(), &a.target.id, &a.url)
            .await
            .map_err(tool_error)?;
        ok(format!("opened {}", a.url))
    }

    #[tool(description = "Start recording the device screen. Call stop_recording to get the MP4 path.")]
    async fn start_recording(&self, Parameters(t): Parameters<Target>) -> Result<CallToolResult, McpError> {
        self.recorder
            .start(t.platform.into(), &t.id)
            .await
            .map_err(tool_error)?;
        ok("recording")
    }

    #[tool(description = "Stop recording and return the local MP4 path, ready to load into the Recording Analyzer.")]
    async fn stop_recording(&self, Parameters(t): Parameters<Target>) -> Result<CallToolResult, McpError> {
        let path = self.recorder.stop(&t.id).await.map_err(tool_error)?;
        ok(path.to_string_lossy())
    }
}

#[tool_handler]
impl ServerHandler for DeviceServer {
    fn get_info(&self) -> ServerConfig {
        ServerConfig::new(ServerCapabilities::builder().enable_tools().build()).with_instructions(
            "Control Android emulators (adb) and iOS Simulators (xcrun simctl). \
             Call list_devices first, then screenshot before tapping.",
        )
    }
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let service = DeviceServer::new().serve(rmcp::transport::stdio()).await?;
    service.waiting().await?;
    Ok(())
}
