//! Platform boot UUID resolution matching `src/sleepi/boot.py` at `2bf28fc`.
//! A missing source never mints a random UUID.

use std::fmt;
use std::fs;
use std::path::{Path, PathBuf};

use crate::traits::BootIdentityProvider;

pub const LINUX_BOOT_ID_PATH: &str = "/proc/sys/kernel/random/boot_id";
pub const MACOS_BOOT_SYSCTL: &str = "kern.bootsessionuuid";
pub const FREEBSD_BOOT_SYSCTL: &str = "kern.boottime";

/// UUIDv5(NAMESPACE_URL, "https://github.com/ndx-au/sleepi/boot/freebsd-boottime")
/// Precomputed to match Python `uuid.uuid5(uuid.NAMESPACE_URL, ...)` exactly.
pub const FREEBSD_BOOT_NAMESPACE_BYTES: [u8; 16] = [
    0x6b, 0xa7, 0xb8, 0x11, 0x9d, 0xad, 0x11, 0xd1, 0x80, 0xb4, 0x00, 0xc0, 0x4f, 0xd4, 0x30, 0xc8,
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BootIdentityUnavailable(pub String);

impl fmt::Display for BootIdentityUnavailable {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for BootIdentityUnavailable {}

pub fn source_kind_for_system(system: &str) -> Result<&'static str, BootIdentityUnavailable> {
    match system {
        "Linux" => Ok("linux-proc"),
        "Darwin" => Ok("macos-bootsessionuuid"),
        "FreeBSD" => Ok("freebsd-boottime"),
        other => Err(BootIdentityUnavailable(format!(
            "Boot identity is unavailable: unsupported system {other}"
        ))),
    }
}

/// Validate and normalize a canonical lowercase 36-char UUID string.
pub fn parse_uuid_str(text: &str, label: &str) -> Result<String, BootIdentityUnavailable> {
    let trimmed = text.trim();
    let hex: String = trimmed.chars().filter(|&c| c != '-').collect();
    if hex.len() != 32 || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(BootIdentityUnavailable(format!(
            "Boot identity is unavailable: {label}"
        )));
    }
    if trimmed.len() != 32 && trimmed.len() != 36 {
        return Err(BootIdentityUnavailable(format!(
            "Boot identity is unavailable: {label}"
        )));
    }
    if trimmed.len() == 36 {
        let bytes = trimmed.as_bytes();
        if bytes[8] != b'-' || bytes[13] != b'-' || bytes[18] != b'-' || bytes[23] != b'-' {
            return Err(BootIdentityUnavailable(format!(
                "Boot identity is unavailable: {label}"
            )));
        }
    }
    let lower = hex.to_ascii_lowercase();
    Ok(format!(
        "{}-{}-{}-{}-{}",
        &lower[0..8],
        &lower[8..12],
        &lower[12..16],
        &lower[16..20],
        &lower[20..32]
    ))
}

/// Linux/WSL 2 procfs boot_id provider.
#[derive(Debug, Clone)]
pub struct LinuxProcSource {
    pub path: PathBuf,
}

impl Default for LinuxProcSource {
    fn default() -> Self {
        Self {
            path: PathBuf::from(LINUX_BOOT_ID_PATH),
        }
    }
}

impl LinuxProcSource {
    pub fn with_path(path: impl AsRef<Path>) -> Self {
        Self {
            path: path.as_ref().to_path_buf(),
        }
    }
}

impl BootIdentityProvider for LinuxProcSource {
    fn read_boot_id(&self) -> Result<String, BootIdentityUnavailable> {
        let text = fs::read_to_string(&self.path).map_err(|_| {
            BootIdentityUnavailable(format!(
                "Boot identity is unavailable: {}",
                self.path.display()
            ))
        })?;
        parse_uuid_str(&text, &self.path.display().to_string())
    }
}

/// Read the host's boot identity from its native source.
#[cfg(not(target_os = "macos"))]
pub fn read_native_boot_id() -> Result<String, BootIdentityUnavailable> {
    LinuxProcSource::default().read_boot_id()
}

