//! Image attachment file helpers from `runtime/imagefiles.py`: signature sniffing, framing checks,
//! bounded file reads and local path/URL validation.

use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

pub const PREFIX: &str = "freehand-image:";
pub const DIRECTORY: &str = "image-blobs";
pub const MAX_BYTES: usize = 20_000_000;

/// `imagefiles.image_mime`: identify the format by its leading signature bytes only.
pub fn image_mime(data: &[u8]) -> &'static str {
    if data.starts_with(b"\x89PNG\r\n\x1a\n") {
        return "image/png";
    }
    if data.starts_with(b"\xff\xd8\xff") {
        return "image/jpeg";
    }
    if data.starts_with(b"GIF87a") || data.starts_with(b"GIF89a") {
        return "image/gif";
    }
    if data.len() >= 12 && data.starts_with(b"RIFF") && &data[8..12] == b"WEBP" {
        return "image/webp";
    }
    ""
}

fn crc32(data: &[u8]) -> u32 {
    let mut crc = 0xffff_ffffu32;
    for &byte in data {
        crc ^= u32::from(byte);
        for _ in 0..8 {
            if crc & 1 != 0 {
                crc = (crc >> 1) ^ 0xedb8_8320;
            } else {
                crc >>= 1;
            }
        }
    }
    !crc
}

fn find_bytes(data: &[u8], needle: &[u8], start: usize) -> Option<usize> {
    let tail = data.get(start..)?;
    tail.windows(needle.len())
        .position(|window| window == needle)
        .map(|index| index + start)
}

/// `imagefiles._complete_png`: verify chunk bounds and CRCs, requiring IDAT pixels and IEND.
pub fn complete_png(data: &[u8]) -> bool {
    if data.len() < 16 || &data[8..16] != b"\x00\x00\x00\x0dIHDR" {
        return false;
    }
    let mut position = 8usize;
    let mut has_pixels = false;
    while position + 12 <= data.len() {
        let size = u32::from_be_bytes([
            data[position],
            data[position + 1],
            data[position + 2],
            data[position + 3],
        ]) as usize;
        let kind = &data[position + 4..position + 8];
        let Some(end) = position.checked_add(8).and_then(|value| value.checked_add(size)) else {
            return false;
        };
        if end.checked_add(4).is_none_or(|limit| limit > data.len()) {
            return false;
        }
        let expected = u32::from_be_bytes([data[end], data[end + 1], data[end + 2], data[end + 3]]);
        if crc32(&data[position + 4..end]) != expected {
            return false;
        }
        if kind == b"IDAT" && size > 0 {
            has_pixels = true;
        }
        if kind == b"IEND" {
            return has_pixels && size == 0;
        }
        position = end + 4;
    }
    false
}

/// `imagefiles._looks_complete`: check container framing for a fully written attachment.
pub fn looks_complete(data: &[u8]) -> bool {
    match image_mime(data) {
        "image/png" => complete_png(data),
        "image/jpeg" => {
            let Some(scan) = find_bytes(data, b"\xff\xda", 0) else {
                return false;
            };
            find_bytes(data, b"\xff\xd9", scan + 8).is_some()
        }
        "image/gif" => {
            let Some(frame) = find_bytes(data, b",", 13) else {
                return false;
            };
            find_bytes(data, b"\x00;", frame + 11).is_some()
        }
        "image/webp" => {
            if data.len() < 12 {
                return false;
            }
            let end = 8usize + u32::from_le_bytes([data[4], data[5], data[6], data[7]]) as usize;
            let kind = data.get(12..16);
            20 < end
                && end <= data.len()
                && kind.is_some_and(|value| value == b"VP8 " || value == b"VP8L" || value == b"VP8X")
        }
        _ => false,
    }
}

/// `imagefiles._read`: bounded read requiring a regular file and complete image framing.
pub fn read_limited(path: &Path, limit: usize) -> Result<Vec<u8>, String> {
    if !path.is_file() {
        return Err("image does not exist or is not a regular file.".to_string());
    }
    let file = File::open(path).map_err(|error| error.to_string())?;
    let mut data = Vec::new();
    file.take(limit as u64 + 1).read_to_end(&mut data).map_err(|error| error.to_string())?;
    if data.len() > limit {
        return Err("image is too large.".to_string());
    }
    if !looks_complete(&data) {
        return Err("not a supported PNG, JPEG, GIF or WEBP image.".to_string());
    }
    Ok(data)
}

fn hex_digit(byte: u8) -> Option<u8> {
    match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        b'A'..=b'F' => Some(byte - b'A' + 10),
        _ => None,
    }
}

fn percent_decode(input: &str) -> Vec<u8> {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%'
            && index + 2 < bytes.len()
            && let (Some(high), Some(low)) = (hex_digit(bytes[index + 1]), hex_digit(bytes[index + 2]))
        {
            out.push(high * 16 + low);
            index += 3;
            continue;
        }
        out.push(bytes[index]);
        index += 1;
    }
    out
}

fn is_windows_drive_slash(raw: &str) -> bool {
    let bytes = raw.as_bytes();
    bytes.len() >= 4
        && bytes[0] == b'/'
        && bytes[1].is_ascii_alphabetic()
        && bytes[2] == b':'
        && bytes[3] == b'/'
}

/// `imagefiles._local_path`: normalize `file:` URLs and reject remote/UNC image paths.
pub fn local_path(raw: &str) -> Result<String, String> {
    local_path_platform(raw, cfg!(windows))
}

