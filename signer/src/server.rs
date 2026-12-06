//! The signer daemon.
//!
//! It listens on a Unix socket (no network at all: its container has none),
//! one JSON request per line, one JSON answer per line:
//!
//! | `op`          | Who may ask                 | What it does                                  |
//! |---------------|-----------------------------|-----------------------------------------------|
//! | `status`      | anyone who can reach it     | locked or not, which key, the policy, the log |
//! | `sign_rest`   | anyone who can reach it     | signs an allowed read-only REST request       |
//! | `sign_ws`     | anyone who can reach it     | signs an allowed WebSocket API request        |
//! | `audit_tail`  | anyone who can reach it     | the newest key-use log entries                |
//! | `unlock`      | the signer's own user only  | opens the sealed key with the passphrase      |
//! | `lock`        | the signer's own user only  | wipes the key from memory                     |
//! | `key_changed` | the signer's own user only  | logs a change to the key file, then locks     |
//!
//! "The signer's own user" is checked with the socket's peer credentials: the
//! exchange-service runs as another user, so even if it were taken over it
//! could not try passphrases or lock the key. It starts locked, every time.

use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

use serde::Deserialize;
use serde_json::{Map, Value, json};
use tokio::io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader};
use tokio::net::{UnixListener, UnixStream};
use tokio::signal::unix::{SignalKind, signal};
use tokio::sync::Mutex;
use zeroize::{Zeroize, Zeroizing};

use crate::audit::{self, AuditLog};
use crate::keystore::{self, Header};
use crate::policy;
use crate::signing::{Credential, Refusal};

pub struct Paths {
    pub socket: PathBuf,
    pub key_file: PathBuf,
    pub audit_file: PathBuf,
}

const MAX_LINE: u64 = 64 * 1024;
const IDLE: Duration = Duration::from_secs(300);
const FLUSH_EVERY: Duration = Duration::from_secs(600);
const FREE_UNLOCK_ATTEMPTS: u32 = 3;
const MAX_UNLOCK_PAUSE_S: u64 = 300;
// Refusals are logged one by one up to this many per flush window, then counted.
const ITEMIZED_REFUSALS: u32 = 20;

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
enum Request {
    Status,
    Unlock {
        passphrase: String,
    },
    Lock,
    SignRest {
        path: String,
        params: Vec<(String, String)>,
    },
    SignWs {
        method: String,
        params: Map<String, Value>,
    },
    AuditTail {
        #[serde(default)]
        limit: Option<usize>,
    },
    KeyChanged {
        change: String,
    },
}

/// The changes the CLI reports after it rewrites or deletes the key file.
pub const KEY_CHANGES: [&str; 5] = [
    "created",
    "replaced",
    "api_key_set",
    "passphrase_changed",
    "deleted",
];

/// The key-use log entry for a change to the key file: what changed, and
/// the key as the file now describes it (public information only).
pub fn key_change_detail(change: &str, header: Option<&Header>) -> Value {
    json!({
        "change": change,
        "key": header.map(|header| json!({
            "key_type": header.public.key_type,
            "environment": header.public.environment,
            "public_key_pem": header.public.public_key_pem,
            "api_key_fingerprint": header.public.api_key_fingerprint,
        })),
    })
}

struct State {
    key_file: PathBuf,
    audit: AuditLog,
    credential: Option<Credential>,
    unlocked_key: Option<Header>,
    failures: u32,
    paused_until: Option<Instant>,
    refusals_logged: u32,
    own_uid: u32,
}

fn error(code: &str, message: impl Into<String>) -> Value {
    json!({"ok": false, "error": code, "message": message.into()})
}

fn policy_json() -> Value {
    json!({
        "rest": policy::REST_READS.iter().map(|(path, why)| json!({"request": format!("GET {path}"), "why": why})).collect::<Vec<_>>(),
        "ws": policy::WS_METHODS.iter().map(|(method, why)| json!({"request": method, "why": why})).collect::<Vec<_>>(),
    })
}