/// Read the Darwin kernel's persistent per-boot UUID.
#[cfg(target_os = "macos")]
pub fn read_native_boot_id() -> Result<String, BootIdentityUnavailable> {
    let mut buffer = [0_u8; 128];
    let mut size = buffer.len();
    // The name is NUL-terminated and the writable buffer has size bytes.
    // Passing no new value makes the sysctl read-only.
    let status = unsafe {
        libc::sysctlbyname(
            c"kern.bootsessionuuid".as_ptr(),
            buffer.as_mut_ptr().cast(),
            &mut size,
            std::ptr::null_mut(),
            0,
        )
    };
    if status != 0 || size > buffer.len() {
        return Err(BootIdentityUnavailable(format!(
            "Boot identity is unavailable: {MACOS_BOOT_SYSCTL}"
        )));
    }
    parse_boot_session_uuid(&buffer[..size])
}

/// Parse macOS `kern.bootsessionuuid` raw bytes.
pub fn parse_boot_session_uuid(raw: &[u8]) -> Result<String, BootIdentityUnavailable> {
    let slice = raw.split(|&b| b == 0).next().unwrap_or(&[]);
    let text = String::from_utf8_lossy(slice);
    parse_uuid_str(text.trim(), MACOS_BOOT_SYSCTL)
}

/// Parse FreeBSD `kern.boottime` output (`{ sec = 1700000000, usec = 123456 }`).
pub fn parse_freebsd_boottime(text: &str) -> Result<(i64, i64), BootIdentityUnavailable> {
    let err = || {
        BootIdentityUnavailable(format!(
            "Boot identity is unavailable: {FREEBSD_BOOT_SYSCTL}"
        ))
    };
    let sec_pos = text.find("sec").ok_or_else(err)?;
    let after_sec = &text[sec_pos + 3..];
    let after_sep = after_sec
        .trim_start()
        .strip_prefix('=')
        .or_else(|| after_sec.trim_start().strip_prefix(':'))
        .ok_or_else(err)?
        .trim_start();
    let sec_len = after_sep
        .bytes()
        .enumerate()
        .take_while(|&(i, b)| (i == 0 && b == b'-') || b.is_ascii_digit())
        .count();
    let sec: i64 = after_sep[..sec_len].parse().map_err(|_| err())?;

    let rest = &after_sep[sec_len..];
    let usec_pos = rest.find("usec").ok_or_else(err)?;
    let after_usec = &rest[usec_pos + 4..];
    let after_usep = after_usec
        .trim_start()
        .strip_prefix('=')
        .or_else(|| after_usec.trim_start().strip_prefix(':'))
        .ok_or_else(err)?
        .trim_start();
    let usec_len = after_usep
        .bytes()
        .enumerate()
        .take_while(|&(i, b)| (i == 0 && b == b'-') || b.is_ascii_digit())
        .count();
    let usec: i64 = after_usep[..usec_len].parse().map_err(|_| err())?;
    Ok((sec, usec))
}