fn local_path_platform(raw: &str, windows: bool) -> Result<String, String> {
    let mut value = raw.to_string();
    if value.to_ascii_lowercase().starts_with("file:") {
        let rest = &value[5..];
        let (netloc, path) = match rest.strip_prefix("//") {
            Some(after) => match after.find('/') {
                Some(index) => (&after[..index], &after[index..]),
                None => (after, ""),
            },
            None => ("", rest),
        };
        if !(netloc.is_empty() || netloc.eq_ignore_ascii_case("localhost")) || !path.starts_with('/') {
            return Err("not a local file URL.".to_string());
        }
        let path_only = path.split(['?', '#']).next().unwrap_or(path);
        let decoded = percent_decode(path_only);
        value = String::from_utf8(decoded).map_err(|_| "not a local file URL.".to_string())?;
        if windows && is_windows_drive_slash(&value) {
            value = value[1..].to_string();
        }
    }
    if windows && value.replace('\\', "/").starts_with("//") {
        return Err("not a local file path.".to_string());
    }
    if value.contains('\0') {
        return Err("local image path contains a NUL byte.".to_string());
    }
    Ok(value)
}

fn expand_user(raw: &str) -> String {
    if raw == "~" || raw.starts_with("~/") || (cfg!(windows) && raw.starts_with("~\\")) {
        if let Ok(home) = std::env::var("HOME").or_else(|_| std::env::var("USERPROFILE")) {
            if raw == "~" {
                return home;
            }
            return format!("{home}{}", &raw[1..]);
        }
    }
    raw.to_string()
}

fn resolve_path(path: &Path) -> PathBuf {
    let absolute = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir().map(|cwd| cwd.join(path)).unwrap_or_else(|_| path.to_path_buf())
    };
    let mut resolved = PathBuf::new();
    let mut missing = false;
    for component in absolute.components() {
        match component {
            std::path::Component::Prefix(_) | std::path::Component::RootDir => {
                resolved.push(component.as_os_str());
            }
            std::path::Component::CurDir => {}
            std::path::Component::ParentDir => {
                resolved.pop();
            }
            std::path::Component::Normal(part) => {
                let candidate = resolved.join(part);
                if !missing
                    && let Ok(real) = fs::canonicalize(&candidate)
                {
                    resolved = real;
                    continue;
                }
                if !missing {
                    missing = true;
                }
                resolved.push(part);
            }
        }
    }
    resolved
}

/// `imagefiles.local_data`: read a local/relative/file URL image only from the working,
/// temporary or home image directories.
pub fn local_data(
    raw: &str,
    workdir: &Path,
    home: Option<&Path>,
    limit: usize,
) -> Result<Vec<u8>, String> {
    let normalized = local_path(raw)?;
    let expanded = expand_user(&normalized);
    let candidate = Path::new(&expanded);
    let joined = if candidate.is_absolute() {
        candidate.to_path_buf()
    } else {
        workdir.join(candidate)
    };
    let path = resolve_path(&joined);
    let mut roots = Vec::new();
    roots.push(resolve_path(workdir));
    roots.push(resolve_path(&std::env::temp_dir()));
    if !cfg!(windows) {
        roots.push(resolve_path(Path::new("/tmp")));
    }
    if let Some(home) = home {
        let images = home.join("images");
        let is_link = fs::symlink_metadata(&images)
            .map(|meta| meta.file_type().is_symlink())
            .unwrap_or(false);
        if !is_link {
            roots.push(resolve_path(&images));
        }
    }
    if !roots.iter().any(|root| path != *root && path.starts_with(root)) {
        return Err("image is outside the working, attachment and temporary directories.".to_string());
    }
    read_limited(&path, limit)
}

fn python_truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(flag)) => *flag,
        Some(Value::Number(number)) => number.as_f64().is_some_and(|value| value != 0.0 && !value.is_nan()),
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
    }
}

fn python_text(value: Option<&Value>) -> String {
    match value {
        None | Some(Value::Null) => "None".to_string(),
        Some(Value::String(text)) => text.clone(),
        Some(Value::Bool(flag)) => if *flag { "True" } else { "False" }.to_string(),
        Some(Value::Number(number)) => number.to_string(),
        Some(value) => value.to_string(),
    }
}

const BASE64_ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

fn base64_encode(data: &[u8]) -> String {
    let mut out = String::with_capacity(data.len().div_ceil(3) * 4);
    for chunk in data.chunks(3) {
        let first = chunk[0];
        let second = chunk.get(1).copied();
        let third = chunk.get(2).copied();
        out.push(BASE64_ALPHABET[(first >> 2) as usize] as char);
        out.push(BASE64_ALPHABET[(((first & 0x03) << 4) | (second.unwrap_or(0) >> 4)) as usize] as char);
        match second {
            None => out.push_str("=="),
            Some(second) => {
                out.push(BASE64_ALPHABET[(((second & 0x0f) << 2) | (third.unwrap_or(0) >> 6)) as usize] as char);
                match third {
                    None => out.push('='),
                    Some(third) => out.push(BASE64_ALPHABET[(third & 0x3f) as usize] as char),
                }
            }
        }
    }
    out
}

fn base64_value(byte: u8) -> Option<u8> {
    match byte {
        b'A'..=b'Z' => Some(byte - b'A'),
        b'a'..=b'z' => Some(byte - b'a' + 26),
        b'0'..=b'9' => Some(byte - b'0' + 52),
        b'+' => Some(62),
        b'/' => Some(63),
        _ => None,
    }
}

