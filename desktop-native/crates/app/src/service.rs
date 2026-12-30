use serde::{Deserialize, de::DeserializeOwned};
use std::{env, path::Path, process::Command, time::Duration};

pub type Result<T> = std::result::Result<T, &'static str>;

#[derive(Deserialize)]
pub struct Session {
    pub id: String,
    pub title: String,
    pub project: String,
    pub busy: bool,
}

#[derive(Deserialize)]
struct Group {
    sessions: Vec<Session>,
}

#[derive(Deserialize)]
struct Overview {
    projects: Vec<Group>,
    no_project: Group,
}

impl Overview {
    fn sessions(self) -> Vec<Session> {
        self.projects
            .into_iter()
            .chain([self.no_project])
            .flat_map(|g| g.sessions)
            .collect()
    }
}

#[derive(Deserialize)]
pub struct Page {
    pub history: Vec<Entry>,
    pub before: Option<String>,
}

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum Entry {
    User {
        text: String,
    },
    Assistant {
        text: String,
    },
    #[serde(other)]
    Other,
}

#[derive(Deserialize)]
struct Launch {
    url: String,
}

#[derive(Clone)]
pub struct Service {
    port: u16,
    token: String,
    http: ureq::Agent,
}

fn identifier(s: &str) -> bool {
    !s.is_empty()
        && s.bytes()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'-' | b'_'))
}

impl Service {
    pub fn connect() -> Result<Self> {
        let local = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../.venv/bin/freehand");
        let bin = env::var_os("FREEHAND_BIN").unwrap_or_else(|| {
            if local.is_file() {
                local.into_os_string()
            } else {
                "freehand".into()
            }
        });
        Self::launch(Command::new(bin))
    }

    fn launch(mut cli: Command) -> Result<Self> {
        // The launcher returns a private URL. Neither its output nor HTTP errors belong in logs or the UI.
        let output = cli
            .args(["web", "--background"])
            .output()
            .map_err(|_| "Freehand CLI not found. Set FREEHAND_BIN and restart.")?;
        if !output.status.success() {
            return Err("Freehand could not start its background service.");
        }
        let launch: Launch =
            serde_json::from_slice(&output.stdout).map_err(|_| "Invalid CLI response.")?;
        Self::from_url(&launch.url)
    }

    fn from_url(url: &str) -> Result<Self> {
        let invalid = "Invalid local service address.";
        let (port, token) = url
            .strip_prefix("http://127.0.0.1:")
            .and_then(|s| s.split_once("/?token="))
            .ok_or(invalid)?;
        let port = port.parse::<u16>().map_err(|_| invalid)?;
        if port == 0 || !identifier(token) {
            return Err(invalid);
        }
        let config = ureq::Agent::config_builder()
            .proxy(None)
            .max_redirects(0)
            .timeout_global(Some(Duration::from_secs(10)))
            .build();
        Ok(Self {
            port,
            token: token.into(),
            http: config.into(),
        })
    }

    fn get<T: DeserializeOwned>(&self, path: &str) -> Result<T> {
        let mut response = self
            .http
            .get(format!("http://127.0.0.1:{}{path}", self.port))
            .header("Authorization", format!("Bearer {}", self.token))
            .call()
            .map_err(|_| "Service unavailable. Refresh to reconnect.")?;
        if !response.status().is_success() {
            return Err("Unexpected response from the local service.");
        }
        let body = response
            .body_mut()
            .with_config()
            .limit(16 * 1024 * 1024)
            .read_to_vec()
            .map_err(|_| "Could not read the service response.")?;
        serde_json::from_slice(&body).map_err(|_| "Incompatible service response.")
    }

    pub fn sessions(&self) -> Result<Vec<Session>> {
        self.get::<Overview>("/api/state?no_project=1")
            .map(Overview::sessions)
    }

    pub fn recent(&self, id: &str) -> Result<Page> {
        if !identifier(id) {
            return Err("Invalid session ID.");
        }
        self.get(&format!("/api/sessions/{id}?page=recent"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_only_the_daemon_address_format() {
        for url in [
            "http://localhost:1234/",
            "http://127.0.0.1:42@example.com/",
            "http://127.0.0.1:0/",
        ] {
            assert!(Service::from_url(&format!("{url}?token={}", std::process::id())).is_err());
        }
        assert!(!identifier("../settings"));
        assert!(identifier("20260101-010101-abc123"));
    }

    #[test]
    fn lists_project_and_loose_sessions_without_duplicating_the_selected_group() {
        let data = r#"{
            "projects":[{"sessions":[{"id":"one","project":"demo","title":"One","busy":false}]}],
            "no_project":{"sessions":[{"id":"two","project":"No project","title":"Two","busy":true}]},
            "sessions":[{"id":"two"}], "pinned":[{"id":"one"}]
        }"#;
        let rows = serde_json::from_str::<Overview>(data).unwrap().sessions();
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[0].id, "one");
        assert!(rows[1].busy);
    }

    #[test]
    fn reads_chat_without_rendering_internal_events() {
        let page: Page = serde_json::from_str(
            r#"{"history":[
            {"type":"user","text":"你好"}, {"type":"tool"}, {"type":"assistant","text":"Hi"}
        ],"before":"older"}"#,
        )
        .unwrap();
        assert!(page.before.is_some());
        assert!(matches!(&page.history[0], Entry::User { text } if text == "你好"));
        assert!(matches!(page.history[1], Entry::Other));
        assert!(matches!(&page.history[2], Entry::Assistant { text } if text == "Hi"));
    }

    #[test]
    #[ignore = "requires the repository's .venv CLI (uv sync --extra dev)"]
    fn real_daemon() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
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
        let mut cli = Command::new(root.join(".venv/bin/freehand"));
        cli.current_dir(home.path())
            .env("FREEHAND_HOME", home.path())
            .env("FREEHAND_WEB_IDLE_S", "2");
        let service = Service::launch(cli).unwrap();
        let sessions = service.sessions().unwrap();
        assert_eq!(sessions.len(), 1);
        assert_eq!(sessions[0].title, "Native test");
        let page = service.recent(&sessions[0].id).unwrap();
        assert!(matches!(&page.history[1], Entry::Assistant { text } if text == "你好"));
    }
}