fn header_json(header: &Header) -> Value {
    json!({
        "key_type": header.public.key_type,
        "environment": header.public.environment,
        "public_key_pem": header.public.public_key_pem,
        "api_key_fingerprint": header.public.api_key_fingerprint,
        "created_at": header.public.created_at,
        "updated_at": header.public.updated_at,
    })
}

impl State {
    fn header_on_disk(&self) -> Option<Header> {
        keystore::read_file(&self.key_file)
            .ok()
            .flatten()
            .and_then(|bytes| keystore::read_header(&bytes).ok())
    }

    fn status(&self) -> Value {
        let on_disk = self.header_on_disk();
        let paused = self.pause_remaining();
        json!({
            "ok": true,
            "locked": self.credential.is_none(),
            // The key as unlocked (authenticated), else as the file says.
            "key": self.unlocked_key.as_ref().or(on_disk.as_ref()).map(header_json),
            "key_file_changed": matches!((&self.unlocked_key, &on_disk), (Some(a), Some(b)) if a != b),
            "has_api_key": self.credential.as_ref().map(|c| !c.api_key().is_empty()),
            "unlock_paused_seconds": paused,
            "policy": policy_json(),
            "audit": self.audit.summary(),
        })
    }

    fn record(&mut self, event: &str, detail: Value) {
        if let Err(e) = self.audit.record(event, detail) {
            eprintln!("dftps-signer: cannot write the key-use log: {e}");
        }
    }

    fn sign_rest(&mut self, path: &str, params: &[(String, String)]) -> Value {
        let what = format!("GET {path}");
        let Some(credential) = &self.credential else {
            return error(
                "locked",
                "The Binance key is locked: run make binance-unlock.",
            );
        };
        match credential.sign_rest(path, params) {
            Ok(query) => {
                let answer = json!({"ok": true, "query": query, "api_key": credential.api_key()});
                self.audit.count(&what);
                answer
            }
            Err(Refusal(reason)) => self.refused(&what, reason),
        }
    }

    fn sign_ws(&mut self, method: &str, params: &Map<String, Value>) -> Value {
        let Some(credential) = &self.credential else {
            return error(
                "locked",
                "The Binance key is locked: run make binance-unlock.",
            );
        };
        match credential.sign_ws(method, params) {
            Ok(signed) => {
                self.audit.count(method);
                json!({"ok": true, "params": signed})
            }
            Err(Refusal(reason)) => self.refused(method, reason),
        }
    }

    fn refused(&mut self, what: &str, reason: String) -> Value {
        if self.refusals_logged < ITEMIZED_REFUSALS {
            self.refusals_logged += 1;
            self.record("refused", json!({"request": what, "reason": reason}));
        } else {
            self.audit.count(&format!("REFUSED {what}"));
        }
        error("refused", reason)
    }

    fn flush(&mut self) {
        self.refusals_logged = 0;
        if let Err(e) = self.audit.flush_counts() {
            eprintln!("dftps-signer: cannot write the key-use log: {e}");
        }
    }

    /// Whole seconds (rounded up) until unlocking is allowed again.
    fn pause_remaining(&self) -> Option<u64> {
        let left = self.paused_until?.saturating_duration_since(Instant::now());
        (!left.is_zero()).then(|| left.as_secs() + u64::from(left.subsec_nanos() > 0))
    }

    fn lock(&mut self, why: &str) {
        if self.credential.take().is_some() {
            self.unlocked_key = None;
            self.record("locked", json!({"why": why}));
        }
    }
}

type Shared = Arc<Mutex<State>>;

