//! Image attachment file helpers from `runtime/imagefiles.py`: signature sniffing, framing checks,
//! bounded file reads and local path/URL validation.

use std::fs::{self, File};
use std::io::Read;
use std::path::{Path, PathBuf};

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
}
