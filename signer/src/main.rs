//! dftps-signer: holds DFTPS's Binance key and signs DFTPS's read-only
//! Binance requests. Nothing else in DFTPS ever sees the key.
//!
//! ```text
//! dftps-signer serve                 the daemon (what the container runs)
//! dftps-signer status                which key, locked or not, what it may sign
//! dftps-signer new-key               make an Ed25519 key, show its public key, seal it
//! dftps-signer set-api-key           add the API key Binance issued for it
//! dftps-signer import-hmac           seal an existing HMAC key and secret instead
//! dftps-signer public-key            print the Ed25519 public key (PEM)
//! dftps-signer unlock | lock         open the sealed key in the daemon, or wipe it
//! dftps-signer change-passphrase     re-seal under a new passphrase
//! dftps-signer delete-key            remove the sealed key
//! dftps-signer audit [--tail N]      check the key-use log's hash chain
//! ```
//!
//! `--from-env` reads SIGNER_PASSPHRASE, SIGNER_NEW_PASSPHRASE,
//! BINANCE_API_KEY and BINANCE_API_SECRET instead of asking (for CI).

mod audit;
mod client;
mod clock;
mod keystore;
mod policy;
mod server;
mod signing;

use std::env;
use std::io::{BufRead, IsTerminal, Write};
use std::path::PathBuf;
use std::process::ExitCode;
use std::time::Duration;

use base64::Engine as _;
use base64::engine::general_purpose::STANDARD as B64;
use serde_json::{Value, json};
use zeroize::Zeroizing;

use keystore::{Header, KeyType, PublicInfo, Secrets};

const BOLD: &str = "\x1b[1m";
const RESET: &str = "\x1b[0m";
const UNLOCK_TIMEOUT: Duration = Duration::from_secs(60);
const QUICK_TIMEOUT: Duration = Duration::from_secs(10);

struct Args {
    command: String,
    from_env: bool,
    replace: bool,
    yes: bool,
    json: bool,
    environment: Option<String>,
    tail: usize,
}

fn parse_args() -> Result<Args, String> {
    let mut raw = env::args().skip(1);
    let mut args = Args {
        command: String::new(),
        from_env: false,
        replace: false,
        yes: false,
        json: false,
        environment: None,
        tail: 20,
    };
    while let Some(arg) = raw.next() {
        match arg.as_str() {
            "--from-env" => args.from_env = true,
            "--replace" => args.replace = true,
            "--yes" => args.yes = true,
            "--json" => args.json = true,
            "--environment" => args.environment = raw.next(),
            "--tail" => {
                args.tail = raw
                    .next()
                    .and_then(|n| n.parse().ok())
                    .ok_or("--tail needs a number")?
            }
            "-h" | "--help" => args.command = "help".into(),
            other if other.starts_with('-') => return Err(format!("unknown option {other}")),
            other if args.command.is_empty() => args.command = other.to_string(),
            other => return Err(format!("unexpected argument {other}")),
        }
    }
    if args.command.is_empty() {
        args.command = "serve".into();
    }
    Ok(args)
}

fn path_from_env(name: &str, default: &str) -> PathBuf {
    PathBuf::from(env::var(name).unwrap_or_else(|_| default.to_string()))
}

fn paths() -> server::Paths {
    server::Paths {
        socket: path_from_env("SIGNER_SOCKET", "/run/dftps-signer/signer.sock"),
        key_file: path_from_env("SIGNER_KEY_FILE", "/var/lib/dftps-signer/binance.key"),
        audit_file: path_from_env("SIGNER_AUDIT_FILE", "/var/lib/dftps-signer/key-use.log"),
    }
}

fn say(line: impl AsRef<str>) {
    eprintln!("{}", line.as_ref());
}

// -- input --------------------------------------------------------------------------

fn from_env_var(name: &str) -> Result<Zeroizing<String>, String> {
    match env::var(name) {
        Ok(value) if !value.is_empty() => Ok(Zeroizing::new(value)),
        _ => Err(format!("--from-env needs {name}")),
    }
}

