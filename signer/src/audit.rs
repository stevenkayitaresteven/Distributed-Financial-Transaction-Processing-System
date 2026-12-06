//! The key-use log: what the signer did with the key, as a hash chain.
//!
//! One JSON object per line:
//!
//! ```text
//! {"seq":7,"at":"2026-12-06T10:00:00.000Z","event":"unlocked","detail":{...},
//!  "prev":"<hex SHA-256 of entry 6>","hash":"<hex SHA-256 of this entry>"}
//! ```
//!
//! `hash = SHA-256(prev || JSON {"seq","at","event","detail"})`, with `prev`
//! the previous entry's hash as 32 bytes (32 zero bytes for the first entry)
//! and the JSON compact, keys in that order (keys inside `detail` sorted).
//! Changing, removing or reordering any entry breaks every hash after it, so
//! the log shows *that* it was changed, and where. It is tamper-evident, not
//! tamper-proof: someone who can write the file could rewrite it all, which is
//! why `make audit` also keeps the latest head outside DFTPS.
//!
//! Signatures are frequent (every sync), so they are counted and written as
//! one `signed` entry per path every few minutes. Everything else (unlocks,
//! failed unlocks, refusals, key changes) is written at once.

use std::collections::BTreeMap;
use std::fs::{self, OpenOptions};
use std::io::{self, BufRead, BufReader, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use crate::clock;

const GENESIS: [u8; 32] = [0; 32];

#[derive(Serialize)]
struct Body<'a> {
    seq: u64,
    at: &'a str,
    event: &'a str,
    detail: &'a Value,
}

#[derive(Serialize, Deserialize)]
struct Line {
    seq: u64,
    at: String,
    event: String,
    detail: Value,
    prev: String,
    hash: String,
}

fn entry_hash(prev: &[u8; 32], body: &Body<'_>) -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(prev);
    hasher.update(serde_json::to_vec(body).expect("JSON of plain values"));
    hasher.finalize().into()
}

/// The result of checking the whole chain.
#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct Verification {
    pub entries: u64,
    /// The last entry's hash: write it down to detect a full rewrite later.
    pub head: String,
    pub intact: bool,
    /// Where the chain breaks, and how.
    pub first_bad_seq: Option<u64>,
    pub problem: Option<String>,
}

struct Scan {
    verification: Verification,
    last_seq: u64,
    last_hash: [u8; 32],
}

fn scan(path: &Path) -> io::Result<Scan> {
    let mut scan = Scan {
        verification: Verification {
            entries: 0,
            head: hex::encode(GENESIS),
            intact: true,
            first_bad_seq: None,
            problem: None,
        },
        last_seq: 0,
        last_hash: GENESIS,
    };
    let file = match fs::File::open(path) {
        Ok(file) => file,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(scan),
        Err(e) => return Err(e),
    };
    let mut expected_prev = GENESIS;
    for (index, raw) in BufReader::new(file).lines().enumerate() {
        let raw = raw?;
        let position = index as u64 + 1;
        let mut fail = |seq: u64, problem: String| {
            if scan.verification.intact {
                scan.verification.intact = false;
                scan.verification.first_bad_seq = Some(seq);
                scan.verification.problem = Some(problem);
            }
        };
        let line: Line = match serde_json::from_str(&raw) {
            Ok(line) => line,
            Err(_) => {
                fail(position, format!("line {position} is not a log entry"));
                continue;
            }
        };
        let stored_hash: Option<[u8; 32]> =
            hex::decode(&line.hash).ok().and_then(|h| h.try_into().ok());
        let stored_prev: Option<[u8; 32]> =
            hex::decode(&line.prev).ok().and_then(|h| h.try_into().ok());
        if line.seq != position {
            fail(
                line.seq,
                format!("entry {position} is numbered {}", line.seq),
            );
        }
        if stored_prev != Some(expected_prev) {
            fail(
                line.seq,
                format!("entry {} does not follow entry {}", line.seq, position - 1),
            );
        }
        let computed = entry_hash(
            &stored_prev.unwrap_or(GENESIS),
            &Body {
                seq: line.seq,
                at: &line.at,
                event: &line.event,
                detail: &line.detail,
            },
        );
        if stored_hash != Some(computed) {
            fail(line.seq, format!("entry {} was changed", line.seq));
        }
        // Follow the chain as written, so a break is reported once, where it is.
        expected_prev = stored_hash.unwrap_or(computed);
        scan.verification.entries = position;
        scan.last_seq = line.seq.max(position);
        scan.last_hash = expected_prev;
    }
    scan.verification.head = hex::encode(scan.last_hash);
    Ok(scan)
}

pub fn verify(path: &Path) -> io::Result<Verification> {
    Ok(scan(path)?.verification)
}

/// The newest `limit` entries, oldest first.
pub fn tail(path: &Path, limit: usize) -> io::Result<Vec<Value>> {
    let file = match fs::File::open(path) {
        Ok(file) => file,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(e),
    };
    let lines: Vec<String> = BufReader::new(file).lines().collect::<io::Result<_>>()?;
    Ok(lines[lines.len().saturating_sub(limit)..]
        .iter()
        .map(|raw| serde_json::from_str(raw).unwrap_or_else(|_| json!({"unreadable": raw})))
        .collect())
}

pub struct AuditLog {
    path: PathBuf,
    seq: u64,
    head: [u8; 32],
    verification: Verification,
    counts: BTreeMap<String, u64>,
    counting_since: Option<String>,
}