fn base64_decode_strict(input: &str) -> Result<Vec<u8>, String> {
    let bytes = input.as_bytes();
    if bytes.is_empty() {
        return Ok(Vec::new());
    }
    if bytes.len() % 4 != 0 {
        return Err("Incorrect padding".to_string());
    }
    let padding = if bytes.ends_with(b"==") {
        2
    } else if bytes.ends_with(b"=") {
        1
    } else {
        0
    };
    let data = &bytes[..bytes.len() - padding];
    if data.contains(&b'=') {
        return Err("Only base64 data is allowed".to_string());
    }
    let mut out = Vec::with_capacity(data.len() / 4 * 3 + 2);
    let mut index = 0;
    while index + 4 <= data.len() {
        let a = base64_value(data[index]).ok_or("Only base64 data is allowed")?;
        let b = base64_value(data[index + 1]).ok_or("Only base64 data is allowed")?;
        let c = base64_value(data[index + 2]).ok_or("Only base64 data is allowed")?;
        let d = base64_value(data[index + 3]).ok_or("Only base64 data is allowed")?;
        out.push((a << 2) | (b >> 4));
        out.push((b << 4) | (c >> 2));
        out.push((c << 6) | d);
        index += 4;
    }
    let rest = &data[index..];
    match rest.len() {
        0 => {}
        2 => {
            let a = base64_value(rest[0]).ok_or("Only base64 data is allowed")?;
            let b = base64_value(rest[1]).ok_or("Only base64 data is allowed")?;
            out.push((a << 2) | (b >> 4));
        }
        3 => {
            let a = base64_value(rest[0]).ok_or("Only base64 data is allowed")?;
            let b = base64_value(rest[1]).ok_or("Only base64 data is allowed")?;
            let c = base64_value(rest[2]).ok_or("Only base64 data is allowed")?;
            out.push((a << 2) | (b >> 4));
            out.push((b << 4) | (c >> 2));
        }
        _ => return Err("Incorrect padding".to_string()),
    }
    Ok(out)
}

fn sha256_hex(data: &[u8]) -> String {
    let digest = Sha256::digest(data);
    digest.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn is_link(path: &Path) -> bool {
    match fs::symlink_metadata(path) {
        Ok(metadata) => {
            #[cfg(windows)]
            {
                use std::os::windows::fs::MetadataExt;
                metadata.file_type().is_symlink() || metadata.file_attributes() & 0x400 != 0
            }
            #[cfg(not(windows))]
            {
                metadata.file_type().is_symlink()
            }
        }
        Err(_) => false,
    }
}

fn replace_file(source: &Path, target: &Path) -> std::io::Result<()> {
    for attempt in 0..40 {
        match fs::rename(source, target) {
            Ok(()) => return Ok(()),
            Err(error) if error.kind() == std::io::ErrorKind::PermissionDenied && attempt < 39 => {
                std::thread::sleep(Duration::from_millis(25));
            }
            Err(error) => return Err(error),
        }
    }
    unreachable!()
}

static TEMP_COUNTER: AtomicU64 = AtomicU64::new(0);

fn temp_path(folder: &Path) -> PathBuf {
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or(0);
    let count = TEMP_COUNTER.fetch_add(1, Ordering::Relaxed);
    folder.join(format!(".image-{}-{stamp}-{count}.tmp", std::process::id()))
}

fn create_temp_file(folder: &Path) -> std::io::Result<(PathBuf, File)> {
    let mut options = OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    for _ in 0..16 {
        let path = temp_path(folder);
        match options.open(&path) {
            Ok(file) => return Ok((path, file)),
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(error),
        }
    }
    Err(std::io::Error::new(std::io::ErrorKind::AlreadyExists, "could not create temporary image file"))
}

/// `imagefiles._store`: publish a content-addressed image snapshot inside `home/image-blobs`.
pub fn store(home: &Path, data: &[u8]) -> Result<String, String> {
    let folder = home.join(DIRECTORY);
    let mut builder = fs::DirBuilder::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    match builder.create(&folder) {
        Ok(()) => {}
        Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {}
        Err(error) => return Err(error.to_string()),
    }
    if is_link(&folder) {
        return Err("invalid image storage directory.".to_string());
    }
    if !folder.is_dir() {
        return Err("File exists".to_string());
    }
    let digest = sha256_hex(data);
    let target = folder.join(&digest);
    if !target.exists() {
        let (temp, mut file) = create_temp_file(&folder).map_err(|error| error.to_string())?;
        let written = file.write_all(data).and_then(|()| file.flush());
        drop(file);
        let result = match written {
            Ok(()) => replace_file(&temp, &target),
            Err(error) => Err(error),
        };
        let _ = fs::remove_file(&temp);
        if let Err(error) = result {
            return Err(error.to_string());
        }
    }
    Ok(format!("{PREFIX}{digest}"))
}

fn block_url(block: &Map<String, Value>) -> Option<Value> {
    match block.get("type").and_then(Value::as_str) {
        Some("image") => {
            let source = block
                .get("source")
                .filter(|value| python_truthy(Some(value)))
                .cloned()
                .unwrap_or_else(|| json!({}));
            if let Some(source) = source.as_object() {
                if source.get("type").and_then(Value::as_str) == Some("base64")
                    && python_truthy(source.get("data"))
                {
                    return None;
                }
                if source.get("type").and_then(Value::as_str) == Some("url")
                    && python_truthy(source.get("url"))
                {
                    return source.get("url").cloned();
                }
            }
            block.get("path").cloned()
        }
        Some("image_url") | Some("input_image") => {
            let mut raw = block.get("image_url").cloned();
            loop {
                match raw {
                    Some(Value::Object(map)) => {
                        raw = if python_truthy(map.get("url")) {
                            map.get("url").cloned()
                        } else {
                            map.get("image_url").cloned()
                        };
                    }
                    _ => break,
                }
            }
            if python_truthy(raw.as_ref()) {
                raw
            } else {
                block.get("path").cloned()
            }
        }
        _ => None,
    }
}

struct ReplaceContext<'a> {
    provider: &'a str,
    inline: bool,
    convert: &'a mut dyn FnMut(&str) -> Result<Option<String>, String>,
}