fn ask_hidden(prompt: &str) -> Result<Zeroizing<String>, String> {
    rpassword::prompt_password(prompt)
        .map(|text| Zeroizing::new(text.trim().to_string()))
        .map_err(|e| {
            format!("cannot read from the terminal ({e}); run it with make, or use --from-env")
        })
}

fn ask_visible(prompt: &str) -> Result<String, String> {
    eprint!("{prompt}");
    let _ = std::io::stderr().flush();
    let mut line = String::new();
    std::io::stdin()
        .lock()
        .read_line(&mut line)
        .map_err(|e| format!("cannot read the answer: {e}"))?;
    Ok(line.trim().to_string())
}

fn passphrase(args: &Args) -> Result<Zeroizing<String>, String> {
    if args.from_env {
        return from_env_var("SIGNER_PASSPHRASE");
    }
    ask_hidden("Passphrase: ")
}

fn new_passphrase(args: &Args, env_name: &str) -> Result<Zeroizing<String>, String> {
    if args.from_env {
        let passphrase = from_env_var(env_name)?;
        keystore::check_passphrase(&passphrase)?;
        return Ok(passphrase);
    }
    say("Choose a passphrase. It encrypts the key on this computer, and you type it");
    say("after each start of DFTPS (make binance-unlock). At least 12 characters; a few");
    say("unrelated words work well. Lost, it cannot be recovered: you would make a new key.");
    for _ in 0..3 {
        let first = ask_hidden("New passphrase: ")?;
        if let Err(problem) = keystore::check_passphrase(&first) {
            say(problem);
            continue;
        }
        if *ask_hidden("Same passphrase again: ")? != *first {
            say("The two did not match. Again:");
            continue;
        }
        return Ok(first);
    }
    Err("no passphrase chosen".into())
}

fn api_key(args: &Args, optional: bool) -> Result<Zeroizing<String>, String> {
    if args.from_env {
        return match env::var("BINANCE_API_KEY") {
            Ok(value) if !value.trim().is_empty() => Ok(Zeroizing::new(value.trim().to_string())),
            _ if optional => Ok(Zeroizing::new(String::new())),
            _ => Err("--from-env needs BINANCE_API_KEY".into()),
        };
    }
    let prompt = if optional {
        "Paste the API key Binance shows (hidden; Enter to add it later): "
    } else {
        "Paste the API key Binance shows (hidden): "
    };
    let key = ask_hidden(prompt)?;
    if !key.is_empty() && !key.bytes().all(|b| b.is_ascii_alphanumeric()) {
        return Err("A Binance API key is letters and digits only: check what was pasted.".into());
    }
    if key.is_empty() && !optional {
        return Err("No API key given.".into());
    }
    Ok(key)
}

fn environment(args: &Args) -> Result<String, String> {
    let value = args
        .environment
        .clone()
        .or_else(|| env::var("BINANCE_ENVIRONMENT").ok())
        .map(|v| v.trim().to_lowercase())
        .filter(|v| v == "testnet" || v == "live")
        .unwrap_or_else(|| "testnet".into());
    Ok(value)
}

// -- the key file ---------------------------------------------------------------------

fn existing_header(paths: &server::Paths) -> Result<Option<Header>, String> {
    match keystore::read_file(&paths.key_file).map_err(|e| e.to_string())? {
        Some(bytes) => Ok(Some(
            keystore::read_header(&bytes).map_err(|e| e.to_string())?,
        )),
        None => Ok(None),
    }
}

fn describe(header: &Header) -> String {
    let fingerprint = header
        .public
        .api_key_fingerprint
        .as_deref()
        .map(|f| format!("API key {f}"))
        .unwrap_or_else(|| "no API key yet".into());
    format!(
        "{} key for Binance {}, {fingerprint}, made {}",
        header.public.key_type, header.public.environment, header.public.created_at
    )
}

