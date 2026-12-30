//! Real-daemon integration test: launches the checkout's `freehand web --background` with a temporary
//! FREEHAND_HOME and a synthetic session. Makes no model calls. Run with `cargo test -p freehand-logic -- --ignored`.

use freehand_logic::{AppState, Service};
use std::path::Path;
use std::process::Command;
use std::time::Duration;

#[test]
#[ignore = "requires the repository's .venv CLI (uv sync --extra dev)"]
fn real_daemon_overview_open_and_stream() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
    let cli = root.join(".venv/bin/freehand");
    if !cli.is_file() {
        eprintln!("skipping: {} is missing", cli.display());
        return;
    }
    let home = tempfile::tempdir().unwrap();
    let folder = home.path().join("sessions/native-test");
    let log = folder.join("log");
    std::fs::create_dir_all(&log).unwrap();
    let info = serde_json::json!({
        "id": "native-test", "title": "Native test", "project": null,
        "cwd": home.path(), "interactive": true
    });
    std::fs::write(folder.join("session.json"), info.to_string()).unwrap();
    std::fs::write(folder.join("messages.json"), r#"[{"time": 1}]"#).unwrap();
    std::fs::write(
        log.join("journal.jsonl"),
        concat!(
            r#"{"kind":"user","text":"Hello"}"#,
            "\n",
            r#"{"kind":"assistant","text":"你好"}"#,
            "\n",
        ),
    )
    .unwrap();

    let mut command = Command::new(&cli);
    command
        .current_dir(home.path())
        .env("FREEHAND_HOME", home.path())
        .env("FREEHAND_WEB_IDLE_S", "2");
    let service = Service::launch(command).unwrap();
    let mut app = AppState::new();
    app.refresh_overview(&service).unwrap();
    let sessions = app.overview.as_ref().unwrap().all_sessions();
    assert!(
        sessions.iter().any(|row| row.id == "native-test"),
        "{sessions:?}"
    );

    app.open_session(&service, "native-test", 100).unwrap();
    assert_eq!(app.transcript.title, "Native test");
    let texts: Vec<String> = app
        .transcript
        .turns
        .iter()
        .map(|turn| turn.text())
        .collect();
    assert!(texts.iter().any(|text| text.contains("你好")), "{texts:?}");
    let user: Vec<String> = app
        .transcript
        .turns
        .iter()
        .filter_map(|turn| turn.user.as_ref().map(|user| user.text.clone()))
        .collect();
    assert!(user.iter().any(|text| text == "Hello"), "{user:?}");

    // Subscribe to the live stream; the server sends a hello and then keeps the connection open.
    app.connect_stream(&service, None).unwrap();
    for _ in 0..60 {
        app.poll_stream(Duration::from_millis(100));
        if app.stream_open && app.transcript.last_event.as_deref() == Some("hello") {
            break;
        }
    }
    assert!(app.stream_open, "event stream never opened");
    assert_eq!(app.transcript.last_event.as_deref(), Some("hello"));
    app.disconnect_stream();
}