async fn unlock(state: &Shared, passphrase: Zeroizing<String>) -> Value {
    let key_file = {
        let state = state.lock().await;
        if let Some(wait) = state.pause_remaining() {
            return error(
                "paused",
                format!("Too many wrong passphrases. Try again in {wait} s."),
            );
        }
        state.key_file.clone()
    };
    let bytes = match keystore::read_file(&key_file) {
        Ok(Some(bytes)) => bytes,
        Ok(None) => {
            return error(
                "no_key",
                "There is no Binance key yet: run make binance-key.",
            );
        }
        Err(e) => return error("key_file", e.to_string()),
    };
    // Argon2id takes 64 MiB and a moment: off the async threads.
    let opened = tokio::task::spawn_blocking(move || keystore::open(&bytes, &passphrase))
        .await
        .map_err(|e| keystore::Error::Crypto(e.to_string()))
        .and_then(|result| result);
    let mut state = state.lock().await;
    match opened {
        Ok((header, secrets)) => match Credential::from_secrets(header.public.key_type, &secrets) {
            Ok(credential) => {
                state.failures = 0;
                state.paused_until = None;
                let detail = json!({
                    "key_type": header.public.key_type,
                    "environment": header.public.environment,
                    "api_key_fingerprint": credential.fingerprint(),
                    "key_updated_at": header.public.updated_at,
                });
                state.credential = Some(credential);
                state.unlocked_key = Some(header);
                state.record("unlocked", detail);
                state.status()
            }
            Err(e) => error("key_file", e),
        },
        Err(keystore::Error::WrongPassphrase) => {
            state.failures += 1;
            let failures = state.failures;
            if failures >= FREE_UNLOCK_ATTEMPTS {
                let pause = 2u64
                    .saturating_pow(failures - FREE_UNLOCK_ATTEMPTS)
                    .min(MAX_UNLOCK_PAUSE_S);
                state.paused_until = Some(Instant::now() + Duration::from_secs(pause));
            }
            state.record("unlock_failed", json!({"failures_in_a_row": failures}));
            error(
                "wrong_passphrase",
                keystore::Error::WrongPassphrase.to_string(),
            )
        }
        Err(e) => error("key_file", e.to_string()),
    }
}

async fn handle(state: &Shared, request: Request, peer_uid: Option<u32>) -> Value {
    let own_uid = state.lock().await.own_uid;
    let control_allowed = peer_uid == Some(own_uid);
    match request {
        Request::Status => state.lock().await.status(),
        Request::SignRest { path, params } => state.lock().await.sign_rest(&path, &params),
        Request::SignWs { method, params } => state.lock().await.sign_ws(&method, &params),
        Request::AuditTail { limit } => {
            let state = state.lock().await;
            match audit::tail(state.audit.path(), limit.unwrap_or(50).min(500)) {
                Ok(entries) => {
                    json!({"ok": true, "entries": entries, "chain": state.audit.summary()})
                }
                Err(e) => error("audit", e.to_string()),
            }
        }
        Request::Unlock { mut passphrase } => {
            let passphrase = Zeroizing::new(std::mem::take(&mut passphrase));
            if !control_allowed {
                return error(
                    "not_allowed",
                    "Only the signer's own commands (make binance-unlock) may unlock it.",
                );
            }
            unlock(state, passphrase).await
        }
        Request::Lock => {
            if !control_allowed {
                return error(
                    "not_allowed",
                    "Only the signer's own commands (make binance-lock) may lock it.",
                );
            }
            let mut state = state.lock().await;
            state.lock("make binance-lock");
            state.status()
        }
        Request::KeyChanged { change } => {
            if !control_allowed {
                return error(
                    "not_allowed",
                    "Only the signer's own commands may report key changes.",
                );
            }
            if !KEY_CHANGES.contains(&change.as_str()) {
                return error("bad_request", format!("unknown key change {change:?}"));
            }
            let mut state = state.lock().await;
            let detail = key_change_detail(&change, state.header_on_disk().as_ref());
            state.record("key_changed", detail);
            // A new or deleted key must not stay usable as the old one.
            if change != "passphrase_changed" {
                state.lock("the key file changed");
            }
            state.status()
        }
    }
}

