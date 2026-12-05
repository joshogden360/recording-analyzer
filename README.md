# Recording Analyzer

Finds UI and UX problems in screen recordings of an app. Record an Android emulator, an iOS
Simulator or a browser window, or drop in any video. Gemini watches it and returns timestamped
issues with repro steps, suggested fixes and a box showing where each one is on screen.

- **Web UI and desktop app** (`app/`, `components/`, `lib/`, `src-tauri/`): Next.js, wrapped in
  Tauri 2 for the desktop. The UI was built in v0.
- **Device bridge** (`crates/devices`): `adb` for Android, `xcrun simctl` for the iOS Simulator
  (macOS only), and the Chrome DevTools protocol for browser tabs.
- **`recan-mcp`** (`crates/mcp`): an MCP server on stdio, so an agent can see and drive the same
  devices and record them.
- **Analysis engine** (`engine/`): Python. It sends the video to Gemini, checks what it found, and
  serves results at `http://127.0.0.1:8765`. See [engine/README.md](engine/README.md) and
  [engine/API.md](engine/API.md).

`lib/analysis/pipeline.ts` connects the UI to the engine. It is a copy of
`engine/contract/pipeline.ts`. A fresh export from v0 replaces it with a mock, so copy the engine's
version back after one.

## Run it on a Mac (iOS Simulator)

You need:

- Xcode with an iOS Simulator runtime. `simctl` comes with the full Xcode app, not the Command
  Line Tools alone. If `xcrun simctl help` fails, run `sudo xcode-select -s /Applications/Xcode.app`.
- Rust ([rustup.rs](https://rustup.rs)), Node 22 or later, and pnpm (`corepack enable`). `cargo`
  must be on the PATH of every new shell. rustup adds it to `~/.zprofile`, which a terminal started
  by another tool may skip. If `zsh -lic 'command -v cargo'` prints nothing, add
  `[ -f "$HOME/.cargo/env" ] && . "$HOME/.cargo/env"` to `~/.zshenv`.
- Python 3.12 and ffmpeg: `brew install python@3.12 ffmpeg`.
- A Gemini API key in `~/.env.local`, as a line `GEMINI_API_KEY=...`. Never commit it.

Set up the engine once, from the repo root:

```sh
python3.12 -m venv engine/.venv
engine/.venv/bin/pip install -r engine/requirements.txt
```

Start the engine in one terminal:

```sh
cd engine && .venv/bin/python va.py serve
```

Start the desktop app in another terminal, from the repo root:

```sh
pnpm install
pnpm desktop
```

The first `pnpm desktop` compiles the Rust side, which takes a few minutes. `pnpm desktop` also
starts the Next.js dev server on port 3417 (not 3000, which the Itemizer's server uses), so nothing else may be using that port.

1. Open the Simulator (`open -a Simulator`) and boot a device.
2. In the app, open **Devices** and use the iOS Simulator pane.
   - **Live** mirrors the screen.
   - **Rec** records it with `simctl`. When you stop, the MP4 joins the queue. `simctl` only writes a
     frame when the screen changes, so a recording of a still screen is almost empty; the player may
     show a longer length than the engine, because the last frame is held until you press stop.
3. Pick a depth and press **Analyze**.

For Android on the Mac, install Android Studio, start an emulator, and make sure `adb` is on
your PATH. Start one from a terminal with
`~/Library/Android/sdk/emulator/emulator -avd <name>` (`-list-avds` shows the names). In the
Android pane, **Live** mirrors it and **Rec** uses `adb screenrecord`. Android stops recording by
itself after 3 minutes, so keep Android recordings shorter than that.

The **Browser** pane mirrors Chrome the same way the phone panes mirror a device:

- Press **Launch Chrome**. The app starts Chrome with `--remote-debugging-port=9333` on
  `127.0.0.1` and its own profile (`~/Library/Application Support/Recording Analyzer/chrome-profile`
  on a Mac; `%APPDATA%\Recording Analyzer\chrome-profile` on Windows; `~/.local/share/recording-analyzer/chrome-profile`
  on Linux). It never uses your main profile. Chrome, Chromium, Edge and Brave are found
  automatically.
- The pane's list shows that Chrome's open tabs. A Chrome you started yourself with
  `--remote-debugging-port=9222` is listed too. Chrome ignores the debug port on its default
  profile, so use a separate `--user-data-dir`.
- **Live** uses the DevTools `Page.startScreencast`, so it follows the page without polling.
  Chrome only sends a frame when the page changes. A tab that is not showing sends none, so the
  app brings a hidden tab forward (this raises Chrome's window).
- **Rec** saves each frame with its arrival time and encodes them with `ffmpeg` at 10 fps, so the
  MP4 lasts as long as the recording did. The MP4 joins the queue, and recordings from this pane
  are treated as desktop.
- **Window** is the fallback. It asks the webview to share a window, which opens the macOS
  "Share a Window" picker. Choose the window there. If you cancel, the pane says so. If the
  picker never opens, allow Screen Recording for the app in System Settings, Privacy & Security.

## Run it on Windows

Windows supports Android only; the iOS Simulator needs a Mac. The steps are the same, with Windows paths:

```powershell
py -3.12 -m venv engine\.venv
```
```powershell
engine\.venv\Scripts\pip install -r engine\requirements.txt
```
```powershell
cd engine; .venv\Scripts\python -X utf8 va.py serve
```

Then run `pnpm install` and `pnpm desktop` from the repo root.

## Without the desktop app

Run `pnpm dev` and open `http://localhost:3417` to use the web UI. You can drop in recordings
and analyze them there. The device panes need the desktop app.

## For agents (MCP)

Build the server with `cargo build -p recan-mcp --release`. Then point an MCP client at
`target/release/recan-mcp`, which talks over stdio. `pnpm mcp` builds and runs it in one step.

Its tools:

- `list_devices`, `screenshot`, `open_url`, `type_text`
- `tap` and `swipe`, which work on Android only; `simctl` cannot tap or swipe
- `start_recording` and `stop_recording`

`stop_recording` returns the MP4's path. To analyze it, send the path to the engine:
`POST /api/jobs` with `{"source": {"path": "..."}}` (see [engine/API.md](engine/API.md)).

## What has been tested

These were run on Windows on 2026-12-04:

- the engine's 37 tests
- the web UI and the desktop app, end to end, with an Android emulator
- `recan-mcp`'s recording, with its path sent to the engine

On the Mac, on 2026-12-04: the desktop app, and **Analyze** on a 10 to 18 second recording from
each of the iOS Simulator pane and the Android pane (detection, **Live**, **Rec** into the queue,
boxes on the right frames), and the Browser pane's Chrome source (**Launch Chrome**, tab list,
**Live**, **Rec**, **Analyze**). The Browser pane's **Window** picker opens but has not been
driven to the end.
