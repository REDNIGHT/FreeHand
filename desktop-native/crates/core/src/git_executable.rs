//! Git capability selection from `git_executable.py`: choose a capable Git binary on macOS
//! graphical-session PATHs without changing the service's PATH or retrying a user operation.

use std::collections::VecDeque;
use std::ffi::OsStr;
use std::fs;
use std::io::{ErrorKind, Read};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub const WORKTREE_LIST: [&str; 4] = ["worktree", "list", "--porcelain", "-z"];
pub const FILTERED_LOG: [&str; 4] = ["log", "--since-as-filter=@1", "--branches", "--"];
pub const SNAPSHOT_ADD: [&str; 4] = ["add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul"];
pub const INITIAL_BRANCH: [&str; 4] = ["init", "--template=", "--initial-branch=main", "project"];
pub const MAINLINE_FETCH: [&str; 5] = [
    "fetch",
    "--no-tags",
    "--no-recurse-submodules",
    "--no-write-fetch-head",
    "--refmap=",
];
/// An empty wildcard match succeeds even in an unborn bare repository. Never probe against a user's remote.
pub const FETCH_PROBE: [&str; 9] = [
    "fetch",
    "--no-tags",
    "--no-recurse-submodules",
    "--no-write-fetch-head",
    "--refmap=",
    "--dry-run",
    "--",
    ".",
    "refs/heads/*:refs/remotes/probe/*",
];
pub const MERGE_TREE: [&str; 2] = ["merge-tree", "--write-tree"];
pub const MACOS: bool = cfg!(target_os = "macos");
pub const SYSTEM_GIT: &str = "/usr/bin/git";
pub const LOCAL_GITS: [&str; 2] = ["/opt/homebrew/bin/git", "/usr/local/bin/git"];

pub fn unsupported_option(option: &str) -> String {
    format!(
        "Git does not support {option}. Upgrade Git or check Freehand's PATH, then restart Freehand. \
当前 Git 不支持该参数。请升级 Git 或检查 Freehand 的 PATH，然后重启 Freehand。"
    )
}

/// The platform-dependent inputs monkeypatched by `tests/test_git_executable.py`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GitPlatform {
    pub macos: bool,
    pub system_git: String,
    pub local_gits: Vec<String>,
}