/// Ok(true) when an existing key is to be replaced.
fn confirm_replace(args: &Args, paths: &server::Paths) -> Result<bool, String> {
    let Some(header) = existing_header(paths)? else {
        return Ok(false);
    };
    if args.replace {
        return Ok(true);
    }
    if args.from_env {
        return Err(format!(
            "A key already exists ({}). Add --replace.",
            describe(&header)
        ));
    }
    say(format!(
        "{BOLD}A key already exists{RESET}: {}.",
        describe(&header)
    ));
    say("Replacing it deletes it for good: DFTPS will use the new key only.");
    if ask_visible("Type replace to continue: ")? != "replace" {
        return Err("Nothing changed.".into());
    }
    Ok(true)
}

/// Write the change to the key-use log: through the signer when it runs (it
/// then also locks, so an old key cannot stay in use), else directly (the
/// signer is the log's only other writer).
fn note_key_change(paths: &server::Paths, change: &str) {
    let request = json!({"op": "key_changed", "change": change});
    let problem = match client::call(&paths.socket, &request, QUICK_TIMEOUT) {
        Ok(answer) if answer["ok"] == true => return,
        Ok(answer) => answer["message"].as_str().unwrap_or("refused").to_string(),
        Err(client::CallError::Unreachable(_)) => {
            let header = existing_header(paths).ok().flatten();
            let detail = server::key_change_detail(change, header.as_ref());
            match audit::AuditLog::open(&paths.audit_file)
                .and_then(|mut log| log.record("key_changed", detail))
            {
                Ok(()) => return,
                Err(e) => e.to_string(),
            }
        }
        Err(e) => e.message().to_string(),
    };
    say(format!(
        "The key-use log does not show this change ({problem})."
    ));
}

fn seal_and_write(
    paths: &server::Paths,
    public: PublicInfo,
    secrets: &Secrets,
    passphrase: &str,
) -> Result<(), String> {
    say("Sealing (Argon2id, 64 MiB; a moment)...");
    let sealed = keystore::seal(public, secrets, passphrase).map_err(|e| e.to_string())?;
    keystore::write_file(&paths.key_file, &sealed).map_err(|e| e.to_string())
}

fn open_existing(paths: &server::Paths, passphrase: &str) -> Result<(Header, Secrets), String> {
    let bytes = keystore::read_file(&paths.key_file)
        .map_err(|e| e.to_string())?
        .ok_or("There is no Binance key yet: run make binance-key.")?;
    keystore::open(&bytes, passphrase).map_err(|e| e.to_string())
}

/// Hand the passphrase to the running daemon, so the key is usable now.
fn unlock_daemon(paths: &server::Paths, passphrase: &str) -> Result<Value, String> {
    let answer = client::call(
        &paths.socket,
        &json!({"op": "unlock", "passphrase": passphrase}),
        UNLOCK_TIMEOUT,
    )
    .map_err(|e| e.message().to_string())?;
    if answer["ok"] == true {
        Ok(answer)
    } else {
        Err(answer["message"].as_str().unwrap_or("refused").to_string())
    }
}

fn unlock_after_change(paths: &server::Paths, passphrase: &str) {
    match unlock_daemon(paths, passphrase) {
        Ok(_) => say(format!(
            "{BOLD}The signer is unlocked{RESET}: DFTPS can use the key now."
        )),
        Err(reason) => {
            say(format!("Not unlocked yet ({reason})."));
            say("Once DFTPS runs (make up), unlock it with: make binance-unlock");
        }
    }
}

// -- commands -------------------------------------------------------------------------

