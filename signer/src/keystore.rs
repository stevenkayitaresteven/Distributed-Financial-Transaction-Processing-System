//! The sealed key file: the Binance credentials, encrypted with the owner's
//! passphrase. Nothing in it can be read or changed without that passphrase.
//!
//! * **Key derivation**: Argon2id (RFC 9106), 64 MiB, 3 passes, 4 lanes, a
//!   random 16-byte salt per file. Guessing the passphrase costs 64 MiB and a
//!   fraction of a second per guess.
//! * **Encryption**: XChaCha20-Poly1305 (AEAD), a random 24-byte nonce per
//!   file. Its associated data is the whole readable header (format, KDF
//!   parameters, nonce, public information): changing any of it, or any byte of
//!   the ciphertext, makes opening fail.
//!
//! The file is JSON:
//!
//! ```text
//! { "format": "dftps-sealed-key/1",
//!   "kdf":    { "alg": "argon2id", "version": 19, "m_kib": 65536, "t": 3, "p": 4, "salt": "<base64>" },
//!   "aead":   { "alg": "xchacha20poly1305", "nonce": "<base64>" },
//!   "public": { "key_type": "ed25519", "environment": "testnet", "public_key_pem": "...", ... },
//!   "ciphertext": "<base64>" }
//! ```

use std::fmt;
use std::fs;
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;

use argon2::{Algorithm, Argon2, Params, Version};
use base64::Engine as _;
use base64::engine::general_purpose::STANDARD as B64;
use chacha20poly1305::aead::{Aead, KeyInit, Payload};
use chacha20poly1305::{XChaCha20Poly1305, XNonce};
use serde::{Deserialize, Serialize};
use zeroize::{Zeroize, ZeroizeOnDrop, Zeroizing};

pub const FORMAT: &str = "dftps-sealed-key/1";
pub const MIN_PASSPHRASE_CHARS: usize = 12;
const MAX_PASSPHRASE_BYTES: usize = 1024;

// RFC 9106, section 4, second recommended option.
pub const KDF_M_KIB: u32 = 64 * 1024;
pub const KDF_T: u32 = 3;
pub const KDF_P: u32 = 4;
// A file asking for weaker settings is refused (a downgrade), and so is one
// asking for absurdly more (memory exhaustion).
const KDF_M_KIB_MAX: u32 = 1024 * 1024;
const KDF_T_MAX: u32 = 64;
const KDF_P_MAX: u32 = 64;

#[derive(Debug)]
pub enum Error {
    Io(String),
    Format(String),
    /// The passphrase is wrong, or the file was changed: AEAD cannot tell which.
    WrongPassphrase,
    Crypto(String),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::Io(message) => write!(f, "{message}"),
            Error::Format(message) => write!(f, "the key file is not valid: {message}"),
            Error::WrongPassphrase => {
                write!(f, "wrong passphrase (or the key file was changed)")
            }
            Error::Crypto(message) => write!(f, "cryptography failed: {message}"),
        }
    }
}

impl std::error::Error for Error {}

#[derive(Serialize, Deserialize, Clone, Copy, Debug, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum KeyType {
    /// Binance's recommended key type: DFTPS holds the private key, Binance
    /// only ever sees the public key.
    Ed25519,
    /// A shared secret issued by Binance (deprecated by Binance).
    Hmac,
}