async fn connection(state: Shared, stream: UnixStream) {
    let peer_uid = stream.peer_cred().ok().map(|credentials| credentials.uid());
    let (read, mut write) = stream.into_split();
    let mut reader = BufReader::new(read);
    loop {
        let mut line = String::new();
        let mut limited = (&mut reader).take(MAX_LINE);
        let length = match tokio::time::timeout(IDLE, limited.read_line(&mut line)).await {
            Ok(Ok(length)) => length,
            _ => break, // idle, closed, or not UTF-8
        };
        if length == 0 {
            break;
        }
        let too_long = !line.ends_with('\n') && length as u64 >= MAX_LINE;
        let answer = if too_long {
            error("bad_request", "request too long")
        } else {
            match serde_json::from_str::<Request>(&line) {
                Ok(request) => handle(&state, request, peer_uid).await,
                Err(e) => error("bad_request", format!("not a signer request: {e}")),
            }
        };
        line.zeroize(); // it may have held a passphrase
        let mut text = answer.to_string();
        text.push('\n');
        if write.write_all(text.as_bytes()).await.is_err() || too_long {
            break;
        }
    }
}

/// No core dumps, no ptrace by other processes of the same user, private files.
fn harden() {
    // SAFETY: plain system calls with constant, valid arguments.
    unsafe {
        libc::prctl(libc::PR_SET_DUMPABLE, 0, 0, 0, 0);
        let none = libc::rlimit {
            rlim_cur: 0,
            rlim_max: 0,
        };
        libc::setrlimit(libc::RLIMIT_CORE, &none);
        libc::umask(0o077);
    }
}

fn own_uid() -> u32 {
    // SAFETY: geteuid cannot fail.
    unsafe { libc::geteuid() }
}

fn bind(socket: &Path) -> Result<UnixListener, String> {
    match fs::remove_file(socket) {
        Ok(()) => {}
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(format!("cannot remove the old {}: {e}", socket.display())),
    }
    let listener = UnixListener::bind(socket)
        .map_err(|e| format!("cannot listen on {}: {e}", socket.display()))?;
    // The exchange-service connects through the shared group; nobody else.
    fs::set_permissions(socket, fs::Permissions::from_mode(0o660))
        .map_err(|e| format!("cannot set permissions on {}: {e}", socket.display()))?;
    Ok(listener)
}

