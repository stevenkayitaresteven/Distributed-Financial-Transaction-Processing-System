//! Binance request signing, exactly as Binance verifies it.
//!
//! * **REST** (SIGNED endpoints): the payload is the query string as sent,
//!   `name=value&...` with values form-encoded. Ed25519: the signature is the
//!   base64 of the 64-byte signature, itself form-encoded in the query.
//!   HMAC-SHA256: lowercase hex.
//! * **WebSocket API**: the payload is the parameters sorted by name,
//!   `name=value&...`, unencoded; the signature goes into the JSON parameters.
//!
//! The signer builds the payload itself from the parameters it is given, so
//! what it signs is exactly what it checked against the policy.

use std::collections::BTreeMap;

use base64::Engine as _;
use base64::engine::general_purpose::STANDARD as B64;
use ed25519_dalek::{Signer as _, SigningKey};
use hmac::{Hmac, KeyInit as _, Mac};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use zeroize::Zeroizing;

use crate::keystore::{KeyType, Secrets};
use crate::policy;

/// A signing request the signer will not sign, and why.
#[derive(Debug, PartialEq, Eq)]
pub struct Refusal(pub String);

fn refuse<T>(reason: impl Into<String>) -> Result<T, Refusal> {
    Err(Refusal(reason.into()))
}

enum Material {
    Ed25519(SigningKey),
    Hmac(Zeroizing<Vec<u8>>),
}

/// The unlocked credential. Its key material is wiped from memory when it is
/// dropped (on lock, on exit).
pub struct Credential {
    api_key: Zeroizing<String>,
    material: Material,
}

impl Credential {
    pub fn from_secrets(key_type: KeyType, secrets: &Secrets) -> Result<Self, String> {
        let secret = Zeroizing::new(
            B64.decode(&secrets.secret)
                .map_err(|_| "the sealed secret is not base64".to_string())?,
        );
        let material = match key_type {
            KeyType::Ed25519 => {
                let seed: &[u8; 32] = secret
                    .as_slice()
                    .try_into()
                    .map_err(|_| "an Ed25519 private key is 32 bytes".to_string())?;
                Material::Ed25519(SigningKey::from_bytes(seed))
            }
            KeyType::Hmac if secret.is_empty() => return Err("the HMAC secret is empty".into()),
            KeyType::Hmac => Material::Hmac(secret),
        };
        Ok(Self {
            api_key: Zeroizing::new(secrets.api_key.clone()),
            material,
        })
    }

    pub fn api_key(&self) -> &str {
        &self.api_key
    }

    pub fn fingerprint(&self) -> Option<String> {
        (!self.api_key.is_empty()).then(|| fingerprint(&self.api_key))
    }

    /// Binance's text form of the signature over `payload`.
    pub fn sign(&self, payload: &[u8]) -> String {
        match &self.material {
            Material::Ed25519(key) => B64.encode(key.sign(payload).to_bytes()),
            Material::Hmac(secret) => {
                let mut mac = <Hmac<Sha256>>::new_from_slice(secret)
                    .expect("HMAC accepts a key of any length");
                mac.update(payload);
                hex::encode(mac.finalize().into_bytes())
            }
        }
    }

    /// The signed query string for a GET to `path`, ready to send as-is.
    pub fn sign_rest(&self, path: &str, params: &[(String, String)]) -> Result<String, Refusal> {
        if !policy::rest_allowed(path) {
            return refuse(format!(
                "GET {path} is not one of DFTPS's read-only Binance requests"
            ));
        }
        self.require_api_key()?;
        check_params(
            params
                .iter()
                .map(|(name, value)| (name.as_str(), value.as_str())),
        )?;
        let query = rest_query(params);
        let signature = self.sign(query.as_bytes());
        Ok(format!("{query}&signature={}", form_encode(&signature)))
    }