fn replace_part(block: &Value, context: &mut ReplaceContext<'_>) -> Result<(Value, bool), String> {
    let Some(object) = block.as_object() else {
        return Ok((block.clone(), false));
    };
    if object.get("type").and_then(Value::as_str) == Some("tool_result")
        && object.get("content").is_some_and(Value::is_array)
    {
        return replace_message(block, context);
    }
    let mut url = block_url(object);
    if context.inline && object.get("type").and_then(Value::as_str) == Some("image") {
        if let Some(Value::Object(source)) = object.get("source") {
            if source.get("type").and_then(Value::as_str) == Some("base64") {
                let media_type = python_text(source.get("media_type"));
                let data = python_text(source.get("data"));
                url = Some(Value::String(format!("data:{media_type};base64,{data}")));
            }
        }
    }
    let Some(url) = url.as_ref().and_then(Value::as_str).filter(|text| !text.is_empty()) else {
        return Ok((block.clone(), false));
    };
    let cache = if object.contains_key("cache_control") {
        object.get("cache_control").cloned()
    } else {
        None
    };
    let mut add_cache = |map: &mut Map<String, Value>| {
        if object.contains_key("cache_control") {
            map.insert("cache_control".to_string(), cache.clone().unwrap_or(Value::Null));
        }
    };
    let value = match (context.convert)(url) {
        Err(reason) => {
            let mut out = Map::new();
            let kind = if context.provider == "openai-responses" { "input_text" } else { "text" };
            out.insert("type".to_string(), json!(kind));
            out.insert("text".to_string(), json!(format!("[harness] image not sent: {reason}")));
            add_cache(&mut out);
            return Ok((Value::Object(out), true));
        }
        Ok(None) => return Ok((block.clone(), false)),
        Ok(Some(value)) => value,
    };
    let mut detail = object.get("detail").cloned();
    if let Some(Value::Object(raw)) = object.get("image_url") {
        if raw.contains_key("detail") {
            detail = raw.get("detail").cloned();
        }
    }
    let detail = detail.filter(|value| matches!(value.as_str(), Some("auto" | "low" | "high")));
    if context.provider == "anthropic" {
        let mut source = Map::new();
        if value.starts_with(PREFIX) {
            source.insert("type".to_string(), json!("url"));
            source.insert("url".to_string(), json!(value));
        } else {
            let rest = value.get(5..).unwrap_or("");
            let (mime, data) = rest.split_once(";base64,").ok_or_else(|| "invalid image data URL.".to_string())?;
            source.insert("type".to_string(), json!("base64"));
            source.insert("media_type".to_string(), json!(mime));
            source.insert("data".to_string(), json!(data));
        }
        let mut out = Map::new();
        out.insert("type".to_string(), json!("image"));
        out.insert("source".to_string(), Value::Object(source));
        add_cache(&mut out);
        Ok((Value::Object(out), true))
    } else if context.provider == "openai-responses" {
        let mut out = Map::new();
        out.insert("type".to_string(), json!("input_image"));
        out.insert("image_url".to_string(), json!(value));
        if let Some(detail) = detail {
            out.insert("detail".to_string(), detail);
        }
        Ok((Value::Object(out), true))
    } else {
        let mut image = Map::new();
        image.insert("url".to_string(), json!(value));
        if let Some(detail) = detail {
            image.insert("detail".to_string(), detail);
        }
        let mut out = Map::new();
        out.insert("type".to_string(), json!("image_url"));
        out.insert("image_url".to_string(), Value::Object(image));
        add_cache(&mut out);
        Ok((Value::Object(out), true))
    }
}

fn replace_message(item: &Value, context: &mut ReplaceContext<'_>) -> Result<(Value, bool), String> {
    let old = item.get("content").and_then(Value::as_array).ok_or_else(|| "content is not a list".to_string())?;
    let mut new_parts = Vec::with_capacity(old.len());
    let mut changed = false;
    for part in old {
        let (new_part, part_changed) = replace_part(part, context)?;
        changed |= part_changed;
        new_parts.push(new_part);
    }
    if !changed {
        return Ok((item.clone(), false));
    }
    let mut copy = item.as_object().cloned().ok_or_else(|| "message is not an object".to_string())?;
    copy.insert("content".to_string(), Value::Array(new_parts));
    Ok((Value::Object(copy), true))
}

fn replace_items(
    items: &[Value],
    provider: &str,
    convert: &mut dyn FnMut(&str) -> Result<Option<String>, String>,
    inline: bool,
) -> Result<Vec<Value>, String> {
    let mut context = ReplaceContext { provider, inline, convert };
    let mut result = Vec::with_capacity(items.len());
    for item in items {
        let is_user = item.as_object().is_some_and(|object| {
            object.get("role").and_then(Value::as_str) == Some("user")
                && object.get("content").is_some_and(Value::is_array)
        });
        if is_user {
            let (new_item, changed) = replace_message(item, &mut context)?;
            result.push(if changed { new_item } else { item.clone() });
        } else {
            result.push(item.clone());
        }
    }
    Ok(result)
}