fn new_key(args: &Args) -> Result<(), String> {
    let paths = paths();
    let replacing = confirm_replace(args, &paths)?;
    let environment = environment(args)?;
    if !args.from_env {
        say(format!(
            "{BOLD}A new Ed25519 key for Binance {environment}{RESET}: the private key is made and \
             kept here; Binance only ever gets the public key."
        ));
        say("");
    }
    let passphrase = new_passphrase(args, "SIGNER_PASSPHRASE")?;
    let seed = signing::new_ed25519_seed()?;
    let pem = signing::public_key_pem(&seed);

    if !args.from_env {
        say("");
        say(format!(
            "{BOLD}Your public key{RESET} (not secret; give it to Binance):"
        ));
        say("");
    }
    print!("{pem}");
    let _ = std::io::stdout().flush();
    if !args.from_env {
        say("");
        if environment == "live" {
            say("On binance.com: Account > API Management > Create API > Self-generated.");
            say("Paste the public key. Then, for this key: enable Reading ONLY (no trading,");
            say("no withdrawals) and restrict it to your IP address. DFTPS refuses live keys");
            say("that can trade or withdraw, and the signer signs reads only.");
        } else {
            say("On https://testnet.binance.vision: log in, Register Public Key, paste it.");
        }
        say("");
    }
    let api_key = api_key(args, true)?;
    let now = clock::now();
    let public = PublicInfo {
        key_type: KeyType::Ed25519,
        environment,
        public_key_pem: Some(pem),
        api_key_fingerprint: (!api_key.is_empty()).then(|| signing::fingerprint(&api_key)),
        created_at: now.clone(),
        updated_at: now,
    };
    let secrets = Secrets {
        api_key: api_key.to_string(),
        secret: B64.encode(&seed[..]),
    };
    seal_and_write(&paths, public, &secrets, &passphrase)?;
    note_key_change(&paths, if replacing { "replaced" } else { "created" });
    say(format!(
        "{BOLD}Sealed{RESET} in {}.",
        paths.key_file.display()
    ));
    if api_key.is_empty() {
        say("Add the API key once Binance shows it: make binance-api-key");
    } else {
        unlock_after_change(&paths, &passphrase);
    }
    Ok(())
}

fn set_api_key(args: &Args) -> Result<(), String> {
    let paths = paths();
    let passphrase = passphrase(args)?;
    let (header, mut secrets) = open_existing(&paths, &passphrase)?;
    let api_key = api_key(args, false)?;
    secrets.api_key = api_key.to_string();
    let public = PublicInfo {
        api_key_fingerprint: Some(signing::fingerprint(&api_key)),
        updated_at: clock::now(),
        ..header.public
    };
    seal_and_write(&paths, public, &secrets, &passphrase)?;
    note_key_change(&paths, "api_key_set");
    say(format!(
        "{BOLD}API key added{RESET} (fingerprint {}).",
        signing::fingerprint(&api_key)
    ));
    unlock_after_change(&paths, &passphrase);
    Ok(())
}

fn import_hmac(args: &Args) -> Result<(), String> {
    let paths = paths();
    let replacing = confirm_replace(args, &paths)?;
    let environment = environment(args)?;
    if !args.from_env {
        say(format!(
            "{BOLD}Seal an HMAC key for Binance {environment}{RESET} (API key + secret key)."
        ));
        say("Binance has deprecated HMAC keys; make binance-key makes an Ed25519 key instead.");
        say("");
    }
    let api_key = api_key(args, false)?;
    let secret = if args.from_env {
        from_env_var("BINANCE_API_SECRET")?
    } else {
        ask_hidden("Paste the secret key (hidden): ")?
    };
    if secret.is_empty() {
        return Err("No secret key given.".into());
    }
    let passphrase = new_passphrase(args, "SIGNER_PASSPHRASE")?;
    let now = clock::now();
    let public = PublicInfo {
        key_type: KeyType::Hmac,
        environment,
        public_key_pem: None,
        api_key_fingerprint: Some(signing::fingerprint(&api_key)),
        created_at: now.clone(),
        updated_at: now,
    };
    let secrets = Secrets {
        api_key: api_key.to_string(),
        secret: B64.encode(secret.as_bytes()),
    };
    seal_and_write(&paths, public, &secrets, &passphrase)?;
    note_key_change(&paths, if replacing { "replaced" } else { "created" });
    say(format!(
        "{BOLD}Sealed{RESET} in {}.",
        paths.key_file.display()
    ));
    say("Now delete BINANCE_API_KEY and BINANCE_API_SECRET from .env, so the secret is");
    say("nowhere in plain text, then: make up");
    unlock_after_change(&paths, &passphrase);
    Ok(())
}

fn public_key() -> Result<(), String> {
    let header =
        existing_header(&paths())?.ok_or("There is no Binance key yet: run make binance-key.")?;
    match header.public.public_key_pem {
        Some(pem) => {
            print!("{pem}");
            Ok(())
        }
        None => Err("This is an HMAC key: it has no public key.".into()),
    }
}