    /// The WebSocket API parameters with `apiKey` and `signature` added.
    pub fn sign_ws(
        &self,
        method: &str,
        params: &Map<String, Value>,
    ) -> Result<Map<String, Value>, Refusal> {
        if !policy::ws_allowed(method) {
            return refuse(format!(
                "{method} is not one of DFTPS's read-only Binance requests"
            ));
        }
        self.require_api_key()?;
        let mut texts: BTreeMap<String, String> = BTreeMap::new();
        for (name, value) in params {
            let text = match value {
                Value::String(s) => s.clone(),
                Value::Number(n) if n.is_u64() => n.to_string(),
                _ => {
                    return refuse(format!(
                        "parameter {name} must be a string or a whole number"
                    ));
                }
            };
            texts.insert(name.clone(), text);
        }
        check_params(texts.iter().map(|(n, v)| (n.as_str(), v.as_str())))?;
        texts.insert("apiKey".into(), self.api_key.to_string());
        let payload = texts
            .iter()
            .map(|(name, value)| format!("{name}={value}"))
            .collect::<Vec<_>>()
            .join("&");
        let mut signed = params.clone();
        signed.insert("apiKey".into(), Value::String(self.api_key.to_string()));
        signed.insert(
            "signature".into(),
            Value::String(self.sign(payload.as_bytes())),
        );
        Ok(signed)
    }

    fn require_api_key(&self) -> Result<(), Refusal> {
        if self.api_key.is_empty() {
            return refuse("the key has no Binance API key yet: run make binance-api-key");
        }
        Ok(())
    }
}

/// Every parameter of a signed request: well-formed names, each once, a
/// `timestamp`, a `recvWindow` no longer than Binance allows, and values made
/// of plain printable ASCII (no `&` or `=`, which could change the payload's
/// meaning on the WebSocket API).
fn check_params<'a>(params: impl Iterator<Item = (&'a str, &'a str)>) -> Result<(), Refusal> {
    let mut seen: Vec<&str> = Vec::new();
    let mut has_timestamp = false;
    for (name, value) in params {
        if !policy::valid_name(name) {
            return refuse(format!("{name:?} is not a parameter name"));
        }
        if name == "signature" || name == "apiKey" {
            return refuse(format!("{name} is added by the signer"));
        }
        if seen.contains(&name) {
            return refuse(format!("parameter {name} appears twice"));
        }
        seen.push(name);
        if value.len() > 256
            || !value
                .bytes()
                .all(|b| b.is_ascii_graphic() && b != b'&' && b != b'=')
        {
            return refuse(format!("parameter {name} has an unexpected value"));
        }
        match name {
            "timestamp" => {
                if value.is_empty() || !value.bytes().all(|b| b.is_ascii_digit()) {
                    return refuse("timestamp must be milliseconds since 1970");
                }
                has_timestamp = true;
            }
            "recvWindow" => {
                let window: u64 = value
                    .parse()
                    .map_err(|_| Refusal("recvWindow must be milliseconds".into()))?;
                if window > policy::MAX_RECV_WINDOW_MS {
                    return refuse(format!(
                        "recvWindow is at most {} ms",
                        policy::MAX_RECV_WINDOW_MS
                    ));
                }
            }
            _ => {}
        }
    }
    if !has_timestamp {
        return refuse("a signed request needs a timestamp");
    }
    Ok(())
}

/// `name=value&...` in the given order, values form-encoded.
pub fn rest_query(params: &[(String, String)]) -> String {
    params
        .iter()
        .map(|(name, value)| format!("{name}={}", form_encode(value)))
        .collect::<Vec<_>>()
        .join("&")
}

/// Form encoding, as Python's `urllib.parse.quote_plus` does it: letters,
/// digits and `_.-~` stay, a space becomes `+`, every other byte `%XX`.
pub fn form_encode(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    for byte in value.bytes() {
        match byte {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'_' | b'.' | b'-' | b'~' => {
                out.push(byte as char)
            }
            b' ' => out.push('+'),
            _ => out.push_str(&format!("%{byte:02X}")),
        }
    }
    out
}

/// A stable, non-secret name for an API key (the exchange-service's too).
pub fn fingerprint(api_key: &str) -> String {
    hex::encode(Sha256::digest(api_key.as_bytes()))[..16].to_string()
}