impl AuditLog {
    /// Open (or start) the log, checking the chain written so far.
    pub fn open(path: &Path) -> io::Result<Self> {
        let scan = scan(path)?;
        Ok(Self {
            path: path.to_path_buf(),
            seq: scan.last_seq,
            head: scan.last_hash,
            verification: scan.verification,
            counts: BTreeMap::new(),
            counting_since: None,
        })
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    /// The chain as checked at start, plus what was appended since.
    pub fn summary(&self) -> Verification {
        Verification {
            entries: self.seq,
            head: hex::encode(self.head),
            ..self.verification.clone()
        }
    }

    /// Write `event` now (after any pending signature counts).
    pub fn record(&mut self, event: &str, detail: Value) -> io::Result<()> {
        self.flush_counts()?;
        self.append(event, &detail)
    }

    /// Count one signature for `what` (written later, by `flush_counts`).
    pub fn count(&mut self, what: &str) {
        self.counting_since.get_or_insert_with(clock::now);
        *self.counts.entry(what.to_string()).or_insert(0) += 1;
    }

    pub fn flush_counts(&mut self) -> io::Result<()> {
        if self.counts.is_empty() {
            return Ok(());
        }
        let detail = json!({
            "since": self.counting_since.take(),
            "requests": std::mem::take(&mut self.counts),
        });
        self.append("signed", &detail)
    }

    fn append(&mut self, event: &str, detail: &Value) -> io::Result<()> {
        let seq = self.seq + 1;
        let at = clock::now();
        let hash = entry_hash(
            &self.head,
            &Body {
                seq,
                at: &at,
                event,
                detail,
            },
        );
        let line = Line {
            seq,
            at,
            event: event.to_string(),
            detail: detail.clone(),
            prev: hex::encode(self.head),
            hash: hex::encode(hash),
        };
        let mut text = serde_json::to_string(&line).expect("JSON of plain values");
        text.push('\n');
        let mut file = OpenOptions::new()
            .append(true)
            .create(true)
            .mode(0o600)
            .open(&self.path)?;
        file.write_all(text.as_bytes())?;
        file.sync_data()?;
        self.seq = seq;
        self.head = hash;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_log(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("dftps-audit-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir.join("key-use.log")
    }

    fn write_some(path: &Path) {
        let mut log = AuditLog::open(path).unwrap();
        log.record("unlocked", json!({"key_type": "ed25519"}))
            .unwrap();
        log.count("GET /api/v3/account");
        log.count("GET /api/v3/account");
        log.count("GET /api/v3/myTrades");
        log.record("locked", json!({})).unwrap();
    }

    #[test]
    fn a_fresh_chain_verifies_and_continues_across_restarts() {
        let path = temp_log("fresh");
        write_some(&path);
        let first = verify(&path).unwrap();
        assert!(first.intact, "{first:?}");
        assert_eq!(first.entries, 3); // unlocked, signed (counts), locked
        let entries = tail(&path, 10).unwrap();
        assert_eq!(entries[1]["event"], "signed");
        assert_eq!(entries[1]["detail"]["requests"]["GET /api/v3/account"], 2);

        write_some(&path); // a restart appends to the same chain
        let second = verify(&path).unwrap();
        assert!(second.intact);
        assert_eq!(second.entries, 6);
        assert_eq!(AuditLog::open(&path).unwrap().summary(), second);
    }

    fn rewrite(path: &Path, change: impl FnOnce(&mut Vec<String>)) {
        let mut lines: Vec<String> = fs::read_to_string(path)
            .unwrap()
            .lines()
            .map(str::to_string)
            .collect();
        change(&mut lines);
        fs::write(path, lines.join("\n") + "\n").unwrap();
    }

    #[test]
    fn edits_deletions_and_reordering_are_detected_where_they_happen() {
        let path = temp_log("tamper");
        write_some(&path);
        write_some(&path);
        let original = fs::read_to_string(&path).unwrap();

        rewrite(&path, |lines| {
            lines[2] = lines[2].replace("locked", "lucked")
        });
        let edited = verify(&path).unwrap();
        assert!(!edited.intact);
        assert_eq!(edited.first_bad_seq, Some(3));

        fs::write(&path, &original).unwrap();
        rewrite(&path, |lines| {
            lines.remove(1);
        });
        let deleted = verify(&path).unwrap();
        assert!(!deleted.intact);
        assert_eq!(deleted.first_bad_seq, Some(3));

        fs::write(&path, &original).unwrap();
        rewrite(&path, |lines| lines.swap(3, 4));
        assert!(!verify(&path).unwrap().intact);

        fs::write(&path, &original).unwrap();
        assert!(verify(&path).unwrap().intact);
    }

    #[test]
    fn the_hash_follows_the_documented_formula() {
        let path = temp_log("formula");
        let mut log = AuditLog::open(&path).unwrap();
        log.record("created", json!({"b": 2, "a": 1})).unwrap();
        let entry = &tail(&path, 1).unwrap()[0];
        let body = format!(
            r#"{{"seq":1,"at":"{}","event":"created","detail":{{"a":1,"b":2}}}}"#,
            entry["at"].as_str().unwrap()
        );
        let mut hasher = Sha256::new();
        hasher.update([0u8; 32]);
        hasher.update(body.as_bytes());
        assert_eq!(entry["hash"], hex::encode(hasher.finalize()));
        assert_eq!(entry["prev"], hex::encode([0u8; 32]));
    }
}