fn unlock(args: &Args) -> Result<(), String> {
    let paths = paths();
    let header =
        existing_header(&paths)?.ok_or("There is no Binance key yet: run make binance-key.")?;
    if !args.from_env {
        say(format!("Unlocking the {}.", describe(&header)));
    }
    let passphrase = passphrase(args)?;
    unlock_daemon(&paths, &passphrase)?;
    say(format!(
        "{BOLD}Unlocked{RESET}: DFTPS can sign its Binance reads until the signer stops."
    ));
    Ok(())
}

fn lock() -> Result<(), String> {
    let answer = client::call(&paths().socket, &json!({"op": "lock"}), QUICK_TIMEOUT)
        .map_err(|e| e.message().to_string())?;
    if answer["ok"] != true {
        return Err(answer["message"].as_str().unwrap_or("refused").to_string());
    }
    say("Locked: the key is wiped from the signer's memory. Unlock with: make binance-unlock");
    Ok(())
}

fn change_passphrase(args: &Args) -> Result<(), String> {
    let paths = paths();
    if !args.from_env {
        say("Current passphrase first.");
    }
    let current = passphrase(args)?;
    let (header, secrets) = open_existing(&paths, &current)?;
    let new = new_passphrase(args, "SIGNER_NEW_PASSPHRASE")?;
    let public = PublicInfo {
        updated_at: clock::now(),
        ..header.public
    };
    seal_and_write(&paths, public, &secrets, &new)?;
    note_key_change(&paths, "passphrase_changed");
    say(format!(
        "{BOLD}Passphrase changed{RESET} (new salt and nonce; the key is the same)."
    ));
    Ok(())
}

fn delete_key(args: &Args) -> Result<(), String> {
    let paths = paths();
    let Some(header) = existing_header(&paths)? else {
        say("There is no Binance key.");
        return Ok(());
    };
    if !args.yes {
        say(format!("{BOLD}Delete the {}?{RESET}", describe(&header)));
        say("It cannot be undone. Also delete (or revoke) the key on Binance.");
        if ask_visible("Type delete to continue: ")? != "delete" {
            return Err("Nothing changed.".into());
        }
    }
    std::fs::remove_file(&paths.key_file).map_err(|e| e.to_string())?;
    note_key_change(&paths, "deleted");
    say("Deleted. Make a new key with: make binance-key");
    Ok(())
}

fn status(args: &Args) -> Result<(), String> {
    let paths = paths();
    let answer = client::call(&paths.socket, &json!({"op": "status"}), QUICK_TIMEOUT);
    if args.json {
        let value = match &answer {
            Ok(value) => value.clone(),
            Err(e) => json!({"ok": false, "error": "unreachable", "message": e.message()}),
        };
        println!("{value}");
        return Ok(());
    }
    match existing_header(&paths)? {
        Some(header) => say(format!("Binance key:  {}", describe(&header))),
        None => say("Binance key:  none yet (make binance-key)"),
    }
    match &answer {
        Ok(value) if value["locked"] == false => {
            say("Signer:       unlocked, signing DFTPS's reads")
        }
        Ok(value) => match value["unlock_paused_seconds"].as_u64() {
            Some(wait) => say(format!(
                "Signer:       locked; unlocking paused for {wait} s"
            )),
            None => say("Signer:       locked (make binance-unlock)"),
        },
        Err(e) => say(format!("Signer:       {}", e.message())),
    }
    say("Signs only:");
    for (path, why) in policy::REST_READS {
        say(format!("              GET {path}  ({why})"));
    }
    for (method, why) in policy::WS_METHODS {
        say(format!("              {method}  ({why})"));
    }
    if let Ok(value) = &answer {
        let chain = &value["audit"];
        say(format!(
            "Key-use log:  {} entries, {}",
            chain["entries"],
            if chain["intact"] == true {
                "hash chain intact"
            } else {
                "HASH CHAIN BROKEN (make binance-audit)"
            }
        ));
    }
    Ok(())
}