/// A new random Ed25519 private key.
pub fn new_ed25519_seed() -> Result<Zeroizing<[u8; 32]>, String> {
    let mut seed = Zeroizing::new([0u8; 32]);
    getrandom::fill(&mut seed[..]).map_err(|e| format!("no randomness: {e}"))?;
    Ok(seed)
}

// SubjectPublicKeyInfo (RFC 8410) for an Ed25519 key, before the 32 key bytes.
const SPKI_PREFIX: [u8; 12] = [
    0x30, 0x2a, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x03, 0x21, 0x00,
];

/// The public key in the PEM form Binance asks for.
pub fn public_key_pem(seed: &[u8; 32]) -> String {
    let public = SigningKey::from_bytes(seed).verifying_key();
    let mut der = SPKI_PREFIX.to_vec();
    der.extend_from_slice(public.as_bytes());
    format!(
        "-----BEGIN PUBLIC KEY-----\n{}\n-----END PUBLIC KEY-----\n",
        B64.encode(der)
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::{Signature, Verifier, VerifyingKey};

    fn hmac_credential(secret: &str, api_key: &str) -> Credential {
        Credential::from_secrets(
            KeyType::Hmac,
            &Secrets {
                api_key: api_key.into(),
                secret: B64.encode(secret),
            },
        )
        .unwrap()
    }

    fn ed25519_credential(seed_hex: &str, api_key: &str) -> Credential {
        Credential::from_secrets(
            KeyType::Ed25519,
            &Secrets {
                api_key: api_key.into(),
                secret: B64.encode(hex::decode(seed_hex).unwrap()),
            },
        )
        .unwrap()
    }

    const RFC8032_SEED_1: &str = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60";

    #[test]
    fn hmac_matches_binances_documented_example() {
        let credential = hmac_credential(
            "NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j",
            "vmPUZE6mv9SD5VNHk4HlWFsOr6aKE2zvsw0MuIgwCIPy6utIco14y7Ju91duEh8A",
        );
        let payload = "symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC&quantity=1&price=0.1\
                       &recvWindow=5000&timestamp=1499827319559";
        assert_eq!(
            credential.sign(payload.as_bytes()),
            "c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71"
        );
    }

    #[test]
    fn ed25519_matches_rfc8032_test_vectors() {
        let one = ed25519_credential(RFC8032_SEED_1, "k");
        assert_eq!(
            hex::encode(B64.decode(one.sign(b"")).unwrap()),
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155\
             5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
        );
        let two = ed25519_credential(
            "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
            "k",
        );
        assert_eq!(
            hex::encode(B64.decode(two.sign(&[0x72])).unwrap()),
            "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da\
             085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"
        );
    }

    #[test]
    fn public_key_pem_is_what_binance_expects() {
        let seed: [u8; 32] = hex::decode(RFC8032_SEED_1).unwrap().try_into().unwrap();
        assert_eq!(
            public_key_pem(&seed),
            "-----BEGIN PUBLIC KEY-----\n\
             MCowBQYDK2VwAyEA11qYAYKxCrfVS/7TyWQHOg7hcvPapiMlrwIaaPcHURo=\n\
             -----END PUBLIC KEY-----\n"
        );
    }

    fn params(pairs: &[(&str, &str)]) -> Vec<(String, String)> {
        pairs
            .iter()
            .map(|(n, v)| (n.to_string(), v.to_string()))
            .collect()
    }

    #[test]
    fn signs_an_allowed_rest_read_over_the_exact_query() {
        let credential = ed25519_credential(RFC8032_SEED_1, "the-api-key");
        let query = credential
            .sign_rest(
                "/api/v3/account",
                &params(&[
                    ("omitZeroBalances", "true"),
                    ("recvWindow", "5000"),
                    ("timestamp", "1700000000000"),
                ]),
            )
            .unwrap();
        let (payload, signature) = query.rsplit_once("&signature=").unwrap();
        assert_eq!(
            payload,
            "omitZeroBalances=true&recvWindow=5000&timestamp=1700000000000"
        );
        // The base64 signature is form-encoded in the query.
        let decoded = signature
            .replace("%2B", "+")
            .replace("%2F", "/")
            .replace("%3D", "=");
        let bytes: [u8; 64] = B64.decode(decoded).unwrap().try_into().unwrap();
        let seed: [u8; 32] = hex::decode(RFC8032_SEED_1).unwrap().try_into().unwrap();
        let public: VerifyingKey = SigningKey::from_bytes(&seed).verifying_key();
        public
            .verify(payload.as_bytes(), &Signature::from_bytes(&bytes))
            .unwrap();
    }

    #[test]
    fn refuses_anything_but_the_read_only_requests() {
        let credential = hmac_credential("secret", "key");
        let order = params(&[
            ("symbol", "BTCUSDT"),
            ("side", "SELL"),
            ("type", "MARKET"),
            ("quantity", "1"),
            ("timestamp", "1700000000000"),
        ]);
        assert!(credential.sign_rest("/api/v3/order", &order).is_err());
        let withdraw = params(&[
            ("coin", "BTC"),
            ("address", "x"),
            ("amount", "1"),
            ("timestamp", "1"),
        ]);
        assert!(
            credential
                .sign_rest("/sapi/v1/capital/withdraw/apply", &withdraw)
                .is_err()
        );
        let mut place = Map::new();
        place.insert("timestamp".into(), 1.into());
        assert!(credential.sign_ws("order.place", &place).is_err());
    }

    #[test]
    fn refuses_malformed_parameters() {
        let credential = hmac_credential("secret", "key");
        let cases: &[&[(&str, &str)]] = &[
            &[("omitZeroBalances", "true")],                    // no timestamp
            &[("timestamp", "now")],                            // not a number
            &[("timestamp", "1"), ("timestamp", "2")],          // twice
            &[("timestamp", "1"), ("recvWindow", "60001")],     // too long
            &[("timestamp", "1"), ("signature", "x")],          // forged
            &[("timestamp", "1"), ("apiKey", "someone-else")],  // forged
            &[("timestamp", "1"), ("symbol", "BTC&side=SELL")], // smuggled
            &[("timestamp", "1"), ("sym bol", "BTCUSDT")],      // bad name
        ];
        for case in cases {
            assert!(
                credential
                    .sign_rest("/api/v3/myTrades", &params(case))
                    .is_err(),
                "{case:?} must be refused"
            );
        }
    }

    #[test]
    fn refuses_to_sign_without_an_api_key() {
        let credential = ed25519_credential(RFC8032_SEED_1, "");
        let refusal = credential
            .sign_rest("/api/v3/account", &params(&[("timestamp", "1")]))
            .unwrap_err();
        assert!(refusal.0.contains("make binance-api-key"));
        assert!(credential.fingerprint().is_none());
    }

    #[test]
    fn signs_the_websocket_subscription_over_sorted_parameters() {
        let credential = hmac_credential("secret", "the-api-key");
        let mut params = Map::new();
        params.insert("timestamp".into(), 1700000000000u64.into());
        let signed = credential
            .sign_ws("userDataStream.subscribe.signature", &params)
            .unwrap();
        assert_eq!(signed["apiKey"], "the-api-key");
        assert_eq!(signed["timestamp"], 1700000000000u64);
        assert_eq!(
            signed["signature"].as_str().unwrap(),
            credential.sign(b"apiKey=the-api-key&timestamp=1700000000000")
        );
    }

    #[test]
    fn form_encoding_matches_python_quote_plus() {
        assert_eq!(form_encode("BTCUSDT"), "BTCUSDT");
        assert_eq!(form_encode("a b+c/d=e"), "a+b%2Bc%2Fd%3De");
        assert_eq!(form_encode("[\"BTCUSDT\"]"), "%5B%22BTCUSDT%22%5D");
        assert_eq!(form_encode("_.-~"), "_.-~");
        assert_eq!(form_encode("é"), "%C3%A9");
    }

    #[test]
    fn fingerprint_is_the_exchange_services() {
        // hashlib.sha256(b"fake-binance-key").hexdigest()[:16]
        assert_eq!(fingerprint("fake-binance-key").len(), 16);
        assert_eq!(fingerprint("a"), "ca978112ca1bbdca");
    }
}
