//! Small pure helpers from the top of `web/app.js` (paths, number/label formatting, relative time).

pub fn cap(text: &str) -> String {
    let mut chars = text.chars();
    match chars.next() {
        Some(first) => first.to_uppercase().chain(chars).collect(),
        None => String::new(),
    }
}

/// `tokens(n)`: 1_234 -> "1.2K", 123_456 -> "123K", 2_000_000 -> "2.0M".
pub fn tokens(n: f64) -> String {
    if n >= 1e6 {
        format!("{:.1}M", n / 1e6)
    } else if n >= 1000.0 {
        if n >= 1e5 {
            format!("{:.0}K", n / 1000.0)
        } else {
            format!("{:.1}K", n / 1000.0)
        }
    } else if n == 0.0 || n.is_nan() {
        "0".into()
    } else if n.fract() == 0.0 {
        format!("{}", n as i64)
    } else {
        format!("{n}")
    }
}

/// `short(path)`: `None` is "No project"; a path under home is shortened with `~`.
pub fn short(path: Option<&str>, home: Option<&str>) -> String {
    match path {
        None => "No project".into(),
        Some(path) => match home {
            Some(home) if path.starts_with(home) => format!("~{}", &path[home.len()..]),
            _ => path.to_string(),
        },
    }
}

pub fn plural(n: i64, word: &str) -> String {
    format!("{n} {word}{}", if n == 1 { "" } else { "s" })
}

pub fn duration(seconds: f64) -> String {
    let s = seconds.round() as i64;
    if s >= 3600 {
        format!("{}h {}m", s / 3600, (s % 3600) / 60)
    } else if s >= 60 {
        format!("{}m {}s", s / 60, s % 60)
    } else {
        format!("{s}s")
    }
}

/// Relative "when" label. `now_ts` is Unix seconds. For ages beyond 7 days returns the
/// day-month label supplied by the caller (locale formatting lives in the display layer).
pub fn when(ts: f64, now_ts: f64, old_label: Option<&str>) -> String {
    let s = (now_ts - ts).max(0.0);
    if s < 60.0 {
        "now".into()
    } else if s < 3600.0 {
        format!("{}m", (s / 60.0).floor() as i64)
    } else if s < 86_400.0 {
        format!("{}h", (s / 3600.0).floor() as i64)
    } else if s < 7.0 * 86_400.0 {
        format!("{}d", (s / 86_400.0).floor() as i64)
    } else {
        old_label.map(str::to_string).unwrap_or_else(|| format_date_short(ts))
    }
}

fn format_date_short(ts: f64) -> String {
    // Fallback deterministic label when the display layer does not localize (UTC "Mon D").
    const MONTHS: [&str; 12] = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    let days = (ts / 86_400.0).floor() as i64;
    let (year, month, day) = civil_from_days(days);
    let _ = year;
    format!("{} {}", MONTHS[(month as usize).saturating_sub(1).min(11)], day)
}

fn civil_from_days(days: i64) -> (i64, u32, u32) {
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (y + if m <= 2 { 1 } else { 0 }, m as u32, d as u32)
}

/// Paths come from the server, not the browser's OS. A backslash in a POSIX filename is literal.
pub fn windows_path(path: &str) -> bool {
    let bytes = path.as_bytes();
    if bytes.len() >= 3
        && bytes[0].is_ascii_alphabetic()
        && bytes[1] == b':'
        && (bytes[2] == b'\\' || bytes[2] == b'/')
    {
        return true;
    }
    path.starts_with("\\\\")
}

pub fn path_key(path: &str) -> String {
    if windows_path(path) {
        path.replace('\\', "/")
    } else {
        path.to_string()
    }
}

pub fn base_name(path: &str) -> String {
    path_key(path)
        .split('/')
        .filter(|part| !part.is_empty())
        .last()
        .unwrap_or("/")
        .to_string()
}

pub fn join_path(root: &str, relative: &str) -> String {
    if relative.is_empty() {
        return root.to_string();
    }
    let sep = if windows_path(root) && root.contains('\\') { '\\' } else { '/' };
    let tail = relative.replace('/', &sep.to_string());
    if root.ends_with(sep) {
        format!("{root}{tail}")
    } else {
        format!("{root}{sep}{tail}")
    }
}

/// `draftTime(stamp)`: ISO-8601 JSON timestamp in UTC, or "?" when absent.
pub fn draft_time(stamp: Option<f64>) -> String {
    let Some(stamp) = stamp else { return "?".into() };
    let millis = (stamp * 1000.0).round() as i64;
    let secs = millis.div_euclid(1000);
    let ms = millis.rem_euclid(1000);
    let days = secs.div_euclid(86_400);
    let rem = secs.rem_euclid(86_400);
    let (y, m, d) = civil_from_days(days);
    let mut out = format!(
        "{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}",
        rem / 3600,
        (rem % 3600) / 60,
        rem % 60
    );
    if ms != 0 {
        out.push_str(&format!(".{ms:03}"));
    }
    out.push('Z');
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formatting_helpers() {
        assert_eq!(cap("hello"), "Hello");
        assert_eq!(cap(""), "");
        assert_eq!(tokens(999.0), "999");
        assert_eq!(tokens(1234.0), "1.2K");
        assert_eq!(tokens(123_456.0), "123K");
        assert_eq!(tokens(2_000_000.0), "2.0M");
        assert_eq!(tokens(0.0), "0");
        assert_eq!(short(None, Some("/h")), "No project");
        assert_eq!(short(Some("/h/proj"), Some("/h")), "~/proj");
        assert_eq!(plural(1, "file"), "1 file");
        assert_eq!(plural(3, "file"), "3 files");
        assert_eq!(duration(59.4), "59s");
        assert_eq!(duration(125.0), "2m 5s");
        assert_eq!(duration(3720.0), "1h 2m");
        assert_eq!(when(1000.0, 1030.0, None), "now");
        assert_eq!(when(1000.0, 1000.0 + 125.0, None), "2m");
        assert_eq!(when(1000.0, 1000.0 + 7200.0, None), "2h");
        assert_eq!(when(1000.0, 1000.0 + 2.0 * 86_400.0, None), "2d");
        assert_eq!(when(0.0, 400.0 * 86_400.0, Some("Mar 3")), "Mar 3");
        assert_eq!(when(0.0, 400.0 * 86_400.0, None), "Jan 1");
    }

    #[test]
    fn path_helpers() {
        assert!(windows_path("C:\\work\\a"));
        assert!(windows_path("D:/work"));
        assert!(windows_path("\\\\server\\share"));
        assert!(!windows_path("/home/a"));
        assert_eq!(path_key("C:\\work\\a"), "C:/work/a");
        assert_eq!(base_name("/a/b/c.txt"), "c.txt");
        assert_eq!(base_name("/"), "/");
        assert_eq!(base_name("C:\\work\\a"), "a");
        assert_eq!(join_path("/root", "a/b"), "/root/a/b");
        assert_eq!(join_path("/root/", ""), "/root/");
        assert_eq!(join_path("C:\\root", "a/b"), "C:\\root\\a\\b");
        assert_eq!(join_path("C:/root", "a/b"), "C:/root/a/b");
        assert_eq!(draft_time(None), "?");
        assert_eq!(draft_time(Some(0.0)), "1970-01-01T00:00:00Z");
        assert_eq!(draft_time(Some(1_700_000_000.5)), "2023-11-14T22:13:20.500Z");
    }
}