fn is_scheme(url: &str) -> bool {
    let bytes = url.as_bytes();
    let Some(&first) = bytes.first() else {
        return false;
    };
    if !first.is_ascii_alphabetic() {
        return false;
    }
    let mut index = 1;
    while index < bytes.len() {
        let byte = bytes[index];
        if byte == b':' {
            return true;
        }
        if !(byte.is_ascii_alphanumeric() || matches!(byte, b'+' | b'.' | b'-')) {
            return false;
        }
        index += 1;
    }
    false
}

fn is_windows_drive_path(url: &str, windows: bool) -> bool {
    if !windows {
        return false;
    }
    let bytes = url.as_bytes();
    bytes.len() >= 3 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':' && matches!(bytes[2], b'/' | b'\\')
}

fn is_file_prefix(url: &str) -> bool {
    url.len() >= 5 && url.as_bytes()[..5].eq_ignore_ascii_case(b"file:")
}

fn freeze_url(
    home: &Path,
    url: &str,
    pending: bool,
    workdir: &Path,
    limit: usize,
    windows: bool,
) -> Result<Option<String>, String> {
    if pending && url.starts_with("data:image/") && url.contains(";base64,") {
        let encoded = url.split_once(";base64,").map(|(_, rest)| rest).unwrap_or("");
        let data = base64_decode_strict(encoded)?;
        if data.len() > MAX_BYTES || !looks_complete(&data) {
            return Err("invalid or oversized image attachment.".to_string());
        }
        return Ok(Some(store(home, &data)?));
    }
    if !is_windows_drive_path(url, windows) && !is_file_prefix(url) && is_scheme(url) {
        return Ok(None);
    }
    let data = local_data(url, workdir, Some(home), limit)?;
    Ok(Some(store(home, &data)?))
}

fn capture_workdir(cfg: &Value) -> Result<PathBuf, String> {
    match cfg.get("workdir").filter(|value| python_truthy(Some(value))) {
        None => Ok(PathBuf::from("/app")),
        Some(Value::String(text)) => Ok(PathBuf::from(text)),
        Some(_) => Err("workdir must be a path string".to_string()),
    }
}

fn capture_limit(cfg: &Value) -> usize {
    match cfg.get("image_max_bytes") {
        Some(Value::Number(number)) if number.is_i64() || number.is_u64() => {
            if let Some(value) = number.as_i64() {
                if value > 0 { (value as usize).min(MAX_BYTES) } else { MAX_BYTES }
            } else if let Some(value) = number.as_u64() {
                usize::try_from(value).unwrap_or(MAX_BYTES).min(MAX_BYTES)
            } else {
                MAX_BYTES
            }
        }
        _ => MAX_BYTES,
    }
}

/// `imagefiles.capture`: freeze explicit local/data image attachments into session snapshots.
pub fn capture(
    home: &Path,
    items: &[Value],
    provider: &str,
    pending: Option<&Value>,
    cfg: &Value,
) -> Result<Vec<Value>, String> {
    let windows = cfg!(windows);
    if let Some(pending) = pending {
        let mut freeze = |url: &str| {
            let workdir = capture_workdir(cfg)?;
            freeze_url(home, url, true, &workdir, capture_limit(cfg), windows)
        };
        replace_items(std::slice::from_ref(pending), provider, &mut freeze, true)
    } else {
        let mut freeze = |url: &str| {
            let workdir = capture_workdir(cfg)?;
            freeze_url(home, url, false, &workdir, capture_limit(cfg), windows)
        };
        replace_items(items, provider, &mut freeze, false)
    }
}