impl GitPlatform {
    pub fn native() -> Self {
        Self {
            macos: MACOS,
            system_git: SYSTEM_GIT.to_string(),
            local_gits: LOCAL_GITS.iter().map(|name| (*name).to_string()).collect(),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
enum GitProbe {
    WorktreeList,
    FilteredLog,
    SnapshotAdd,
    InitialBranch,
    MergeTreeStdin,
    FetchProbe,
}

impl GitProbe {
    fn args(self) -> &'static [&'static str] {
        match self {
            GitProbe::WorktreeList => &WORKTREE_LIST,
            GitProbe::FilteredLog => &FILTERED_LOG,
            GitProbe::SnapshotAdd => &SNAPSHOT_ADD,
            GitProbe::InitialBranch => &INITIAL_BRANCH,
            GitProbe::MergeTreeStdin => &["merge-tree", "--write-tree", "--stdin"],
            GitProbe::FetchProbe => &FETCH_PROBE,
        }
    }

    fn init_args(self) -> &'static [&'static str] {
        if self == GitProbe::SnapshotAdd {
            &["init", "--template="]
        } else {
            &["init", "--bare", "--template="]
        }
    }

    /// Apple Git rejects an unknown log argument with 128, but unsupported command options with 129.
    fn unsupported_status(self) -> i32 {
        if self == GitProbe::FilteredLog { 128 } else { 129 }
    }
}

/// `git_executable.git_command`: select a capable Git for the recognized option families.
pub fn git_command<P: AsRef<str>, A: AsRef<str>>(prefix: &[P], args: &[A]) -> Vec<String> {
    let path = std::env::var_os("PATH").unwrap_or_else(|| OsStr::new(":/bin:/usr/bin").to_os_string());
    git_command_for(&GitPlatform::native(), &path, prefix, args)
}

/// `git_command` with explicit platform inputs and PATH, without mutating process state.
pub fn git_command_for<P: AsRef<str>, A: AsRef<str>>(
    platform: &GitPlatform,
    path: &OsStr,
    prefix: &[P],
    args: &[A],
) -> Vec<String> {
    let mut argv: Vec<String> = prefix.iter().map(|arg| arg.as_ref().to_string()).collect();
    argv.extend(args.iter().map(|arg| arg.as_ref().to_string()));
    if !platform.macos || argv.first().map(String::as_str) != Some("git") {
        return argv;
    }
    let joined: Vec<&str> = args.iter().map(AsRef::as_ref).collect();
    let probe = if joined.first().copied() == Some("worktree") {
        Some(GitProbe::WorktreeList)
    } else if joined.first().copied() == Some("log")
        && joined.iter().any(|arg| arg.starts_with("--since-as-filter="))
    {
        Some(GitProbe::FilteredLog)
    } else if joined.len() >= SNAPSHOT_ADD.len()
        && joined[joined.len() - SNAPSHOT_ADD.len()..] == SNAPSHOT_ADD[..]
    {
        Some(GitProbe::SnapshotAdd)
    } else if joined.first().copied() == Some("init")
        && joined.iter().any(|arg| arg.starts_with("--initial-branch="))
    {
        Some(GitProbe::InitialBranch)
    } else if joined.len() >= 2 && joined[0] == "merge-tree" && joined[1] == "--write-tree" {
        Some(GitProbe::MergeTreeStdin)
    } else if joined.len() >= MAINLINE_FETCH.len() && joined[..MAINLINE_FETCH.len()] == MAINLINE_FETCH[..]
    {
        Some(GitProbe::FetchProbe)
    } else {
        None
    };
    if let Some(probe) = probe {
        argv[0] = capable_git(platform, path, probe);
    }
    argv
}

/// Clear the `_capable_git` LRU cache (tests use fresh PATHs; callers normally keep the cache).
pub fn clear_probe_cache() {
    if let Ok(mut cache) = probe_cache().lock() {
        cache.clear();
    }
}

fn probe_cache() -> &'static Mutex<VecDeque<(String, GitProbe, String)>> {
    static CACHE: std::sync::OnceLock<Mutex<VecDeque<(String, GitProbe, String)>>> =
        std::sync::OnceLock::new();
    CACHE.get_or_init(|| Mutex::new(VecDeque::new()))
}

fn cache_get(path: &OsStr, probe: GitProbe) -> Option<String> {
    let key = path.to_string_lossy().into_owned();
    let mut cache = probe_cache().lock().unwrap_or_else(|error| error.into_inner());
    let index = cache.iter().position(|(saved, saved_probe, _)| *saved == key && *saved_probe == probe)?;
    let entry = cache.remove(index)?;
    let value = entry.2.clone();
    cache.push_back(entry);
    Some(value)
}

fn cache_put(path: &OsStr, probe: GitProbe, value: String) {
    let key = path.to_string_lossy().into_owned();
    let mut cache = probe_cache().lock().unwrap_or_else(|error| error.into_inner());
    if let Some(index) = cache.iter().position(|(saved, saved_probe, _)| *saved == key && *saved_probe == probe)
    {
        cache.remove(index);
    }
    while cache.len() >= 8 {
        cache.pop_front();
    }
    cache.push_back((key, probe, value));
}

/// `_capable_git`: cached probe result for one PATH and option family.
fn capable_git(platform: &GitPlatform, path: &OsStr, probe: GitProbe) -> String {
    if let Some(cached) = cache_get(path, probe) {
        return cached;
    }
    let resolved = resolve_capable(platform, path, probe);
    cache_put(path, probe, resolved.clone());
    resolved
}