/// The health check: does the daemon answer? (Locked is healthy: it starts locked.)
fn ping() -> Result<bool, String> {
    let answer = client::call(&paths().socket, &json!({"op": "status"}), QUICK_TIMEOUT)
        .map_err(|e| e.message().to_string())?;
    let state = if answer["key"].is_null() {
        "no key"
    } else if answer["locked"] == false {
        "unlocked"
    } else {
        "locked"
    };
    println!("ok ({state})");
    Ok(answer["ok"] == true)
}

fn audit_command(args: &Args) -> Result<bool, String> {
    let path = paths().audit_file;
    let verification = audit::verify(&path).map_err(|e| e.to_string())?;
    let entries = audit::tail(&path, args.tail).map_err(|e| e.to_string())?;
    if args.json {
        println!("{}", json!({"chain": verification, "entries": entries}));
        return Ok(verification.intact);
    }
    for entry in &entries {
        say(format!(
            "{:>6}  {}  {:<14} {}",
            entry["seq"],
            entry["at"].as_str().unwrap_or("?"),
            entry["event"].as_str().unwrap_or("?"),
            entry["detail"]
        ));
    }
    say("");
    if verification.intact {
        say(format!(
            "{BOLD}Key-use log intact{RESET}: {} entries, head {}",
            verification.entries, verification.head
        ));
    } else {
        say(format!(
            "{BOLD}KEY-USE LOG CHANGED{RESET} at entry {}: {}",
            verification.first_bad_seq.unwrap_or(0),
            verification.problem.as_deref().unwrap_or("?")
        ));
    }
    Ok(verification.intact)
}

const HELP: &str = "\
dftps-signer: holds DFTPS's Binance key; signs DFTPS's read-only Binance requests.

  serve               run the daemon (starts locked)
  status [--json]     which key, locked or not, what it may sign
  ping                exit 0 if the daemon answers (the container's health check)
  new-key             make an Ed25519 key and seal it (shows the public key for Binance)
  set-api-key         add the API key Binance issued for the public key
  import-hmac         seal an existing HMAC API key + secret instead
  public-key          print the Ed25519 public key (PEM)
  unlock | lock       open the sealed key in the daemon | wipe it from memory
  change-passphrase   re-seal the key under a new passphrase
  delete-key          delete the sealed key
  audit [--tail N]    check the key-use log's hash chain, show the newest entries

Options: --environment testnet|live, --replace, --yes, --json, --from-env
(--from-env reads SIGNER_PASSPHRASE, SIGNER_NEW_PASSPHRASE, BINANCE_API_KEY, BINANCE_API_SECRET).";

fn run(args: &Args) -> Result<bool, String> {
    match args.command.as_str() {
        "serve" => {
            let runtime = tokio::runtime::Builder::new_current_thread()
                .enable_all()
                .build()
                .map_err(|e| e.to_string())?;
            runtime.block_on(server::serve(paths()))?;
            Ok(true)
        }
        "status" => status(args).map(|_| true),
        "ping" => ping(),
        "new-key" => new_key(args).map(|_| true),
        "set-api-key" => set_api_key(args).map(|_| true),
        "import-hmac" => import_hmac(args).map(|_| true),
        "public-key" => public_key().map(|_| true),
        "unlock" => unlock(args).map(|_| true),
        "lock" => lock().map(|_| true),
        "change-passphrase" => change_passphrase(args).map(|_| true),
        "delete-key" => delete_key(args).map(|_| true),
        "audit" => audit_command(args),
        "help" => {
            say(HELP);
            Ok(true)
        }
        other => Err(format!("unknown command {other}\n\n{HELP}")),
    }
}

fn main() -> ExitCode {
    let args = match parse_args() {
        Ok(args) => args,
        Err(problem) => {
            say(format!("{problem}\n\n{HELP}"));
            return ExitCode::from(2);
        }
    };
    let interactive = std::io::stderr().is_terminal();
    match run(&args) {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => ExitCode::FAILURE,
        Err(problem) => {
            if interactive {
                eprintln!("\x1b[31m{problem}\x1b[0m");
            } else {
                eprintln!("{problem}");
            }
            ExitCode::FAILURE
        }
    }
}