fn sha1_digest(data: &[u8]) -> [u8; 20] {
    // Minimal RFC 3174 SHA-1 for UUIDv5 derivation (FreeBSD boottime parity).
    let mut h0: u32 = 0x67452301;
    let mut h1: u32 = 0xEFCDAB89;
    let mut h2: u32 = 0x98BADCFE;
    let mut h3: u32 = 0x10325476;
    let mut h4: u32 = 0xC3D2E1F0;

    let bit_len = (data.len() as u64) * 8;
    let mut msg = data.to_vec();
    msg.push(0x80);
    while (msg.len() % 64) != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&bit_len.to_be_bytes());

    for chunk in msg.chunks_exact(64) {
        let mut w = [0u32; 80];
        for i in 0..16 {
            w[i] = u32::from_be_bytes([
                chunk[i * 4],
                chunk[i * 4 + 1],
                chunk[i * 4 + 2],
                chunk[i * 4 + 3],
            ]);
        }
        for i in 16..80 {
            w[i] = (w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16]).rotate_left(1);
        }
        let (mut a, mut b, mut c, mut d, mut e) = (h0, h1, h2, h3, h4);
        for (i, &wi) in w.iter().enumerate() {
            let (f, k) = match i {
                0..=19 => ((b & c) | ((!b) & d), 0x5A827999u32),
                20..=39 => (b ^ c ^ d, 0x6ED9EBA1u32),
                40..=59 => ((b & c) | (b & d) | (c & d), 0x8F1BBCDCu32),
                _ => (b ^ c ^ d, 0xCA62C1D6u32),
            };
            let temp = a
                .rotate_left(5)
                .wrapping_add(f)
                .wrapping_add(e)
                .wrapping_add(k)
                .wrapping_add(wi);
            e = d;
            d = c;
            c = b.rotate_left(30);
            b = a;
            a = temp;
        }
        h0 = h0.wrapping_add(a);
        h1 = h1.wrapping_add(b);
        h2 = h2.wrapping_add(c);
        h3 = h3.wrapping_add(d);
        h4 = h4.wrapping_add(e);
    }

    let mut out = [0u8; 20];
    out[0..4].copy_from_slice(&h0.to_be_bytes());
    out[4..8].copy_from_slice(&h1.to_be_bytes());
    out[8..12].copy_from_slice(&h2.to_be_bytes());
    out[12..16].copy_from_slice(&h3.to_be_bytes());
    out[16..20].copy_from_slice(&h4.to_be_bytes());
    out
}

fn uuid5(namespace: &[u8; 16], name: &str) -> [u8; 16] {
    let mut input = Vec::with_capacity(16 + name.len());
    input.extend_from_slice(namespace);
    input.extend_from_slice(name.as_bytes());
    let hash = sha1_digest(&input);
    let mut bytes = [0u8; 16];
    bytes.copy_from_slice(&hash[0..16]);
    bytes[6] = (bytes[6] & 0x0f) | 0x50;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    bytes
}

fn format_uuid(bytes: &[u8; 16]) -> String {
    format!(
        "{:02x}{:02x}{:02x}{:02x}-{:02x}{:02x}-{:02x}{:02x}-{:02x}{:02x}-{:02x}{:02x}{:02x}{:02x}{:02x}{:02x}",
        bytes[0],
        bytes[1],
        bytes[2],
        bytes[3],
        bytes[4],
        bytes[5],
        bytes[6],
        bytes[7],
        bytes[8],
        bytes[9],
        bytes[10],
        bytes[11],
        bytes[12],
        bytes[13],
        bytes[14],
        bytes[15]
    )
}

/// Derive FreeBSD boot UUID matching Python `freebsd_boot_uuid(sec, usec)`.
pub fn freebsd_boot_uuid(sec: i64, usec: i64) -> String {
    let ns = uuid5(
        &FREEBSD_BOOT_NAMESPACE_BYTES,
        "https://github.com/ndx-au/sleepi/boot/freebsd-boottime",
    );
    let derived = uuid5(&ns, &format!("{sec}.{usec}"));
    format_uuid(&derived)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_linux_and_macos_and_freebsd_boot_ids() {
        assert_eq!(
            parse_boot_session_uuid(b"550E8400-E29B-41D4-A716-446655440000\0").unwrap(),
            "550e8400-e29b-41d4-a716-446655440000"
        );
        assert_eq!(
            parse_freebsd_boottime("{ sec = 1700000000, usec = 123456 }").unwrap(),
            (1700000000, 123456)
        );
        let u1 = freebsd_boot_uuid(1700000000, 123456);
        let u2 = freebsd_boot_uuid(1700000000, 123456);
        assert_eq!(u1, u2);
        assert_eq!(u1.len(), 36);
        assert!(parse_uuid_str("not-a-uuid", "test").is_err());
    }
}