fn is_lower_hex_digest(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

/// `imagefiles.outgoing`: expand session snapshots back into data URLs only in provider requests.
pub fn outgoing(home: &Path, items: &[Value], provider: &str) -> Result<Vec<Value>, String> {
    let mut encoded: HashMap<String, String> = HashMap::new();
    let mut expand = |url: &str| -> Result<Option<String>, String> {
        if !url.starts_with(PREFIX) {
            return Ok(None);
        }
        if let Some(value) = encoded.get(url) {
            return Ok(Some(value.clone()));
        }
        let digest = &url[PREFIX.len()..];
        let folder = home.join(DIRECTORY);
        if !is_lower_hex_digest(digest) || is_link(&folder) || is_link(&folder.join(digest)) {
            return Err("invalid image snapshot.".to_string());
        }
        let data = read_limited(&folder.join(digest), MAX_BYTES)?;
        if sha256_hex(&data) != digest {
            return Err("image snapshot has changed.".to_string());
        }
        let value = format!("data:{};base64,{}", image_mime(&data), base64_encode(&data));
        encoded.insert(url.to_string(), value.clone());
        Ok(Some(value))
    };
    replace_items(items, provider, &mut expand, false)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn png_chunk(kind: &[u8; 4], body: &[u8]) -> Vec<u8> {
        let mut chunk = Vec::new();
        chunk.extend_from_slice(&(body.len() as u32).to_be_bytes());
        chunk.extend_from_slice(kind);
        chunk.extend_from_slice(body);
        let mut crc_input = kind.to_vec();
        crc_input.extend_from_slice(body);
        chunk.extend_from_slice(&crc32(&crc_input).to_be_bytes());
        chunk
    }

    fn minimal_png() -> Vec<u8> {
        let mut data = b"\x89PNG\r\n\x1a\n".to_vec();
        data.extend_from_slice(&png_chunk(b"IHDR", &[0, 0, 0, 1, 0, 0, 0, 1, 8, 2, 0, 0, 0]));
        data.extend_from_slice(&png_chunk(b"IDAT", b"\x78\x9c\x63\x00\x01\x00\x00\x05\x00\x01"));
        data.extend_from_slice(&png_chunk(b"IEND", b""));
        data
    }

    #[test]
    fn sniffing_and_framing_checks_match_signatures() {
        assert_eq!(image_mime(b"\x89PNG\r\n\x1a\nrest"), "image/png");
        assert_eq!(image_mime(b"\xff\xd8\xffrest"), "image/jpeg");
        assert_eq!(image_mime(b"GIF87arest"), "image/gif");
        assert_eq!(image_mime(b"GIF89arest"), "image/gif");
        assert_eq!(image_mime(b"RIFF\x08\x00\x00\x00WEBPVP8X"), "image/webp");
        assert_eq!(image_mime(b"<svg></svg>"), "");

        let png = minimal_png();
        assert!(complete_png(&png));
        assert!(looks_complete(&png));
        let mut corrupted = png.clone();
        let last = corrupted.len() - 1;
        corrupted[last] ^= 0xff;
        assert!(!complete_png(&corrupted));
        assert!(!complete_png(&png[..png.len() - 4]));

        let jpeg = b"\xff\xd8\xff\xe0\x00\x00\xff\xda\x00\x08\x01\x02\x03\x04\x05\x06\xff\xd9";
        assert!(looks_complete(jpeg));
        assert!(!looks_complete(&jpeg[..jpeg.len() - 1]));

        let mut gif = b"GIF89a".to_vec();
        gif.extend_from_slice(&[0; 7]);
        gif.extend_from_slice(b",\x00\x00\x00\x00\x00");
        gif.extend_from_slice(&[0; 5]);
        gif.extend_from_slice(b"\x00;");
        assert!(looks_complete(&gif));
        assert!(!looks_complete(&gif[..gif.len() - 1]));

        let webp = b"RIFF\x0e\x00\x00\x00WEBPVP8X0123456789";
        assert!(looks_complete(webp));
        let mut short = webp.to_vec();
        short[4] = 0x04;
        assert!(!looks_complete(&short));
    }

    #[test]
    fn read_limited_requires_regular_complete_images_within_limit() {
        let dir = tempfile::tempdir().unwrap();
        let png = minimal_png();
        let path = dir.path().join("shot.bin");
        fs::write(&path, &png).unwrap();
        assert_eq!(read_limited(&path, png.len()).unwrap(), png);
        assert_eq!(read_limited(&path, png.len() - 1).unwrap_err(), "image is too large.");
        assert_eq!(
            read_limited(dir.path(), 100).unwrap_err(),
            "image does not exist or is not a regular file."
        );
        let bad = dir.path().join("bad.png");
        fs::write(&bad, b"not an image").unwrap();
        assert_eq!(
            read_limited(&bad, 100).unwrap_err(),
            "not a supported PNG, JPEG, GIF or WEBP image."
        );
    }

    #[test]
    fn local_path_handles_file_urls_remote_hosts_and_nul_bytes() {
        assert_eq!(local_path_platform("file:///D:/demo/a%20b.png", true).unwrap(), "D:/demo/a b.png");
        assert!(local_path_platform("file:////remote/share/a.png", true).is_err());
        assert!(local_path_platform(r"\\remote\share\demo.png", true).is_err());
        assert_eq!(local_path_platform("file:///tmp/a%20b.png#!/x", false).unwrap(), "/tmp/a b.png");
        assert_eq!(local_path_platform("file://localhost/tmp/a%ZZ.png", false).unwrap(), "/tmp/a%ZZ.png");
        assert!(local_path_platform("file://remote/a.png", false).is_err());
        assert!(local_path_platform("file:relative.png", false).is_err());
        assert!(local_path_platform("bad\0path", false).is_err());
        assert_eq!(local_path_platform("relative/demo.png", false).unwrap(), "relative/demo.png");
    }

    #[test]
    fn local_data_reads_from_workdir_and_rejects_missing_or_nul_paths() {
        let dir = tempfile::tempdir().unwrap();
        let png = minimal_png();
        fs::write(dir.path().join("shot.png"), &png).unwrap();
        assert_eq!(local_data("shot.png", dir.path(), None, png.len()).unwrap(), png);
        assert_eq!(
            local_data("missing.png", dir.path(), None, png.len()).unwrap_err(),
            "image does not exist or is not a regular file."
        );
        assert_eq!(
            local_data("/nonexistent-root-xyz/a.png", dir.path(), None, png.len()).unwrap_err(),
            "image is outside the working, attachment and temporary directories."
        );
        assert!(local_data("bad\0.png", dir.path(), None, png.len()).is_err());
    }

    #[test]
    fn base64_codec_matches_python_strict_decoding() {
        assert_eq!(base64_encode(b""), "");
        assert_eq!(base64_encode(b"f"), "Zg==");
        assert_eq!(base64_encode(b"fo"), "Zm8=");
        assert_eq!(base64_encode(b"foo"), "Zm9v");
        assert_eq!(base64_encode(&[0xfb, 0xff]), "+/8=");
        let png = minimal_png();
        let encoded = base64_encode(&png);
        assert_eq!(base64_decode_strict(&encoded).unwrap(), png);
        assert_eq!(base64_decode_strict("").unwrap(), b"");
        assert_eq!(base64_decode_strict("YQ==").unwrap(), b"a");
        assert_eq!(base64_decode_strict("Zm8=").unwrap(), b"fo");
        assert_eq!(base64_decode_strict("Zm9v").unwrap(), b"foo");
        for bad in ["YQ", "YQ=", "YQ===", "Y Q==", "YQ==\n", "-_8=", "A===", "YQ==YQ=="] {
            assert!(base64_decode_strict(bad).is_err(), "{bad:?} should be rejected");
        }
    }

    #[test]
    fn store_publishes_digest_snapshots_and_rejects_links_or_files() {
        let dir = tempfile::tempdir().unwrap();
        let png = minimal_png();
        let first = store(dir.path(), &png).unwrap();
        assert_eq!(first, format!("{PREFIX}{}", sha256_hex(&png)));
        let folder = dir.path().join(DIRECTORY);
        assert_eq!(fs::read(folder.join(&first[PREFIX.len()..])).unwrap(), png);
        assert_eq!(store(dir.path(), &png).unwrap(), first);
        assert_eq!(fs::read_dir(&folder).unwrap().count(), 1);

        let file_home = tempfile::tempdir().unwrap();
        fs::write(file_home.path().join(DIRECTORY), b"file").unwrap();
        assert_eq!(store(file_home.path(), &png).unwrap_err(), "File exists");

        #[cfg(unix)]
        {
            use std::os::unix::fs::symlink;
            let link_home = tempfile::tempdir().unwrap();
            let outside = tempfile::tempdir().unwrap();
            symlink(outside.path(), link_home.path().join(DIRECTORY)).unwrap();
            assert_eq!(store(link_home.path(), &png).unwrap_err(), "invalid image storage directory.");
            assert!(fs::read_dir(outside.path()).unwrap().next().is_none());
        }
    }

    #[test]
    fn capture_freezes_local_and_pending_images_for_provider_shapes() {
        let home = tempfile::tempdir().unwrap();
        let work = home.path().join("work");
        fs::create_dir(&work).unwrap();
        let png = minimal_png();
        fs::write(work.join("shot.png"), &png).unwrap();
        let digest = sha256_hex(&png);
        let snapshot = format!("{PREFIX}{digest}");
        let cfg = json!({"workdir": work.to_string_lossy()});
        let data_uri = format!("data:image/png;base64,{}", base64_encode(&png));
        let items = json!([
            {"role": "user", "content": [
                {"type": "text", "text": "inspect"},
                {"type": "image_url", "image_url": {"url": "shot.png", "detail": "low"},
                 "cache_control": {"type": "ephemeral"}},
                {"type": "image_url", "image_url": {"url": "missing.png"},
                 "cache_control": {"type": "ephemeral"}},
                {"type": "input_image", "image_url": "https://example.test/a.png"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                             "data": base64_encode(&png)}},
                {"type": "tool_result", "content": [{"type": "image_url", "image_url": {"url": "shot.png"}}]}
            ]},
            {"role": "assistant", "content": [{"type": "image_url", "image_url": {"url": "shot.png"}}]},
            {"role": "user", "content": "shot.png"}
        ]);
        let list = items.as_array().unwrap();
        let out = capture(home.path(), list, "openai-chat", None, &cfg).unwrap();
        let content = out[0]["content"].as_array().unwrap();
        assert_eq!(content[0], json!({"type": "text", "text": "inspect"}));
        assert_eq!(
            content[1],
            json!({"type": "image_url", "image_url": {"url": snapshot, "detail": "low"},
                   "cache_control": {"type": "ephemeral"}})
        );
        assert_eq!(
            content[2],
            json!({"type": "text", "text": "[harness] image not sent: image does not exist or is not a regular file.",
                   "cache_control": {"type": "ephemeral"}})
        );
        assert_eq!(content[3], json!({"type": "input_image", "image_url": "https://example.test/a.png"}));
        assert_eq!(content[4], list[0]["content"][4]);
        assert_eq!(
            content[5]["content"][0],
            json!({"type": "image_url", "image_url": {"url": snapshot}})
        );
        assert_eq!(out[1], list[1]);
        assert_eq!(out[2], list[2]);

        let pending = json!({"role": "user", "content": [
            {"type": "input_image", "image_url": data_uri, "detail": "auto"},
            {"type": "text", "text": "hi"}
        ]});
        let pending_out = capture(home.path(), &[], "openai-chat", Some(&pending), &cfg).unwrap();
        assert_eq!(
            pending_out,
            vec![json!({"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": snapshot, "detail": "auto"}},
                {"type": "text", "text": "hi"}
            ]})]
        );
        let anthropic_pending = json!({"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                          "data": base64_encode(&png)},
             "cache_control": {"type": "ephemeral"}}
        ]});
        let anthropic_out = capture(home.path(), &[], "anthropic", Some(&anthropic_pending), &cfg).unwrap();
        assert_eq!(
            anthropic_out[0]["content"][0],
            json!({"type": "image", "source": {"type": "url", "url": snapshot},
                   "cache_control": {"type": "ephemeral"}})
        );
    }

    #[test]
    fn capture_rejects_bad_pending_data_limits_and_non_local_urls() {
        let home = tempfile::tempdir().unwrap();
        let work = home.path().join("work");
        fs::create_dir(&work).unwrap();
        let png = minimal_png();
        fs::write(work.join("shot.png"), &png).unwrap();
        fs::write(work.join("big.png"), [png.as_slice(), b"trailing"].concat()).unwrap();
        let cfg = json!({"workdir": work.to_string_lossy(), "image_max_bytes": png.len()});
        let bad_data = json!({"role": "user", "content": [
            {"type": "input_image", "image_url": "data:image/png;base64,!!!"}
        ]});
        let bad_out = capture(home.path(), &[], "openai-responses", Some(&bad_data), &cfg).unwrap();
        assert_eq!(bad_out[0]["content"][0]["type"], "input_text");
        assert!(bad_out[0]["content"][0]["text"].as_str().unwrap().starts_with("[harness] image not sent: "));

        let damaged = format!("data:image/png;base64,{}", base64_encode(b"\x89PNG\r\n\x1a\n"));
        let damaged_pending = json!({"role": "user", "content": [
            {"type": "input_image", "image_url": damaged}
        ]});
        let damaged_out = capture(home.path(), &[], "openai-chat", Some(&damaged_pending), &cfg).unwrap();
        assert_eq!(
            damaged_out[0]["content"][0]["text"],
            "[harness] image not sent: invalid or oversized image attachment."
        );
        let big = json!([{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "big.png"}},
            {"type": "image_url", "image_url": {"url": "shot.png"}}
        ]}]);
        let out = capture(home.path(), big.as_array().unwrap(), "openai-chat", None, &cfg).unwrap();
        assert_eq!(out[0]["content"][0]["text"], "[harness] image not sent: image is too large.");
        assert!(out[0]["content"][1]["image_url"]["url"].as_str().unwrap().starts_with(PREFIX));
        assert_eq!(capture_limit(&json!({"image_max_bytes": true})), MAX_BYTES);
        assert_eq!(capture_limit(&json!({"image_max_bytes": 10.5})), MAX_BYTES);
        assert_eq!(capture_limit(&json!({"image_max_bytes": 0})), MAX_BYTES);
        assert_eq!(capture_limit(&json!({"image_max_bytes": 12})), 12);
        assert_eq!(capture_limit(&json!({"image_max_bytes": u64::MAX})), MAX_BYTES);
    }

    #[test]
    fn outgoing_expands_snapshots_and_reports_invalid_or_changed_files() {
        let home = tempfile::tempdir().unwrap();
        let png = minimal_png();
        let snapshot = store(home.path(), &png).unwrap();
        let digest = snapshot[PREFIX.len()..].to_string();
        let data_uri = format!("data:image/png;base64,{}", base64_encode(&png));
        let missing = format!("{PREFIX}{}", "a".repeat(64));
        let items = json!([
            {"role": "user", "content": [
                {"type": "input_image", "image_url": snapshot, "detail": "high"},
                {"type": "image", "source": {"type": "url", "url": snapshot}},
                {"type": "image_url", "image_url": {"url": "https://example.test/x.png"}},
                {"type": "tool_result", "content": [{"type": "image_url", "image_url": {"url": snapshot}}]},
                {"type": "image_url", "image_url": {"url": "freehand-image:bad"},
                 "cache_control": {"type": "ephemeral"}}
            ]},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": missing},
                 "cache_control": {"type": "ephemeral"}}
            ]},
            {"role": "assistant", "content": [{"type": "image_url", "image_url": {"url": snapshot}}]}
        ]);
        let list = items.as_array().unwrap();
        let responses = outgoing(home.path(), list, "openai-responses").unwrap();
        let content = responses[0]["content"].as_array().unwrap();
        assert_eq!(content[0], json!({"type": "input_image", "image_url": data_uri, "detail": "high"}));
        assert_eq!(content[1], json!({"type": "input_image", "image_url": data_uri}));
        assert_eq!(content[2], list[0]["content"][2]);
        assert_eq!(content[3]["content"][0], json!({"type": "input_image", "image_url": data_uri}));
        assert_eq!(
            content[4],
            json!({"type": "input_text", "text": "[harness] image not sent: invalid image snapshot.",
                   "cache_control": {"type": "ephemeral"}})
        );
        assert_eq!(
            responses[1]["content"][0],
            json!({"type": "input_text",
                   "text": "[harness] image not sent: image does not exist or is not a regular file.",
                   "cache_control": {"type": "ephemeral"}})
        );
        assert_eq!(responses[2], list[2]);

        let anthropic = outgoing(home.path(), list, "anthropic").unwrap();
        let content = anthropic[0]["content"].as_array().unwrap();
        assert_eq!(
            content[0],
            json!({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                "data": base64_encode(&png)}})
        );
        assert_eq!(
            content[1],
            json!({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                "data": base64_encode(&png)}})
        );
        assert_eq!(
            content[3]["content"][0],
            json!({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                "data": base64_encode(&png)}})
        );
        let chat = outgoing(home.path(), list, "openai-chat").unwrap();
        assert_eq!(
            chat[0]["content"][0],
            json!({"type": "image_url", "image_url": {"url": data_uri, "detail": "high"}})
        );
        assert_eq!(
            chat[0]["content"][4],
            json!({"type": "text", "text": "[harness] image not sent: invalid image snapshot.",
                   "cache_control": {"type": "ephemeral"}})
        );

        let blob = home.path().join(DIRECTORY).join(&digest);
        fs::write(&blob, [png.as_slice(), b"changed"].concat()).unwrap();
        let changed = outgoing(home.path(), list, "openai-chat").unwrap();
        assert_eq!(
            changed[0]["content"][0]["text"],
            "[harness] image not sent: image snapshot has changed."
        );
    }
}
