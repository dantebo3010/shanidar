# Shanidar for the desktop (prototype)

Shanidar as a normal app: double-click it, with no terminal, Python or uv needed. **Tried on Windows 11 only.** The macOS
and Linux code has never been built or run.

At first start it asks one question:

- **Use AI on this PC**: the gateway and the model both run here. Chats and files stay here, unless you add an outside AI
  provider yourself.
- **Join a group**: opens your lab's Shanidar with your account. Sharing this PC is a separate choice, off by default, and
  it never starts by itself.

Closing the app stops everything it started. A second launch brings up the window that's already open.

## How it's made

| Part | What it does |
| --- | --- |
| `app/` (Rust, Tauri 2) | Windows, menu, tray, settings, one copy at a time; starts and ends the helper |
| `ui/` | The settings window: first choice, models, sharing, Quit |
| `helper/` (Python) | Shanidar's own gateway and worker, unchanged, packaged as one program |
| `speed/` (Rust) | An experiment: fast vector arithmetic for Knowledge search. The app doesn't use it yet |

- **The helper** takes commands as JSON lines on stdin and answers on stdout. Keys never appear in an address, a log or a
  command line. If the app goes away for any reason, that pipe closes and the helper stops everything.
- **On Windows** a job object also ends the helper and the model engine with the app, even after a crash. On Linux the kernel
  is asked to do that for the helper. On macOS only the closed pipe does it. On those two, a model engine could outlive
  a helper that is itself force-killed.
- **Two windows.** Only the settings window may call the app. The other one shows a gateway's page, which in a group comes
  from someone else's computer: it has no capability (`app/capabilities/control.json`), every command checks the caller too,
  and it can't leave its own address. Outside links open in the normal browser.
- **The gateway** listens on 127.0.0.1 only, on a free port, and its page may not load anything from outside.
- **Data** is kept in `%LOCALAPPDATA%\Shanidar-data`, `~/Library/Application Support/Shanidar` or
  `~/.local/share/shanidar-desktop`. The command-line version's `~/.shanidar` is never used.
  `SHANIDAR_DESKTOP_HOME` picks another folder, for testing.

## Limits of this prototype

- No Docker jobs (Labs, Run Python, plugins) and no Ollama models: both would keep running after the app closes.
- On NVIDIA it uses the Vulkan engine (39 MB) instead of CUDA (about 760 MB).
- In a group, using this PC's own models means sharing it, until the "my jobs only" setting exists.
- Not signed, and no automatic updates.

## Build

Needs Rust, Node, Python 3.12 with Shanidar's dependencies, and on Windows the C++ Build Tools. Pinned versions: Rust
crates in `app/Cargo.lock`, `@tauri-apps/cli` 2.13.1, PyInstaller in `helper/requirements.txt`. From the repo folder:

```
uv pip install -r desktop/helper/requirements.txt
uv run --no-sync python desktop/helper/build.py desktop/dist
cd desktop/app
npx @tauri-apps/cli@2.13.1 build -- --locked
```

On Windows the Tauri tool downloads NSIS (2.4 MB) the first time, to make the installer. Set `CARGO_TARGET_DIR` to keep
the build folder (over 1 GB) somewhere else, and `CARGO_BUILD_JOBS=2` on a PC with little free memory.

Tests: `uv run python -m pytest desktop/helper desktop/speed`. `ci-proposal.yml` is a CI build for all three systems; it
isn't active and has never run.
