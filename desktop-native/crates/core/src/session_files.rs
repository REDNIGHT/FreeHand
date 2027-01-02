//! Session directory lookup and journal copying from `session.py`: `matching_sessions`, `find`
//! and `copy_journal`.

use crate::session_info::sessions_dir;
use std::fs::{self, File, OpenOptions};
use std::io::{ErrorKind, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT_TEMP: AtomicU64 = AtomicU64::new(0);

/// `session.matching_sessions`: session directories whose name starts with `prefix`.
pub fn matching_sessions(home: &Path, prefix: &str) -> Result<Vec<PathBuf>, String> {
    let root = sessions_dir(home);
    if !root.is_dir() {
        return Ok(Vec::new());
    }
    let mut matches = Vec::new();
    for entry in fs::read_dir(&root).map_err(|error| error.to_string())? {
        let entry = entry.map_err(|error| error.to_string())?;
        let path = entry.path();
        if path.is_dir()
            && path
                .file_name()
                .and_then(|name| name.to_str())
                .is_some_and(|name| name.starts_with(prefix))
        {
            matches.push(path);
        }
    }
    Ok(matches)
}

/// `session.find`: the single session matching an ID prefix, or `None` when ambiguous/missing.
pub fn find(home: &Path, prefix: &str) -> Result<Option<PathBuf>, String> {
    let matches = matching_sessions(home, prefix)?;
    Ok((matches.len() == 1).then(|| matches[0].clone()))
}

fn copy_journal_into(source: &mut File, target: &Path) -> Result<(), String> {
    let Some(parent) = target.parent() else {
        return Err("journal target has no parent".to_string());
    };
    fs::create_dir_all(parent).map_err(|error| error.to_string())?;
    let serial = NEXT_TEMP.fetch_add(1, Ordering::Relaxed);
    let tmp = target.with_file_name(format!(".journal.jsonl.{}.{serial}.tmp", std::process::id()));
    let result = (|| -> Result<bool, String> {
        let mut output = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&tmp)
            .map_err(|error| error.to_string())?;
        let mut buffer = vec![0u8; 256 * 1024];
        let mut written = 0u64;
        let mut end = 0u64;
        loop {
            let count = source.read(&mut buffer).map_err(|error| error.to_string())?;
            if count == 0 {
                break;
            }
            let chunk = &buffer[..count];
            if let Some(index) = chunk.iter().rposition(|byte| *byte == b'\n') {
                end = written + index as u64 + 1;
            }
            output.write_all(chunk).map_err(|error| error.to_string())?;
            written += count as u64;
        }
        output.set_len(end).map_err(|error| error.to_string())?;
        drop(output);
        if end > 0 {
            fs::rename(&tmp, target).map_err(|error| error.to_string())?;
        }
        Ok(end > 0)
    })();
    let _ = fs::remove_file(&tmp);
    result.map(|_| ())
}

/// `session.copy_journal`: copy only complete JSONL lines from `src/log/journal.jsonl` into
/// `new/log/journal.jsonl`, atomically, leaving the target untouched when no complete line exists.
pub fn copy_journal(src: &Path, new: &Path) -> Result<(), String> {
    let mut source = match File::open(src.join("log").join("journal.jsonl")) {
        Ok(file) => file,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(()),
        Err(error) => return Err(error.to_string()),
    };
    let target = new.join("log").join("journal.jsonl");
    copy_journal_into(&mut source, &target)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn matching_and_find_require_a_single_directory_match() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path();
        let base = sessions_dir(home);
        fs::create_dir_all(base.join("alpha")).unwrap();
        fs::create_dir_all(base.join("alphabet")).unwrap();
        fs::create_dir_all(base.join("beta")).unwrap();
        fs::write(base.join("alpha-file"), "x").unwrap();

        let mut names: Vec<String> = matching_sessions(home, "alpha")
            .unwrap()
            .into_iter()
            .map(|path| path.file_name().unwrap().to_string_lossy().into_owned())
            .collect();
        names.sort();
        assert_eq!(names, vec!["alpha", "alphabet"]);
        assert_eq!(find(home, "alpha").unwrap(), None);
        assert_eq!(find(home, "beta").unwrap(), Some(base.join("beta")));
        assert_eq!(find(home, "gamma").unwrap(), None);
        assert!(matching_sessions(&home.join("missing"), "a").unwrap().is_empty());
        assert_eq!(find(&home.join("missing"), "a").unwrap(), None);
    }

    #[test]
    fn copy_journal_keeps_only_complete_lines_and_replaces_atomically() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path();
        let source = home.join("source");
        let target = home.join("target");
        copy_journal(&source, &target).unwrap();
        assert!(!target.exists());

        let source_log = source.join("log");
        fs::create_dir_all(&source_log).unwrap();
        let journal = source_log.join("journal.jsonl");
        fs::write(&journal, "partial").unwrap();
        copy_journal(&source, &target).unwrap();
        assert!(!target.join("log").join("journal.jsonl").exists());

        fs::create_dir_all(target.join("log")).unwrap();
        let copied = target.join("log").join("journal.jsonl");
        fs::write(&copied, "old\n").unwrap();
        copy_journal(&source, &target).unwrap();
        assert_eq!(fs::read_to_string(&copied).unwrap(), "old\n");

        fs::write(&journal, "one\ntwo\npartial").unwrap();
        copy_journal(&source, &target).unwrap();
        assert_eq!(fs::read_to_string(&copied).unwrap(), "one\ntwo\n");
        let leftovers: Vec<_> = fs::read_dir(target.join("log"))
            .unwrap()
            .map(|entry| entry.unwrap().file_name().to_string_lossy().into_owned())
            .filter(|name| name.ends_with(".tmp"))
            .collect();
        assert!(leftovers.is_empty());

        fs::write(&journal, "").unwrap();
        fs::remove_dir_all(target.join("log")).unwrap();
        copy_journal(&source, &target).unwrap();
        assert!(!copied.exists());
        assert!(target.join("log").is_dir());
    }
}