impl fmt::Display for KeyType {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            KeyType::Ed25519 => "Ed25519",
            KeyType::Hmac => "HMAC-SHA256",
        })
    }
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct Kdf {
    pub alg: String,
    pub version: u32,
    pub m_kib: u32,
    pub t: u32,
    pub p: u32,
    pub salt: String,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct AeadParams {
    pub alg: String,
    pub nonce: String,
}

/// What may be read without the passphrase. It is authenticated with the
/// ciphertext, so it cannot be changed without the passphrase either.
#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct PublicInfo {
    pub key_type: KeyType,
    /// "testnet" or "live": which Binance the key was made for.
    pub environment: String,
    /// Ed25519 only: the public key to register with Binance (PEM).
    pub public_key_pem: Option<String>,
    /// The first 16 hex digits of SHA-256(API key), as the exchange-service
    /// shows it; none until Binance has issued the API key.
    pub api_key_fingerprint: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct Header {
    pub format: String,
    pub kdf: Kdf,
    pub aead: AeadParams,
    pub public: PublicInfo,
}

#[derive(Serialize, Deserialize)]
struct SealedFile {
    #[serde(flatten)]
    header: Header,
    ciphertext: String,
}

/// The sealed part. Wiped from memory when dropped.
#[derive(Serialize, Deserialize, Zeroize, ZeroizeOnDrop)]
pub struct Secrets {
    /// The API key Binance issued; empty until it is known.
    pub api_key: String,
    /// Base64. Ed25519: the 32-byte private key. HMAC: the secret key.
    pub secret: String,
}

pub fn check_passphrase(passphrase: &str) -> Result<(), String> {
    if passphrase.chars().count() < MIN_PASSPHRASE_CHARS {
        return Err(format!(
            "Use at least {MIN_PASSPHRASE_CHARS} characters (a few unrelated words work well)."
        ));
    }
    if passphrase.len() > MAX_PASSPHRASE_BYTES {
        return Err(format!("Use at most {MAX_PASSPHRASE_BYTES} bytes."));
    }
    if passphrase.trim() != passphrase {
        return Err("The passphrase starts or ends with a space: remove it.".into());
    }
    Ok(())
}

fn random<const N: usize>() -> Result<[u8; N], Error> {
    let mut bytes = [0u8; N];
    getrandom::fill(&mut bytes).map_err(|e| Error::Crypto(format!("no randomness: {e}")))?;
    Ok(bytes)
}

fn derive_key(passphrase: &[u8], kdf: &Kdf) -> Result<Zeroizing<[u8; 32]>, Error> {
    if kdf.alg != "argon2id" || kdf.version != 0x13 {
        return Err(Error::Format(format!(
            "unsupported KDF {} v{}",
            kdf.alg, kdf.version
        )));
    }
    if !(KDF_M_KIB..=KDF_M_KIB_MAX).contains(&kdf.m_kib)
        || !(KDF_T..=KDF_T_MAX).contains(&kdf.t)
        || !(1..=KDF_P_MAX).contains(&kdf.p)
    {
        return Err(Error::Format("KDF settings out of range".into()));
    }
    let salt = B64
        .decode(&kdf.salt)
        .map_err(|_| Error::Format("salt is not base64".into()))?;
    if salt.len() < 16 {
        return Err(Error::Format("salt too short".into()));
    }
    let params = Params::new(kdf.m_kib, kdf.t, kdf.p, Some(32))
        .map_err(|e| Error::Crypto(format!("Argon2 parameters: {e}")))?;
    let mut key = Zeroizing::new([0u8; 32]);
    Argon2::new(Algorithm::Argon2id, Version::V0x13, params)
        .hash_password_into(passphrase, &salt, &mut key[..])
        .map_err(|e| Error::Crypto(format!("Argon2: {e}")))?;
    Ok(key)
}

fn cipher(key: &[u8; 32]) -> Result<XChaCha20Poly1305, Error> {
    XChaCha20Poly1305::new_from_slice(key).map_err(|e| Error::Crypto(format!("cipher: {e}")))
}

fn associated_data(header: &Header) -> Result<Vec<u8>, Error> {
    serde_json::to_vec(header).map_err(|e| Error::Format(e.to_string()))
}

/// Encrypt `secrets` under `passphrase`, with fresh salt and nonce.
pub fn seal(public: PublicInfo, secrets: &Secrets, passphrase: &str) -> Result<Vec<u8>, Error> {
    let salt: [u8; 16] = random()?;
    let nonce: [u8; 24] = random()?;
    let header = Header {
        format: FORMAT.into(),
        kdf: Kdf {
            alg: "argon2id".into(),
            version: 0x13,
            m_kib: KDF_M_KIB,
            t: KDF_T,
            p: KDF_P,
            salt: B64.encode(salt),
        },
        aead: AeadParams {
            alg: "xchacha20poly1305".into(),
            nonce: B64.encode(nonce),
        },
        public,
    };
    let key = derive_key(passphrase.as_bytes(), &header.kdf)?;
    let aad = associated_data(&header)?;
    let plaintext =
        Zeroizing::new(serde_json::to_vec(secrets).map_err(|e| Error::Format(e.to_string()))?);
    let ciphertext = cipher(&key)?
        .encrypt(
            &XNonce::from(nonce),
            Payload {
                msg: &plaintext,
                aad: &aad,
            },
        )
        .map_err(|_| Error::Crypto("encryption failed".into()))?;
    let file = SealedFile {
        header,
        ciphertext: B64.encode(ciphertext),
    };
    let mut bytes = serde_json::to_vec_pretty(&file).map_err(|e| Error::Format(e.to_string()))?;
    bytes.push(b'\n');
    Ok(bytes)
}

fn parse(bytes: &[u8]) -> Result<SealedFile, Error> {
    let file: SealedFile =
        serde_json::from_slice(bytes).map_err(|e| Error::Format(e.to_string()))?;
    if file.header.format != FORMAT {
        return Err(Error::Format(format!(
            "unknown format {}",
            file.header.format
        )));
    }
    if file.header.aead.alg != "xchacha20poly1305" {
        return Err(Error::Format(format!(
            "unsupported cipher {}",
            file.header.aead.alg
        )));
    }
    Ok(file)
}

/// The readable header, without the passphrase. Not authenticated until
/// [`open`] succeeds: use it for display only.
pub fn read_header(bytes: &[u8]) -> Result<Header, Error> {
    Ok(parse(bytes)?.header)
}

/// Decrypt and authenticate the file.
pub fn open(bytes: &[u8], passphrase: &str) -> Result<(Header, Secrets), Error> {
    let file = parse(bytes)?;
    let nonce: [u8; 24] = B64
        .decode(&file.header.aead.nonce)
        .ok()
        .and_then(|n| n.try_into().ok())
        .ok_or_else(|| Error::Format("nonce must be 24 bytes of base64".into()))?;
    let ciphertext = B64
        .decode(&file.ciphertext)
        .map_err(|_| Error::Format("ciphertext is not base64".into()))?;
    let key = derive_key(passphrase.as_bytes(), &file.header.kdf)?;
    let aad = associated_data(&file.header)?;
    let plaintext = Zeroizing::new(
        cipher(&key)?
            .decrypt(
                &XNonce::from(nonce),
                Payload {
                    msg: &ciphertext,
                    aad: &aad,
                },
            )
            .map_err(|_| Error::WrongPassphrase)?,
    );
    let secrets: Secrets =
        serde_json::from_slice(&plaintext).map_err(|e| Error::Format(e.to_string()))?;
    Ok((file.header, secrets))
}

pub fn read_file(path: &Path) -> Result<Option<Vec<u8>>, Error> {
    match fs::read(path) {
        Ok(bytes) => Ok(Some(bytes)),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(Error::Io(format!("cannot read {}: {e}", path.display()))),
    }
}

/// Write the file atomically (temporary file, fsync, rename), readable by
/// this user only.
pub fn write_file(path: &Path, bytes: &[u8]) -> Result<(), Error> {
    let io = |e: std::io::Error| Error::Io(format!("cannot write {}: {e}", path.display()));
    let temporary = path.with_extension("tmp");
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(&temporary)
        .map_err(io)?;
    file.write_all(bytes).map_err(io)?;
    file.sync_all().map_err(io)?;
    fs::rename(&temporary, path).map_err(io)?;
    if let Some(dir) = path.parent() {
        fs::File::open(dir).and_then(|d| d.sync_all()).map_err(io)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn public() -> PublicInfo {
        PublicInfo {
            key_type: KeyType::Ed25519,
            environment: "testnet".into(),
            public_key_pem: Some("-----BEGIN PUBLIC KEY-----\n...".into()),
            api_key_fingerprint: None,
            created_at: "2026-12-06T00:00:00.000Z".into(),
            updated_at: "2026-12-06T00:00:00.000Z".into(),
        }
    }

    fn secrets() -> Secrets {
        Secrets {
            api_key: "an-api-key".into(),
            secret: B64.encode([7u8; 32]),
        }
    }

    const PASS: &str = "correct horse battery staple";

    #[test]
    fn seals_and_opens() {
        let sealed = seal(public(), &secrets(), PASS).unwrap();
        let (header, opened) = open(&sealed, PASS).unwrap();
        assert_eq!(header.public, public());
        assert_eq!(opened.api_key, "an-api-key");
        assert_eq!(opened.secret, secrets().secret);
        assert_eq!(header.kdf.m_kib, 65536);
        // Nothing secret is readable in the file.
        let text = String::from_utf8(sealed).unwrap();
        assert!(!text.contains("an-api-key"));
        assert!(!text.contains(&secrets().secret));
    }

    #[test]
    fn each_seal_uses_fresh_salt_and_nonce() {
        let a = read_header(&seal(public(), &secrets(), PASS).unwrap()).unwrap();
        let b = read_header(&seal(public(), &secrets(), PASS).unwrap()).unwrap();
        assert_ne!(a.kdf.salt, b.kdf.salt);
        assert_ne!(a.aead.nonce, b.aead.nonce);
    }

    #[test]
    fn a_wrong_passphrase_is_refused() {
        let sealed = seal(public(), &secrets(), PASS).unwrap();
        assert!(matches!(
            open(&sealed, "correct horse battery stapler"),
            Err(Error::WrongPassphrase)
        ));
    }

    fn tamper(sealed: &[u8], change: impl FnOnce(&mut serde_json::Value)) -> Vec<u8> {
        let mut value: serde_json::Value = serde_json::from_slice(sealed).unwrap();
        change(&mut value);
        serde_json::to_vec(&value).unwrap()
    }

    #[test]
    fn any_change_to_the_header_or_ciphertext_is_detected() {
        let sealed = seal(public(), &secrets(), PASS).unwrap();
        let changed = [
            tamper(&sealed, |v| v["public"]["environment"] = "live".into()),
            tamper(&sealed, |v| {
                v["public"]["api_key_fingerprint"] = "0000".into()
            }),
            tamper(&sealed, |v| v["kdf"]["t"] = 4.into()),
            tamper(&sealed, |v| {
                let mut c = B64.decode(v["ciphertext"].as_str().unwrap()).unwrap();
                c[0] ^= 1;
                v["ciphertext"] = B64.encode(c).into();
            }),
        ];
        for bytes in changed {
            assert!(matches!(open(&bytes, PASS), Err(Error::WrongPassphrase)));
        }
    }

    #[test]
    fn weakened_kdf_settings_are_refused_before_any_work() {
        let sealed = seal(public(), &secrets(), PASS).unwrap();
        let weak = tamper(&sealed, |v| v["kdf"]["m_kib"] = 8.into());
        assert!(matches!(open(&weak, PASS), Err(Error::Format(_))));
        let huge = tamper(&sealed, |v| v["kdf"]["m_kib"] = (1u64 << 31).into());
        assert!(matches!(open(&huge, PASS), Err(Error::Format(_))));
    }

    #[test]
    fn passphrase_rules() {
        assert!(check_passphrase("short").is_err());
        assert!(check_passphrase(" twelve chars ok").is_err());
        assert!(check_passphrase("twelve chars").is_ok());
    }

    #[test]
    fn writes_atomically_with_owner_only_permissions() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("dftps-signer-test-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("binance.key");
        write_file(&path, b"sealed").unwrap();
        assert_eq!(read_file(&path).unwrap().as_deref(), Some(&b"sealed"[..]));
        let mode = fs::metadata(&path).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o600);
        assert!(read_file(&dir.join("missing")).unwrap().is_none());
        fs::remove_dir_all(&dir).unwrap();
    }
}