fn resolve_capable(platform: &GitPlatform, path: &OsStr, probe: GitProbe) -> String {
    // Finder can expose only Apple's Git. Respect custom binaries and never retry a user's operation.
    if which_git(path) != Some(platform.system_git.clone()) {
        return "git".to_string();
    }
    let candidates: Vec<String> = platform
        .local_gits
        .iter()
        .filter(|binary| is_executable_file(Path::new(binary)))
        .cloned()
        .collect();
    if candidates.is_empty() {
        return "git".to_string();
    }

    // Probe in an empty repository, independent of the current project and its configuration.
    let Ok(temp) = ProbeTemp::create() else {
        return "git".to_string();
    };
    if probe_run(&temp.path, &platform.system_git, probe.init_args()).0 != 0 {
        return "git".to_string();
    }
    if probe_run(&temp.path, &platform.system_git, probe.args()).0 != probe.unsupported_status() {
        return "git".to_string();
    }
    for binary in candidates {
        let (status, data) = probe_run(&temp.path, &binary, probe.args());
        if status != 0 {
            continue;
        }
        if probe != GitProbe::WorktreeList || (data.starts_with(b"worktree ") && data.ends_with(b"\0\0")) {
            return binary;
        }
    }
    "git".to_string()
}

fn which_git(path: &OsStr) -> Option<String> {
    let raw = path.to_string_lossy();
    for dir in raw.split(':') {
        let candidate = if dir.is_empty() { Path::new(".").join("git") } else { Path::new(dir).join("git") };
        if is_executable_file(&candidate) {
            return Some(candidate.to_string_lossy().into_owned());
        }
    }
    None
}

fn is_executable_file(path: &Path) -> bool {
    let Ok(metadata) = fs::metadata(path) else {
        return false;
    };
    if !metadata.is_file() {
        return false;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        metadata.permissions().mode() & 0o111 != 0
    }
    #[cfg(not(unix))]
    {
        true
    }
}

fn dev_null() -> &'static str {
    if cfg!(windows) { "NUL" } else { "/dev/null" }
}

/// `_probe`: run a candidate Git with a minimal isolated environment, stdin closed and a 2s timeout.
fn probe_run(cwd: &Path, binary: &str, args: &[&str]) -> (i32, Vec<u8>) {
    let mut command = Command::new(binary);
    command
        .args(args)
        .current_dir(cwd)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    for (key, _) in std::env::vars_os() {
        if key.to_string_lossy().starts_with("GIT_") {
            command.env_remove(key);
        }
    }
    command
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env("GIT_CONFIG_GLOBAL", dev_null())
        .env("GIT_TERMINAL_PROMPT", "0");
    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(_) => return (-1, Vec::new()),
    };
    let stdout = child.stdout.take();
    let reader = std::thread::spawn(move || {
        let mut buffer = Vec::new();
        if let Some(mut pipe) = stdout {
            let _ = pipe.read_to_end(&mut buffer);
        }
        buffer
    });
    let deadline = Instant::now() + Duration::from_secs(2);
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {}
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                let _ = reader.join();
                return (-1, Vec::new());
            }
        }
        if Instant::now() >= deadline {
            let _ = child.kill();
            let _ = child.wait();
            let _ = reader.join();
            return (-1, Vec::new());
        }
        std::thread::sleep(Duration::from_millis(5));
    };
    let data = reader.join().unwrap_or_default();
    (status.code().unwrap_or(-1), data)
}

struct ProbeTemp {
    path: PathBuf,
}

impl ProbeTemp {
    fn create() -> std::io::Result<Self> {
        static SEQ: AtomicU64 = AtomicU64::new(0);
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map(|now| now.as_nanos()).unwrap_or(0);
        for _ in 0..16 {
            let seq = SEQ.fetch_add(1, Ordering::Relaxed);
            let path = std::env::temp_dir()
                .join(format!("freehand-git-probe-{}-{nanos}-{seq}", std::process::id()));
            match fs::create_dir(&path) {
                Ok(()) => return Ok(Self { path }),
                Err(error) if error.kind() == ErrorKind::AlreadyExists => continue,
                Err(error) => return Err(error),
            }
        }
        Err(std::io::Error::new(ErrorKind::AlreadyExists, "could not create probe directory"))
    }
}

