# Freehand Native — GPUI prototype

An experimental read-only Rust desktop client. It renders native GPUI views, not a WebView. The Python CLI still owns
sessions and agent execution. Electron (`../desktop`) remains the supported desktop client.

From the repository root, with rustup and uv installed:

```sh
uv sync --extra dev
rustup toolchain install stable --profile minimal
cd desktop-native
cargo +stable run -p freehand-native --locked
```

This targets macOS first. Metal shaders compile at runtime. The launcher prefers `FREEHAND_BIN`, then this checkout's
`.venv/bin/freehand`, then `freehand` on PATH. It calls `freehand web --background` and only reads the local service's
session overview and recent history. Closing the window does not stop work. Use **Refresh** to reconnect after idle
shutdown and fetch changes. To try it without your regular sessions, set `FREEHAND_HOME` to an empty temporary folder.

The sidebar shows the service's limited project and No project lists. Select a row to read the recent page of user
and assistant text. This is not a full transcript: no older pages, tool output, Markdown formatting, attachments or
live updates yet. Sending messages, the workbench, installers and application updates are not implemented.

## Checks

```sh
cargo +stable test -p freehand-native --locked
cargo +stable test -p freehand-native --locked real_daemon -- --ignored
```

The second command requires the checkout's `.venv` and exercises the real background CLI with a temporary
`FREEHAND_HOME` and synthetic conversation. It makes no model calls. The isolated daemon exits after two idle seconds.
