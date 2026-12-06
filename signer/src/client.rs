//! The CLI's side of the socket: one request, one answer.

use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::time::Duration;

use serde_json::Value;
use zeroize::Zeroize;

pub enum CallError {
    /// No signer listening (DFTPS not started, or another socket path).
    Unreachable(String),
    Failed(String),
}

impl CallError {
    pub fn message(&self) -> &str {
        match self {
            CallError::Unreachable(m) | CallError::Failed(m) => m,
        }
    }
}

pub fn call(socket: &Path, request: &Value, timeout: Duration) -> Result<Value, CallError> {
    let stream = UnixStream::connect(socket).map_err(|e| {
        CallError::Unreachable(format!(
            "the signer is not running ({}: {e}); start DFTPS with make up",
            socket.display()
        ))
    })?;
    let failed = |e: std::io::Error| CallError::Failed(format!("talking to the signer: {e}"));
    stream.set_read_timeout(Some(timeout)).map_err(failed)?;
    stream.set_write_timeout(Some(timeout)).map_err(failed)?;
    let mut text = request.to_string();
    text.push('\n');
    let written = (&stream).write_all(text.as_bytes());
    text.zeroize(); // it may hold a passphrase
    written.map_err(failed)?;
    let mut line = String::new();
    BufReader::new(&stream)
        .read_line(&mut line)
        .map_err(failed)?;
    serde_json::from_str(&line)
        .map_err(|e| CallError::Failed(format!("the signer answered something unexpected: {e}")))
}