impl Drop for ProbeTemp {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.path);
    }
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    fn script(path: &Path, body: &str) {
        fs::write(path, body).unwrap();
        fs::set_permissions(path, fs::Permissions::from_mode(0o755)).unwrap();
    }

    fn platform_with_scripts(root: &Path, system_script: &str, local_script: &str) -> GitPlatform {
        let system_dir = root.join("system");
        let local_dir = root.join("local");
        fs::create_dir_all(&system_dir).unwrap();
        fs::create_dir_all(&local_dir).unwrap();
        let system = system_dir.join("git");
        let local = local_dir.join("git");
        script(&system, system_script);
        script(&local, local_script);
        GitPlatform {
            macos: true,
            system_git: system.to_string_lossy().into_owned(),
            local_gits: vec![local.to_string_lossy().into_owned()],
        }
    }

    fn path_for(platform: &GitPlatform) -> std::ffi::OsString {
        // Put the system git directory first so `which git` resolves to the system binary.
        let system_dir = Path::new(&platform.system_git).parent().unwrap().to_string_lossy().into_owned();
        let mut ordered = vec![system_dir];
        for binary in &platform.local_gits {
            let dir = Path::new(binary).parent().unwrap().to_string_lossy().into_owned();
            if !ordered.contains(&dir) {
                ordered.push(dir);
            }
        }
        std::ffi::OsString::from(ordered.join(":"))
    }

    const SYSTEM_OLD: &str = r#"#!/bin/sh
case "$*" in
  "init --bare --template="|"init --template=") exit 0 ;;
  "worktree list --porcelain -z") exit 129 ;;
  "log --since-as-filter=@1 --branches --") exit 128 ;;
  "add -A --pathspec-from-file=- --pathspec-file-nul") exit 129 ;;
  "init --template= --initial-branch=main project") exit 129 ;;
  "merge-tree --write-tree --stdin") exit 129 ;;
  "fetch --no-tags --no-recurse-submodules --no-write-fetch-head --refmap= --dry-run -- . \
refs/heads/*:refs/remotes/probe/*") exit 129 ;;
  *) exit 0 ;;
esac
"#;

    const LOCAL_OK: &str = r#"#!/bin/sh
case "$*" in
  "worktree list --porcelain -z") printf 'worktree /tmp/example\0\0'; exit 0 ;;
  *) exit 0 ;;