pub async fn serve(paths: Paths) -> Result<(), String> {
    harden();
    let listener = bind(&paths.socket)?;
    let audit = AuditLog::open(&paths.audit_file)
        .map_err(|e| format!("cannot open {}: {e}", paths.audit_file.display()))?;
    let chain = audit.summary();
    if !chain.intact {
        eprintln!(
            "dftps-signer: WARNING: the key-use log was changed ({}). New entries continue the chain; \
             the break stays visible in make binance-audit.",
            chain.problem.as_deref().unwrap_or("unknown")
        );
    }
    let state: Shared = Arc::new(Mutex::new(State {
        key_file: paths.key_file.clone(),
        audit,
        credential: None,
        unlocked_key: None,
        failures: 0,
        paused_until: None,
        refusals_logged: 0,
        own_uid: own_uid(),
    }));
    state.lock().await.record(
        "started",
        json!({"version": env!("CARGO_PKG_VERSION"), "log_intact": chain.intact}),
    );
    eprintln!(
        "dftps-signer: listening on {} (locked; make binance-unlock)",
        paths.socket.display()
    );

    let mut terminate = signal(SignalKind::terminate()).map_err(|e| e.to_string())?;
    let mut interrupt = signal(SignalKind::interrupt()).map_err(|e| e.to_string())?;
    let mut flush = tokio::time::interval(FLUSH_EVERY);
    flush.tick().await;
    loop {
        tokio::select! {
            accepted = listener.accept() => {
                if let Ok((stream, _)) = accepted {
                    tokio::spawn(connection(state.clone(), stream));
                }
            }
            _ = flush.tick() => state.lock().await.flush(),
            _ = terminate.recv() => break,
            _ = interrupt.recv() => break,
        }
    }
    let mut state = state.lock().await;
    state.lock("the signer stopped");
    state.record("stopped", json!({}));
    let _ = fs::remove_file(&paths.socket);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::keystore::{KeyType, PublicInfo, Secrets};
    use base64::Engine as _;
    use base64::engine::general_purpose::STANDARD as B64;

    const PASS: &str = "correct horse battery staple";

    fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("dftps-server-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn state_with_key(name: &str) -> Shared {
        let dir = temp_dir(name);
        let public = PublicInfo {
            key_type: KeyType::Hmac,
            environment: "testnet".into(),
            public_key_pem: None,
            api_key_fingerprint: Some(crate::signing::fingerprint("key")),
            created_at: "2026-12-06T00:00:00.000Z".into(),
            updated_at: "2026-12-06T00:00:00.000Z".into(),
        };
        let secrets = Secrets {
            api_key: "key".into(),
            secret: B64.encode("secret"),
        };
        keystore::write_file(
            &dir.join("binance.key"),
            &keystore::seal(public, &secrets, PASS).unwrap(),
        )
        .unwrap();
        Arc::new(Mutex::new(State {
            key_file: dir.join("binance.key"),
            audit: AuditLog::open(&dir.join("key-use.log")).unwrap(),
            credential: None,
            unlocked_key: None,
            failures: 0,
            paused_until: None,
            refusals_logged: 0,
            own_uid: 1000,
        }))
    }

    fn request(value: Value) -> Request {
        serde_json::from_value(value).unwrap()
    }

    fn account_read() -> Value {
        json!({"op": "sign_rest", "path": "/api/v3/account",
               "params": [["recvWindow", "5000"], ["timestamp", "1700000000000"]]})
    }

    #[tokio::test]
    async fn starts_locked_and_signs_only_after_its_own_user_unlocks_it() {
        let state = state_with_key("unlock");
        let locked = handle(&state, request(account_read()), Some(1000)).await;
        assert_eq!(locked["error"], "locked");

        // Another user (the exchange-service) cannot unlock it.
        let unlock = json!({"op": "unlock", "passphrase": PASS});
        let other = handle(&state, request(unlock.clone()), Some(1001)).await;
        assert_eq!(other["error"], "not_allowed");
        let unknown = handle(&state, request(unlock.clone()), None).await;
        assert_eq!(unknown["error"], "not_allowed");

        let unlocked = handle(&state, request(unlock), Some(1000)).await;
        assert_eq!(unlocked["ok"], true, "{unlocked}");
        assert_eq!(unlocked["locked"], false);

        // Anyone who can reach the socket may then get reads signed.
        let signed = handle(&state, request(account_read()), Some(1001)).await;
        assert_eq!(signed["ok"], true);
        assert_eq!(signed["api_key"], "key");
        assert!(signed["query"].as_str().unwrap().contains("&signature="));

        // ...and nothing else.
        let order = json!({"op": "sign_rest", "path": "/api/v3/order",
                           "params": [["symbol", "BTCUSDT"], ["timestamp", "1"]]});
        let refused = handle(&state, request(order), Some(1001)).await;
        assert_eq!(refused["error"], "refused");

        let lock = handle(&state, request(json!({"op": "lock"})), Some(1001)).await;
        assert_eq!(lock["error"], "not_allowed");
        let locked = handle(&state, request(json!({"op": "lock"})), Some(1000)).await;
        assert_eq!(locked["locked"], true);
        let after = handle(&state, request(account_read()), Some(1001)).await;
        assert_eq!(after["error"], "locked");

        // Everything above is in the key-use log, and the chain holds.
        let tail = handle(&state, request(json!({"op": "audit_tail"})), Some(1001)).await;
        let events: Vec<&str> = tail["entries"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["event"].as_str().unwrap())
            .collect();
        // The pending signature count is written before the refusal.
        assert_eq!(events, ["unlocked", "signed", "refused", "locked"]);
        assert_eq!(tail["chain"]["intact"], true);
    }

    #[tokio::test]
    async fn key_changes_are_logged_and_lock_the_signer() {
        let state = state_with_key("changes");
        let unlock = json!({"op": "unlock", "passphrase": PASS});
        assert_eq!(
            handle(&state, request(unlock), Some(1000)).await["locked"],
            false
        );

        let changed = json!({"op": "key_changed", "change": "replaced"});
        let other = handle(&state, request(changed.clone()), Some(1001)).await;
        assert_eq!(other["error"], "not_allowed");
        let bogus = json!({"op": "key_changed", "change": "stolen"});
        assert_eq!(
            handle(&state, request(bogus), Some(1000)).await["error"],
            "bad_request"
        );

        let answer = handle(&state, request(changed), Some(1000)).await;
        assert_eq!(answer["locked"], true);
        let tail = handle(&state, request(json!({"op": "audit_tail"})), None).await;
        let entries = tail["entries"].as_array().unwrap();
        let logged = &entries[entries.len() - 2];
        assert_eq!(logged["event"], "key_changed");
        assert_eq!(logged["detail"]["change"], "replaced");
        assert_eq!(logged["detail"]["key"]["key_type"], "hmac");
        assert_eq!(entries[entries.len() - 1]["event"], "locked");

        // A new passphrase leaves the same key unlocked.
        let unlock = json!({"op": "unlock", "passphrase": PASS});
        handle(&state, request(unlock), Some(1000)).await;
        let passphrase = json!({"op": "key_changed", "change": "passphrase_changed"});
        assert_eq!(
            handle(&state, request(passphrase), Some(1000)).await["locked"],
            false
        );
    }

    #[tokio::test]
    async fn wrong_passphrases_pause_unlocking() {
        let state = state_with_key("pause");
        for _ in 0..FREE_UNLOCK_ATTEMPTS {
            let wrong = json!({"op": "unlock", "passphrase": "not the passphrase"});
            let answer = handle(&state, request(wrong), Some(1000)).await;
            assert_eq!(answer["error"], "wrong_passphrase");
        }
        let right = json!({"op": "unlock", "passphrase": PASS});
        let paused = handle(&state, request(right), Some(1000)).await;
        assert_eq!(paused["error"], "paused");
        let status = handle(&state, request(json!({"op": "status"})), None).await;
        assert_eq!(status["locked"], true);
        assert!(status["unlock_paused_seconds"].as_u64().unwrap() >= 1);
    }

    #[tokio::test]
    async fn serves_json_lines_over_the_socket() {
        let dir = temp_dir("socket");
        let socket = dir.join("signer.sock");
        let listener = bind(&socket).unwrap();
        let mode = fs::metadata(&socket).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o660);
        let state = state_with_key("socket-key");
        tokio::spawn(async move {
            let (stream, _) = listener.accept().await.unwrap();
            connection(state, stream).await;
        });
        let stream = UnixStream::connect(&socket).await.unwrap();
        let (read, mut write) = stream.into_split();
        let mut lines = BufReader::new(read).lines();
        write.write_all(b"{\"op\":\"status\"}\n").await.unwrap();
        let status: Value =
            serde_json::from_str(&lines.next_line().await.unwrap().unwrap()).unwrap();
        assert_eq!(status["locked"], true);
        assert_eq!(status["key"]["key_type"], "hmac");
        write
            .write_all(b"{\"op\":\"place_order\"}\n")
            .await
            .unwrap();
        let bad: Value = serde_json::from_str(&lines.next_line().await.unwrap().unwrap()).unwrap();
        assert_eq!(bad["error"], "bad_request");
    }
}