esac
"#;

    #[test]
    fn unsupported_option_reports_the_exact_upgrade_message() {
        assert_eq!(
            unsupported_option("git add --pathspec-from-file --pathspec-file-nul"),
            "Git does not support git add --pathspec-from-file --pathspec-file-nul. \
Upgrade Git or check Freehand's PATH, then restart Freehand. \
当前 Git 不支持该参数。请升级 Git 或检查 Freehand 的 PATH，然后重启 Freehand。"
        );
    }

    #[test]
    fn recognized_option_families_select_a_capable_git() {
        clear_probe_cache();
        let dir = tempfile::tempdir().unwrap();
        let platform = platform_with_scripts(dir.path(), SYSTEM_OLD, LOCAL_OK);
        let path = path_for(&platform);
        let local = platform.local_gits[0].clone();
        let prefix = ["git"];

        let worktree = git_command_for(&platform, &path, &prefix, &WORKTREE_LIST);
        assert_eq!(worktree[0], local);
        assert_eq!(&worktree[1..], &WORKTREE_LIST);

        let log = git_command_for(&platform, &path, &prefix, &["log", "--since-as-filter=@123"]);
        assert_eq!(log[0], local);
        let plain_log = git_command_for(&platform, &path, &prefix, &["log", "--format=%ct"]);
        assert_eq!(plain_log[0], "git");

        let add = git_command_for(&platform, &path, &prefix, &SNAPSHOT_ADD);
        assert_eq!(add[0], local);
        let other_add = git_command_for(&platform, &path, &prefix, &["add", "-A"]);
        assert_eq!(other_add[0], "git");

        let init = git_command_for(&platform, &path, &prefix, &INITIAL_BRANCH);
        assert_eq!(init[0], local);
        let plain_init = git_command_for(&platform, &path, &prefix, &["init", "-q"]);
        assert_eq!(plain_init[0], "git");

        let merge = git_command_for(&platform, &path, &prefix, &MERGE_TREE);
        assert_eq!(merge[0], local);
        let merge_arg = git_command_for(&platform, &path, &prefix, &["merge-tree", "--write-tree", "--stdin"]);
        assert_eq!(merge_arg[0], local);

        let fetch = git_command_for(
            &platform,
            &path,
            &prefix,
            &["fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "--refmap=", "origin"],
        );
        assert_eq!(fetch[0], local);
        let plain_fetch = git_command_for(&platform, &path, &prefix, &["fetch", "origin"]);
        assert_eq!(plain_fetch[0], "git");
        assert_eq!(git_command_for(&platform, &path, &prefix, &["status"])[0], "git");
    }

    #[test]
    fn selection_requires_system_git_path_and_valid_worktree_output() {
        clear_probe_cache();
        let dir = tempfile::tempdir().unwrap();
        let platform = platform_with_scripts(dir.path(), SYSTEM_OLD, LOCAL_OK);
        let path = path_for(&platform);

        // A custom binary on PATH is preserved instead of probing alternatives.
        let custom = GitPlatform { system_git: "/usr/bin/git".to_string(), ..platform.clone() };
        assert_eq!(git_command_for(&custom, &path, &["git"], &WORKTREE_LIST)[0], "git");

        // Malformed worktree output never grants a different binary.
        let malformed_dir = dir.path().join("malformed");
        fs::create_dir_all(&malformed_dir).unwrap();
        let malformed_platform = platform_with_scripts(
            &malformed_dir,
            SYSTEM_OLD,
            "#!/bin/sh\necho \"worktree /without-nul\"\nexit 0\n",
        );
        let malformed_path = path_for(&malformed_platform);
        assert_eq!(
            git_command_for(&malformed_platform, &malformed_path, &["git"], &WORKTREE_LIST)[0],
            "git"
        );
        // Other probes do not require the worktree listing payload.
        assert_eq!(
            git_command_for(&malformed_platform, &malformed_path, &["git"], &FILTERED_LOG)[0],
            malformed_platform.local_gits[0]
        );

        // An unexpected system status (128 rather than 129 for worktree) leaves Git's own error intact.
        let other_dir = dir.path().join("other");
        fs::create_dir_all(&other_dir).unwrap();
        let other_platform = platform_with_scripts(
            &other_dir,
            &SYSTEM_OLD.replace(
                "\"worktree list --porcelain -z\") exit 129",
                "\"worktree list --porcelain -z\") exit 128",
            ),
            LOCAL_OK,
        );
        let other_path = path_for(&other_platform);
        assert_eq!(
            git_command_for(&other_platform, &other_path, &["git"], &WORKTREE_LIST)[0],
            "git"
        );

        // Missing local candidates and non-macOS passthrough keep argv unchanged.
        let no_local = GitPlatform { local_gits: Vec::new(), ..platform.clone() };
        assert_eq!(git_command_for(&no_local, &path, &["git"], &WORKTREE_LIST)[0], "git");
        let not_mac = GitPlatform { macos: false, ..platform.clone() };
        let passthrough = git_command_for(&not_mac, &path, &["git"], &WORKTREE_LIST);
        let expected: Vec<String> = std::iter::once("git".to_string())
            .chain(WORKTREE_LIST.iter().map(|s| s.to_string()))
            .collect();
        assert_eq!(passthrough, expected);
        let custom_prefix = git_command_for(&platform, &path, &["/opt/git"], &WORKTREE_LIST);
        assert_eq!(custom_prefix[0], "/opt/git");
    }

    #[test]
    fn probe_results_are_cached_per_path_and_probe() {
        clear_probe_cache();
        let dir = tempfile::tempdir().unwrap();
        let platform = platform_with_scripts(dir.path(), SYSTEM_OLD, LOCAL_OK);
        let path = path_for(&platform);
        let first = git_command_for(&platform, &path, &["git"], &WORKTREE_LIST);
        assert_eq!(first[0], platform.local_gits[0]);
        // The cached decision survives even if the local binary disappears.
        fs::remove_file(&platform.local_gits[0]).unwrap();
        let second = git_command_for(&platform, &path, &["git"], &WORKTREE_LIST);
        assert_eq!(second[0], platform.local_gits[0]);
    }
}
